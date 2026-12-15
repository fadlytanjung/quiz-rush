/** Quiz list, question inspection with the answer key, and deletion. */

import clsx from "clsx";
import { useCallback, useEffect, useState } from "react";

import type { QuizAdmin } from "@/entities/admin/types";
import { adminApi } from "@/shared/api/adminClient";
import { ApiError } from "@/shared/api/client";
import { Banner, Button, Card, Spinner } from "@/shared/ui/primitives";

export function QuizManager({
  quizzes,
  loading,
  onChanged,
  onLaunch,
}: {
  quizzes: QuizAdmin[];
  loading: boolean;
  onChanged: () => void;
  onLaunch: (quizId: string) => void;
}) {
  const [openId, setOpenId] = useState<string | null>(null);
  const [detail, setDetail] = useState<QuizAdmin | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const loadDetail = useCallback(async (quizId: string) => {
    try {
      setDetail(await adminApi.getQuiz(quizId));
    } catch (err) {
      setError((err as ApiError).message);
    }
  }, []);

  useEffect(() => {
    if (openId) void loadDetail(openId);
    else setDetail(null);
  }, [openId, loadDetail]);

  async function removeQuiz(quiz: QuizAdmin) {
    if (!confirm(`Delete "${quiz.title}" and all its questions?`)) return;
    setBusy(true);
    try {
      await adminApi.deleteQuiz(quiz.id);
      if (openId === quiz.id) setOpenId(null);
      onChanged();
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  async function removeQuestion(quizId: string, questionId: string) {
    setBusy(true);
    try {
      await adminApi.deleteQuestion(quizId, questionId);
      await loadDetail(quizId);
      onChanged();
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <div className="mb-4 flex items-baseline justify-between">
        <h2 className="font-display text-lg font-semibold text-white">Quizzes</h2>
        <span className="text-xs text-slate-500">{quizzes.length}</span>
      </div>

      {error && (
        <div className="mb-3">
          <Banner tone="error">{error}</Banner>
        </div>
      )}
      {loading && <p className="text-sm text-slate-500">Loading…</p>}
      {!loading && quizzes.length === 0 && (
        <Banner tone="info">
          No quizzes yet. Generate one with AI, or run{" "}
          <span className="font-mono">make seed</span>.
        </Banner>
      )}

      <div className="space-y-2">
        {quizzes.map((quiz) => (
          <div
            key={quiz.id}
            className="rounded-2xl border border-white/8 bg-white/[0.03] p-3.5"
          >
            <div className="flex items-start justify-between gap-3">
              <button
                type="button"
                onClick={() => setOpenId(openId === quiz.id ? null : quiz.id)}
                className="min-w-0 flex-1 text-left"
              >
                <div className="truncate font-medium text-slate-100">{quiz.title}</div>
                <div className="text-xs text-slate-500">
                  {quiz.question_count} questions · {quiz.base_points} pts + up to{" "}
                  {quiz.speed_bonus_max} speed
                </div>
              </button>
              <div className="flex shrink-0 gap-2">
                <Button
                  onClick={() => onLaunch(quiz.id)}
                  disabled={busy || quiz.question_count === 0}
                >
                  Launch
                </Button>
                <Button variant="ghost" onClick={() => removeQuiz(quiz)} disabled={busy}>
                  Delete
                </Button>
              </div>
            </div>

            {openId === quiz.id && (
              <div className="mt-4 border-t border-white/8 pt-4">
                {!detail && <Spinner />}
                {detail?.questions.map((question) => (
                  <div key={question.id} className="mb-4 last:mb-0">
                    <div className="flex items-start justify-between gap-3">
                      <p className="text-sm font-medium text-slate-200">
                        {question.position + 1}. {question.prompt}
                      </p>
                      <button
                        type="button"
                        onClick={() => removeQuestion(quiz.id, question.id)}
                        disabled={busy}
                        className="shrink-0 text-xs text-slate-500 hover:text-coral-400"
                      >
                        remove
                      </button>
                    </div>
                    <ul className="mt-1.5 space-y-0.5">
                      {question.choices.map((choice, i) => (
                        <li
                          key={i}
                          className={clsx(
                            "text-sm",
                            // The answer key is visible here and nowhere else. The participant
                            // API has no field for it at all (docs/04 §4.3).
                            i === question.correct_index
                              ? "font-medium text-mint-400"
                              : "text-slate-500",
                          )}
                        >
                          {i === question.correct_index ? "✓" : "·"} {choice}
                        </li>
                      ))}
                    </ul>
                    {question.explanation && (
                      <p className="mt-1 text-xs text-slate-600">{question.explanation}</p>
                    )}
                  </div>
                ))}
                {detail?.questions.length === 0 && (
                  <Banner tone="info">
                    This quiz has no questions, so it cannot be launched.
                  </Banner>
                )}
              </div>
            )}
          </div>
        ))}
      </div>
    </Card>
  );
}
