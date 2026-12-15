/**
 * Admin API client.
 *
 * The admin token lives in `sessionStorage`, so it dies with the tab. That is the right trade
 * for a bearer credential that can drive any live session: a shared laptop should not stay
 * logged in, and a 12-hour token in `localStorage` is a standing invitation.
 */

import type {
  AddBotsResponse,
  AdminCapabilities,
  GenerateQuizResponse,
  QuizAdmin,
  SessionAdmin,
} from "@/entities/admin/types";
import type { CreateSessionResponse } from "@/entities/session/types";
import { ApiError } from "@/shared/api/client";

const BASE = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";
const TOKEN_KEY = "quizrush.admin_token";

export function saveAdminToken(token: string): void {
  try {
    sessionStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* storage disabled — the console still works for this tab */
  }
}

export function loadAdminToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function clearAdminToken(): void {
  try {
    sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

async function request<T>(path: string, init?: RequestInit, auth = true): Promise<T> {
  const token = loadAdminToken();
  const response = await fetch(BASE + path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(auth && token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    const error = await ApiError.from(response);
    // A 401 means the token expired. Drop it so the shell falls back to the login screen
    // instead of every subsequent call failing the same way.
    if (response.status === 401) clearAdminToken();
    throw error;
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const adminApi = {
  capabilities: () => request<AdminCapabilities>("/admin/capabilities", undefined, false),

  login: async (password: string): Promise<void> => {
    const result = await request<{ admin_token: string }>(
      "/admin/login",
      { method: "POST", body: JSON.stringify({ password }) },
      false,
    );
    saveAdminToken(result.admin_token);
  },

  // ── quizzes ───────────────────────────────────────────────────────────
  listQuizzes: () => request<QuizAdmin[]>("/admin/quizzes"),
  getQuiz: (id: string) => request<QuizAdmin>(`/admin/quizzes/${id}`),
  deleteQuiz: (id: string) => request<void>(`/admin/quizzes/${id}`, { method: "DELETE" }),
  deleteQuestion: (quizId: string, questionId: string) =>
    request<void>(`/admin/quizzes/${quizId}/questions/${questionId}`, { method: "DELETE" }),

  generate: (body: {
    topic: string;
    question_count: number;
    difficulty: string;
    choice_count: number;
    language_note?: string | null;
  }) =>
    request<GenerateQuizResponse>("/admin/quizzes/generate", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // ── sessions ──────────────────────────────────────────────────────────
  listSessions: (includeEnded = false) =>
    request<SessionAdmin[]>(`/admin/sessions?include_ended=${includeEnded}`),

  createSession: (quizId: string) =>
    request<CreateSessionResponse>(`/admin/sessions?quiz_id=${quizId}`, { method: "POST" }),

  start: (id: string) => request<unknown>(`/admin/sessions/${id}/start`, { method: "POST" }),
  next: (id: string) => request<unknown>(`/admin/sessions/${id}/next`, { method: "POST" }),
  end: (id: string) => request<unknown>(`/admin/sessions/${id}/end`, { method: "POST" }),

  // ── simulated participants ────────────────────────────────────────────
  addBots: (id: string, body: { count: number; accuracy: number; think_seconds: number }) =>
    request<AddBotsResponse>(`/admin/sessions/${id}/bots`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  clearBots: (id: string) => request<void>(`/admin/sessions/${id}/bots`, { method: "DELETE" }),
};
