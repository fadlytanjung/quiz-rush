/**
 * REST client.
 *
 * Every error the API returns shares one envelope (docs/04 §5), so one handler covers all of
 * them and the UI can branch on a stable `code` rather than parsing messages.
 */

import type {
  CreateSessionResponse,
  JoinResponse,
  LeaderboardFrame,
  QuestionStats,
  QuizSummary,
  SessionPublic,
} from "@/entities/session/types";

const BASE = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";

export interface ApiErrorBody {
  error: { code: string; message: string; details?: unknown; request_id: string };
}

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  /** Worth surfacing in the UI: it is the handle a user can quote in a bug report. */
  readonly requestId: string;

  constructor(code: string, message: string, status: number, requestId = "") {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.requestId = requestId;
  }

  static async from(response: Response): Promise<ApiError> {
    try {
      const body = (await response.json()) as ApiErrorBody;
      return new ApiError(
        body.error.code,
        body.error.message,
        response.status,
        body.error.request_id,
      );
    } catch {
      // A non-JSON body means we never reached the app — a proxy or a gateway answered.
      return new ApiError("service_unavailable", response.statusText || "Network error", response.status);
    }
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(BASE + path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!response.ok) throw await ApiError.from(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

const hostHeaders = (hostToken: string) => ({ Authorization: `Bearer ${hostToken}` });

export const api = {
  listQuizzes: () => request<QuizSummary[]>("/quizzes"),

  createSession: (quizId: string, maxParticipants?: number) =>
    request<CreateSessionResponse>("/sessions", {
      method: "POST",
      body: JSON.stringify({ quiz_id: quizId, max_participants: maxParticipants ?? null }),
    }),

  join: (joinCode: string, displayName: string) =>
    request<JoinResponse>("/sessions/join", {
      method: "POST",
      body: JSON.stringify({ join_code: joinCode, display_name: displayName }),
    }),

  getSession: (joinCode: string) =>
    request<SessionPublic>(`/sessions/${encodeURIComponent(joinCode)}`),

  getLeaderboard: (sessionId: string, limit = 20) =>
    request<LeaderboardFrame>(`/sessions/${sessionId}/leaderboard?limit=${limit}`),

  start: (sessionId: string, hostToken: string) =>
    request<SessionPublic>(`/sessions/${sessionId}/start`, {
      method: "POST",
      headers: hostHeaders(hostToken),
    }),

  next: (sessionId: string, hostToken: string) =>
    request<SessionPublic>(`/sessions/${sessionId}/next`, {
      method: "POST",
      headers: hostHeaders(hostToken),
    }),

  end: (sessionId: string, hostToken: string) =>
    request<SessionPublic>(`/sessions/${sessionId}/end`, {
      method: "POST",
      headers: hostHeaders(hostToken),
    }),

  stats: (sessionId: string, hostToken: string) =>
    request<QuestionStats>(`/sessions/${sessionId}/stats`, { headers: hostHeaders(hostToken) }),
};
