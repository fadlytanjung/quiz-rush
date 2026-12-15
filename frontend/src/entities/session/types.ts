/**
 * Wire types — hand-maintained mirrors of `docs/04-api-contract.md`.
 *
 * Deliberately hand-written rather than generated from the OpenAPI schema: the contract doc is
 * the source of truth for both sides, and a generated file invites the habit of changing the
 * server and regenerating without anyone reading what changed. Neither side invents a field.
 */

export type SessionStatus = "lobby" | "active" | "ended";

export interface SessionPublic {
  id: string;
  quiz_id: string;
  quiz_title: string;
  join_code: string;
  status: SessionStatus;
  question_count: number;
  current_question_index: number;
  participant_count: number;
  question_started_at: string | null;
}

/** Note what is absent: `correct_index`. The server never sends it while a question is open. */
export interface QuestionPublic {
  id: string;
  index: number;
  prompt: string;
  choices: string[];
  time_limit_seconds: number;
}

export interface ParticipantPublic {
  id: string;
  display_name: string;
  score: number;
  correct_count: number;
}

export interface LeaderboardEntry {
  rank: number;
  participant_id: string;
  display_name: string;
  score: number;
  correct_count: number;
}

export interface LeaderboardFrame {
  version: number;
  participant_count: number;
  entries: LeaderboardEntry[];
  /** Present only when the recipient is outside the top N (docs/04 §4.6). */
  own: LeaderboardEntry | null;
}

/** A participant's stored answer to the open question — restores UI state on reload. */
export interface AnswerSnapshot {
  question_id: string;
  choice_index: number;
  correct: boolean;
  correct_index: number;
  points_awarded: number;
  is_late: boolean;
}

/** The question as the HOST sees it. Separate type: the player type has no answer key. */
export interface QuestionAdminView {
  id: string;
  index: number;
  prompt: string;
  choices: string[];
  time_limit_seconds: number;
  correct_index: number;
  explanation: string | null;
}

export interface JoinResponse {
  participant: ParticipantPublic;
  participant_token: string;
  session: SessionPublic;
  question: QuestionPublic | null;
  leaderboard: LeaderboardFrame;
}

export interface CreateSessionResponse {
  session: SessionPublic;
  /** Shown once and never retrievable — the server stores only its hash. */
  host_token: string;
}

export interface QuizSummary {
  id: string;
  title: string;
  description: string | null;
  question_count: number;
}

export interface QuestionStats {
  question_id: string;
  prompt: string;
  correct_index: number;
  distribution: number[];
  answered_count: number;
}
