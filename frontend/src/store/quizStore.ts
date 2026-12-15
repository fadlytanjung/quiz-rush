/**
 * Live session state, fed by the WebSocket.
 *
 * Zustand rather than TanStack Query for this half of the app: the socket *pushes* state, and a
 * request cache is the wrong shape for data that arrives unbidden. REST reads (the quiz list,
 * a cold leaderboard) still go through Query, where caching and retry earn their keep.
 *
 * The store holds no rules. It renders what the server says — scores, ranks and correctness are
 * all decided server-side, and a client that recomputed them would eventually disagree.
 */

import { create } from "zustand";

import type { ParticipantJoinedFrame, ServerFrame } from "@/entities/session/frames";
import type {
  LeaderboardEntry,
  LeaderboardFrame,
  ParticipantPublic,
  QuestionPublic,
  SessionPublic,
} from "@/entities/session/types";
import type { ConnectionState } from "@/shared/api/socket";

export interface AnswerFeedback {
  questionId: string;
  choiceIndex: number;
  correct: boolean;
  correctIndex: number;
  pointsAwarded: number;
  totalScore: number;
  isLate: boolean;
  duplicate: boolean;
}

export interface QuestionReveal {
  questionId: string;
  correctIndex: number;
  explanation: string | null;
  distribution: number[];
}

interface QuizState {
  connection: ConnectionState;
  session: SessionPublic | null;
  participant: ParticipantPublic | null;
  question: QuestionPublic | null;
  deadlineAt: number | null;
  /** serverTime - clientTime at the last frame, used to render an honest countdown. */
  clockSkewMs: number;
  leaderboard: LeaderboardFrame | null;
  ownEntry: LeaderboardEntry | null;
  answered: boolean;
  feedback: AnswerFeedback | null;
  reveal: QuestionReveal | null;
  finished: boolean;
  finalLeaderboard: LeaderboardFrame | null;
  error: string | null;
  /** Rendered version, so an out-of-order frame across a reconnect can be discarded. */
  lastVersion: number;

  applyFrame: (frame: ServerFrame) => void;
  setConnection: (state: ConnectionState) => void;
  markAnswered: () => void;
  reset: () => void;
}

const initial = {
  connection: "connecting" as ConnectionState,
  session: null,
  participant: null,
  question: null,
  deadlineAt: null,
  clockSkewMs: 0,
  leaderboard: null,
  ownEntry: null,
  answered: false,
  feedback: null,
  reveal: null,
  finished: false,
  finalLeaderboard: null,
  error: null,
  lastVersion: 0,
};

export const useQuizStore = create<QuizState>((set, get) => ({
  ...initial,

  setConnection: (connection) => set({ connection }),
  markAnswered: () => set({ answered: true }),
  reset: () => set({ ...initial }),

  applyFrame: (frame) => {
    switch (frame.type) {
      case "joined": {
        const f = frame as Extract<ServerFrame, { type: "joined" }>;
        set({
          session: f.session,
          participant: f.participant,
          question: f.question,
          answered: f.already_answered,
          leaderboard: f.leaderboard,
          ownEntry: f.leaderboard.own,
          lastVersion: f.leaderboard.version,
          finished: f.session.status === "ended",
          error: null,
          // A fresh snapshot supersedes any stale reveal from before a reconnect.
          reveal: null,
          // Restore the answer the server has on file. Without this, a page reload left the
          // choices locked with nothing selected and no feedback — the answer was in the
          // database, we simply were not sending it back (docs/11 §4).
          feedback: f.current_answer
            ? {
                questionId: f.current_answer.question_id,
                choiceIndex: f.current_answer.choice_index,
                correct: f.current_answer.correct,
                correctIndex: f.current_answer.correct_index,
                pointsAwarded: f.current_answer.points_awarded,
                totalScore: f.participant.score,
                isLate: f.current_answer.is_late,
                duplicate: false,
              }
            : null,
        });
        break;
      }

      case "question_started": {
        const f = frame as Extract<ServerFrame, { type: "question_started" }>;
        const skew = new Date(f.server_time).getTime() - Date.now();
        set({
          question: f.question,
          deadlineAt: new Date(f.deadline_at).getTime(),
          clockSkewMs: skew,
          answered: false,
          feedback: null,
          reveal: null,
          session: get().session
            ? { ...get().session!, current_question_index: f.question.index, status: "active" }
            : null,
        });
        break;
      }

      case "answer_result": {
        const f = frame as Extract<ServerFrame, { type: "answer_result" }>;
        set((state) => ({
          answered: true,
          feedback: {
            questionId: f.question_id,
            choiceIndex: f.choice_index,
            correct: f.correct,
            correctIndex: f.correct_index,
            pointsAwarded: f.points_awarded,
            totalScore: f.total_score,
            isLate: f.is_late,
            duplicate: f.duplicate,
          },
          participant: state.participant
            ? { ...state.participant, score: f.total_score }
            : null,
        }));
        break;
      }

      case "question_ended": {
        const f = frame as Extract<ServerFrame, { type: "question_ended" }>;
        set({
          reveal: {
            questionId: f.question_id,
            correctIndex: f.correct_index,
            explanation: f.explanation,
            distribution: f.distribution,
          },
          deadlineAt: null,
        });
        applyLeaderboard(set, get, f.leaderboard);
        break;
      }

      case "leaderboard": {
        const f = frame as LeaderboardFrame & { type: "leaderboard" };
        applyLeaderboard(set, get, f);
        break;
      }

      case "participant_joined":
      case "participant_left": {
        // Not `Extract<...>`: this frame's `type` is itself a union, so it never matches a
        // single-literal Extract and would narrow to `never`.
        const f = frame as ParticipantJoinedFrame;
        set((state) => ({
          session: state.session
            ? { ...state.session, participant_count: f.participant_count }
            : null,
        }));
        break;
      }

      case "session_ended": {
        const f = frame as Extract<ServerFrame, { type: "session_ended" }>;
        set((state) => ({
          finished: true,
          finalLeaderboard: f.final_leaderboard,
          deadlineAt: null,
          session: state.session ? { ...state.session, status: "ended" } : null,
        }));
        break;
      }

      case "error": {
        const f = frame as Extract<ServerFrame, { type: "error" }>;
        set({ error: f.message });
        break;
      }

      case "ping":
        break;

      default:
        // Unknown frame types are ignored by design — that is what lets the server ship new
        // frames without breaking a client that is already deployed (docs/04 §4).
        break;
    }
  },
}));

/**
 * Apply a leaderboard snapshot, discarding anything stale.
 *
 * Frames can arrive out of order across a reconnect, and rendering an older snapshot after a
 * newer one would make ranks visibly jump backwards. The server's monotonic `version` is what
 * makes the check possible (F5 AC-4).
 */
function applyLeaderboard(
  set: (partial: Partial<QuizState>) => void,
  get: () => QuizState,
  frame: LeaderboardFrame,
): void {
  if (frame.version <= get().lastVersion) return;
  set({
    leaderboard: frame,
    ownEntry: frame.own,
    lastVersion: frame.version,
  });
}
