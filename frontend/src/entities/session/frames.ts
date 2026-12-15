/** Server frame types (docs/04 §4) and the client frames we send (§3). */

import type {
  AnswerSnapshot,
  LeaderboardFrame,
  ParticipantPublic,
  QuestionAdminView,
  QuestionPublic,
  SessionPublic,
} from "@/entities/session/types";

export interface JoinedFrame {
  type: "joined";
  participant: ParticipantPublic;
  session: SessionPublic;
  question: QuestionPublic | null;
  already_answered: boolean;
  /** The stored answer for the open question, so a reload restores selection + feedback. */
  current_answer: AnswerSnapshot | null;
  leaderboard: LeaderboardFrame;
}

/** The host's opening snapshot. A host watches — no participant, no score, no answering. */
export interface HostJoinedFrame {
  type: "host_joined";
  session: SessionPublic;
  question: QuestionAdminView | null;
  started_at: string | null;
  deadline_at: string | null;
  server_time: string;
  leaderboard: LeaderboardFrame;
}

export interface ParticipantJoinedFrame {
  type: "participant_joined" | "participant_left";
  participant_id: string;
  display_name: string;
  participant_count: number;
}

export interface QuestionStartedFrame {
  type: "question_started";
  question: QuestionPublic;
  started_at: string;
  deadline_at: string;
  /** Lets the client correct for clock skew. The countdown is cosmetic regardless (ADR-002). */
  server_time: string;
}

export interface QuestionEndedFrame {
  type: "question_ended";
  question_id: string;
  correct_index: number;
  explanation: string | null;
  distribution: number[];
  leaderboard: LeaderboardFrame;
}

export interface AnswerResultFrame {
  type: "answer_result";
  question_id: string;
  choice_index: number;
  correct: boolean;
  correct_index: number;
  points_awarded: number;
  total_score: number;
  elapsed_ms: number;
  is_late: boolean;
  /** True when this replays an earlier submission — a retry, not a second score. */
  duplicate: boolean;
  client_msg_id: string | null;
}

export interface LeaderboardServerFrame extends LeaderboardFrame {
  type: "leaderboard";
}

export interface SessionEndedFrame {
  type: "session_ended";
  final_leaderboard: LeaderboardFrame;
}

export interface PingFrame {
  type: "ping";
  server_time: string;
}

export interface ErrorFrame {
  type: "error";
  code: string;
  message: string;
}

export type ServerFrame =
  | JoinedFrame
  | HostJoinedFrame
  | ParticipantJoinedFrame
  | QuestionStartedFrame
  | QuestionEndedFrame
  | AnswerResultFrame
  | LeaderboardServerFrame
  | SessionEndedFrame
  | PingFrame
  | ErrorFrame
  /**
   * The catch-all matters: unknown frame types must be IGNORED, not treated as errors. That is
   * what lets the server add frames without breaking deployed clients (docs/04 §4).
   */
  | { type: string; [key: string]: unknown };

export type ClientFrame =
  | { type: "join"; participant_token: string }
  | { type: "join_host"; join_code: string; host_token?: string; admin_token?: string }
  | { type: "answer"; question_id: string; choice_index: number; client_msg_id?: string }
  | { type: "ping" };
