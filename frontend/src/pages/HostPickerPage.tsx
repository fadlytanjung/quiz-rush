/** `/host` — pick a quiz, create a session, then hand off to `/host/:code`. */

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiError, api } from "@/shared/api/client";
import { Banner, Button, Card, Spinner } from "@/shared/ui/primitives";

const HOST_KEY = "quizrush.host";

export function HostPickerPage() {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState<string | null>(null);

  const { data: quizzes, isLoading } = useQuery({
    queryKey: ["quizzes"],
    queryFn: api.listQuizzes,
  });

  async function create(quizId: string) {
    setError(null);
    setCreating(quizId);
    try {
      const result = await api.createSession(quizId);
      // The host token is shown once and stored per tab — only its hash lives on the server
      // (docs/03 §2.3), so closing this tab ends your ability to drive the session.
      sessionStorage.setItem(
        HOST_KEY,
        JSON.stringify({
          sessionId: result.session.id,
          hostToken: result.host_token,
          joinCode: result.session.join_code,
        }),
      );
      navigate(`/host/${result.session.join_code}`);
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setCreating(null);
    }
  }

  return (
    <main className="mx-auto min-h-dvh max-w-2xl px-5 py-12">
      <h1 className="font-display text-3xl font-bold text-white">Host a quiz</h1>
      <p className="mt-2 mb-8 text-slate-400">
        Pick a quiz to open a live session. You'll get a code to share — and you'll be hosting,
        not playing.
      </p>

      {error && (
        <div className="mb-4">
          <Banner tone="error">{error}</Banner>
        </div>
      )}
      {isLoading && <Spinner />}
      {quizzes?.length === 0 && (
        <Banner tone="info">
          No quizzes yet. Generate one in the <button
            type="button"
            className="text-brand-400 underline-offset-4 hover:underline"
            onClick={() => navigate("/admin")}
          >
            admin console
          </button>, or run <span className="font-mono">make seed</span>.
        </Banner>
      )}

      <div className="space-y-3">
        {quizzes?.map((quiz) => (
          <Card key={quiz.id} className="flex items-center justify-between gap-4 p-5">
            <div className="min-w-0">
              <h2 className="truncate font-display text-lg font-semibold text-white">
                {quiz.title}
              </h2>
              <p className="text-sm text-slate-500">{quiz.question_count} questions</p>
            </div>
            <Button
              onClick={() => create(quiz.id)}
              disabled={creating !== null || quiz.question_count === 0}
            >
              {creating === quiz.id && <Spinner />}
              Start session
            </Button>
          </Card>
        ))}
      </div>

      <p className="mt-8 text-center text-sm text-slate-500">
        Managing content?{" "}
        <button
          type="button"
          onClick={() => navigate("/admin")}
          className="text-brand-400 underline-offset-4 hover:underline"
        >
          Open the admin console
        </button>
      </p>
    </main>
  );
}
