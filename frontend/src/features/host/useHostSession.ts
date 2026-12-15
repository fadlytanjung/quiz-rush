/**
 * The host's live view of a session (docs/11 §2).
 *
 * A host **watches**; they never play. There is no participant, no score, and no way to submit
 * an answer — the socket authenticates with the host or admin token and the server gives that
 * connection no path to `submit_answer` at all. Hosting and playing are mutually exclusive by
 * construction, not because a button is hidden.
 *
 * In exchange the host sees what players cannot: the answer key for the open question, delivered
 * as a host-only variant of `question_started`.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import type { ServerFrame } from "@/entities/session/frames";
import type {
  LeaderboardFrame,
  QuestionAdminView,
  SessionPublic,
} from "@/entities/session/types";
import { QuizSocket, type ConnectionState } from "@/shared/api/socket";

export interface HostState {
  connection: ConnectionState;
  session: SessionPublic | null;
  question: QuestionAdminView | null;
  deadlineAt: number | null;
  clockSkewMs: number;
  leaderboard: LeaderboardFrame | null;
  /** Answer counts for the open question, revealed when it closes. */
  distribution: number[] | null;
  finished: boolean;
  finalLeaderboard: LeaderboardFrame | null;
  error: string | null;
  /**
   * Last rendered leaderboard version. Kept in STATE, not a ref.
   *
   * It lived in a ref first, mutated inside the `setState` updater — and React StrictMode
   * double-invokes updaters to surface exactly that kind of impurity. The first pass wrote the
   * ref and returned the new state; the second pass saw its own write, failed the
   * `version <= last` check, and returned `prev` — so every leaderboard update was silently
   * dropped and the host screen sat on its empty opening snapshot. The updater has to be pure.
   */
  leaderboardVersion: number;
}

const INITIAL: HostState = {
  connection: "connecting",
  session: null,
  question: null,
  deadlineAt: null,
  clockSkewMs: 0,
  leaderboard: null,
  distribution: null,
  finished: false,
  finalLeaderboard: null,
  error: null,
  leaderboardVersion: 0,
};

export function useHostSession(
  joinCode: string | undefined,
  credentials: { hostToken?: string; adminToken?: string },
) {
  const [state, setState] = useState<HostState>(INITIAL);
  const socketRef = useRef<QuizSocket | null>(null);

  const { hostToken, adminToken } = credentials;

  const applyFrame = useCallback((frame: ServerFrame) => {
    setState((prev) => {
      switch (frame.type) {
        case "host_joined": {
          const f = frame as Extract<ServerFrame, { type: "host_joined" }>;
          return {
            ...prev,
            leaderboardVersion: f.leaderboard.version,
            session: f.session,
            question: f.question,
            deadlineAt: f.deadline_at ? new Date(f.deadline_at).getTime() : null,
            clockSkewMs: new Date(f.server_time).getTime() - Date.now(),
            leaderboard: f.leaderboard,
            finished: f.session.status === "ended",
            distribution: null,
            error: null,
          };
        }

        case "question_started": {
          // The host variant of the frame, so `question` carries `correct_index`. The shared
          // `ServerFrame` union describes the player's version, hence the cast through unknown.
          const f = frame as unknown as {
            question: QuestionAdminView;
            deadline_at: string;
            server_time: string;
          };
          return {
            ...prev,
            question: f.question,
            deadlineAt: new Date(f.deadline_at).getTime(),
            clockSkewMs: new Date(f.server_time).getTime() - Date.now(),
            distribution: null,
            session: prev.session
              ? { ...prev.session, current_question_index: f.question.index, status: "active" }
              : null,
          };
        }

        case "question_ended": {
          const f = frame as { distribution: number[]; leaderboard: LeaderboardFrame };
          const fresher = f.leaderboard.version > prev.leaderboardVersion;
          return {
            ...prev,
            distribution: f.distribution,
            deadlineAt: null,
            leaderboard: fresher ? f.leaderboard : prev.leaderboard,
            leaderboardVersion: fresher ? f.leaderboard.version : prev.leaderboardVersion,
          };
        }

        case "leaderboard": {
          const f = frame as LeaderboardFrame & { type: string };
          // Same monotonic-version rule as the player view: an older snapshot arriving after a
          // newer one would make ranks visibly jump backwards (F5 AC-4).
          if (f.version <= prev.leaderboardVersion) return prev;
          return { ...prev, leaderboard: f, leaderboardVersion: f.version };
        }

        case "participant_joined":
        case "participant_left": {
          const f = frame as { participant_count: number };
          return {
            ...prev,
            session: prev.session
              ? { ...prev.session, participant_count: f.participant_count }
              : null,
          };
        }

        case "session_ended": {
          const f = frame as { final_leaderboard: LeaderboardFrame };
          return {
            ...prev,
            finished: true,
            finalLeaderboard: f.final_leaderboard,
            deadlineAt: null,
            session: prev.session ? { ...prev.session, status: "ended" } : null,
          };
        }

        case "error": {
          const f = frame as { message: string };
          return { ...prev, error: f.message };
        }

        default:
          return prev;
      }
    });
  }, []);

  useEffect(() => {
    if (!joinCode || (!hostToken && !adminToken)) return;

    setState(INITIAL);

    const socket = new QuizSocket(
      { type: "join_host", join_code: joinCode, host_token: hostToken, admin_token: adminToken },
      {
        onFrame: applyFrame,
        onStateChange: (connection) => setState((prev) => ({ ...prev, connection })),
      },
      "host_joined",
    );
    socketRef.current = socket;
    socket.connect();

    return () => {
      socket.close();
      socketRef.current = null;
    };
  }, [joinCode, hostToken, adminToken, applyFrame]);

  return state;
}
