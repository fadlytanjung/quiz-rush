import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { saveParticipantToken } from "@/features/play/useQuizSession";
import { ApiError, api } from "@/shared/api/client";
import { Banner, Button, Card, Spinner, TextInput } from "@/shared/ui/primitives";
import { useQuizStore } from "@/store/quizStore";

/** Friendly copy for the error codes a join can produce (docs/04 §1.2). */
const MESSAGES: Record<string, string> = {
  session_not_found: "No quiz found with that code. Double-check it with your host.",
  session_ended: "That quiz has already finished.",
  name_taken: "Someone in this quiz is already using that name. Try another.",
  session_full: "This quiz is full.",
  validation_error: "Please enter a name between 1 and 24 characters.",
};

export function JoinPage() {
  const navigate = useNavigate();
  const { code: codeFromUrl } = useParams<{ code: string }>();
  const reset = useQuizStore((s) => s.reset);

  // A shared link (`/join/ABC123`) prefills the code, so a player only types their name.
  const [code, setCode] = useState((codeFromUrl ?? "").toUpperCase());
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const result = await api.join(code.trim(), name.trim());
      saveParticipantToken(result.participant_token);
      reset();
      navigate(`/play/${result.session.join_code}`);
    } catch (err) {
      const apiError = err as ApiError;
      setError(MESSAGES[apiError.code] ?? apiError.message ?? "Could not join. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-dvh max-w-lg flex-col justify-center px-5 py-10">
      <header className="mb-8 text-center">
        <div className="mb-3 text-5xl">⚡</div>
        <h1 className="font-display text-4xl font-bold tracking-tight text-white">QuizRush</h1>
        <p className="mt-2 text-slate-400">
          Live vocabulary quizzes. Answer fast — speed is worth points.
        </p>
      </header>

      <Card>
        <form onSubmit={submit} className="space-y-4">
          <div>
            <label htmlFor="code" className="mb-2 block text-sm font-medium text-slate-300">
              Quiz code
            </label>
            <TextInput
              id="code"
              value={code}
              onChange={(e) => setCode(e.target.value.toUpperCase())}
              placeholder="DEMO01"
              // Codes are read aloud across a room, so we uppercase as you type and let the
              // server normalise anyway (F1 AC-6).
              autoCapitalize="characters"
              autoComplete="off"
              spellCheck={false}
              maxLength={16}
              required
              className="text-center font-display text-2xl font-bold tracking-[0.35em]"
            />
          </div>

          <div>
            <label htmlFor="name" className="mb-2 block text-sm font-medium text-slate-300">
              Your name
            </label>
            <TextInput
              id="name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Alex"
              maxLength={24}
              required
            />
          </div>

          {error && <Banner tone="error">{error}</Banner>}

          <Button
            type="submit"
            size="lg"
            className="w-full"
            disabled={busy || !code.trim() || !name.trim()}
          >
            {busy ? <Spinner /> : null}
            {busy ? "Joining…" : "Join quiz"}
          </Button>
        </form>
      </Card>

      <p className="mt-6 text-center text-sm text-slate-500">
        Running the demo? Use code <span className="font-mono text-slate-300">DEMO01</span>, or{" "}
        <button
          type="button"
          onClick={() => navigate("/host")}
          className="text-brand-400 underline-offset-4 hover:underline"
        >
          host a quiz
        </button>
        .
      </p>
    </main>
  );
}
