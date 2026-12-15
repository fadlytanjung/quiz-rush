/** Admin wire types — mirrors `backend/app/schemas/admin.py` and `schemas/generation.py`. */

export interface AdminCapabilities {
  admin_enabled: boolean;
  generation_enabled: boolean;
  simulation_max_bots: number;
  model: string | null;
}

/** A question WITH its answer key. Admin-only — the participant API never sends this. */
export interface QuestionAdmin {
  id: string;
  position: number;
  prompt: string;
  choices: string[];
  correct_index: number;
  time_limit_seconds: number;
  explanation: string | null;
}

export interface QuizAdmin {
  id: string;
  title: string;
  description: string | null;
  base_points: number;
  speed_bonus_max: number;
  question_count: number;
  created_at: string;
  questions: QuestionAdmin[];
}

export interface SessionAdmin {
  id: string;
  quiz_id: string;
  quiz_title: string;
  join_code: string;
  status: "lobby" | "active" | "ended";
  question_count: number;
  current_question_index: number;
  participant_count: number;
  bot_count: number;
  created_at: string;
  started_at: string | null;
  ended_at: string | null;
}

/** A question the validator repaired or discarded, and why (docs/10 §3.3). */
export interface GenerationWarning {
  prompt: string;
  issue: string;
  action: "dropped" | "repaired";
}

export interface GenerateQuizResponse {
  quiz_id: string;
  title: string;
  description: string | null;
  question_count: number;
  requested_count: number;
  warnings: GenerationWarning[];
  model: string;
}

export interface AddBotsResponse {
  added: number;
  total_bots: number;
  names: string[];
}
