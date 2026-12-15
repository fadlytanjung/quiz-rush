/** AI quiz generation (docs/10 §3). */

import { useState } from "react";

import type { GenerateQuizResponse } from "@/entities/admin/types";
import { adminApi } from "@/shared/api/adminClient";
import { ApiError } from "@/shared/api/client";
import { Banner, Button, Card, Spinner, TextInput } from "@/shared/ui/primitives";

const DIFFICULTIES = ["beginner", "intermediate", "advanced"];

export function GenerateQuiz({
  enabled,
  model,
  onGenerated,
}: {
  enabled: boolean;
  model: string | null;
  onGenerated: () => void;
}) {
  const [topic, setTopic] = useState("");
  const [count, setCount] = useState(10);
  const [difficulty, setDifficulty] = useState("intermediate");
  const [choiceCount, setChoiceCount] = useState(4);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<GenerateQuizResponse | null>(null);

  if (!enabled) {
    return (
      <Card>
        <h2 className="mb-2 font-display text-lg font-semibold text-white">Generate with AI</h2>
        <Banner tone="info">
          AI generation is off on this deployment. Set <span className="font-mono">GEMINI_API_KEY</span>{" "}
          to enable it — everything else keeps working without it.
        </Banner>
      </Card>
    );
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setResult(null);
    setBusy(true);
    try {
      const generated = await adminApi.generate({
        topic: topic.trim(),
        question_count: count,
        difficulty,
        choice_count: choiceCount,
        language_note: note.trim() || null,
      });
      setResult(generated);
      setTopic("");
      onGenerated();
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  const shortfall = result ? result.requested_count - result.question_count : 0;

  return (
    <Card>
      <div className="mb-4 flex items-baseline justify-between gap-3">
        <h2 className="font-display text-lg font-semibold text-white">Generate with AI</h2>
        {model && <span className="font-mono text-xs text-slate-500">{model}</span>}
      </div>

      <form onSubmit={submit} className="space-y-4">
        <div>
          <label htmlFor="topic" className="mb-1.5 block text-sm text-slate-300">
            Topic
          </label>
          <TextInput
            id="topic"
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            placeholder="phrasal verbs for business email"
            maxLength={200}
            required
          />
        </div>

        <div className="grid grid-cols-3 gap-3">
          <Field label="Questions">
            <select
              value={count}
              onChange={(e) => setCount(Number(e.target.value))}
              className="w-full rounded-xl border border-white/12 bg-ink-900/70 px-3 py-2.5 text-slate-100"
            >
              {[5, 10, 15, 20].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Difficulty">
            <select
              value={difficulty}
              onChange={(e) => setDifficulty(e.target.value)}
              className="w-full rounded-xl border border-white/12 bg-ink-900/70 px-3 py-2.5 text-slate-100 capitalize"
            >
              {DIFFICULTIES.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Options">
            <select
              value={choiceCount}
              onChange={(e) => setChoiceCount(Number(e.target.value))}
              className="w-full rounded-xl border border-white/12 bg-ink-900/70 px-3 py-2.5 text-slate-100"
            >
              {[2, 3, 4, 5, 6].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </Field>
        </div>

        <div>
          <label htmlFor="note" className="mb-1.5 block text-sm text-slate-300">
            Extra steer <span className="text-slate-600">(optional)</span>
          </label>
          <TextInput
            id="note"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="learners are Indonesian speakers"
            maxLength={500}
          />
        </div>

        {error && <Banner tone="error">{error}</Banner>}

        <Button type="submit" disabled={busy || topic.trim().length < 3} className="w-full">
          {busy && <Spinner />}
          {busy ? "Generating…" : "Generate quiz"}
        </Button>
      </form>

      {result && (
        <div className="mt-5 space-y-3">
          <Banner tone="success">
            Created <span className="font-semibold">{result.title}</span> with{" "}
            {result.question_count} questions.
          </Banner>

          {/* A generation that quietly drops half its output looks exactly like one that
              worked. Surfacing the shortfall and every warning is what lets an admin tell
              those apart (docs/10 §3.3). */}
          {shortfall > 0 && (
            <Banner tone="error">
              {shortfall} of {result.requested_count} questions failed validation and were not
              saved.
            </Banner>
          )}

          {result.warnings.length > 0 && (
            <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-3">
              <p className="mb-2 text-xs font-medium tracking-wide text-slate-400 uppercase">
                Validator notes
              </p>
              <ul className="space-y-1.5 text-sm">
                {result.warnings.map((w, i) => (
                  <li key={i} className="text-slate-400">
                    <span
                      className={
                        w.action === "dropped" ? "text-coral-400" : "text-gold-400"
                      }
                    >
                      {w.action}
                    </span>{" "}
                    — {w.issue}
                    <div className="truncate text-xs text-slate-600">{w.prompt}</div>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <label className="mb-1.5 block text-sm text-slate-300">{label}</label>
      {children}
    </div>
  );
}
