/**
 * The host screen — `/host/:code` (docs/11 §2).
 *
 * The presenter's view, Kahoot-style: a big join code to read out, players arriving live, the
 * current question **with the answer marked**, a live leaderboard, and the controls that drive
 * the session.
 *
 * A host does not play. There is no name, no score, and no way to answer — the server gives a
 * host connection no path to `submit_answer`, so this is a property of the protocol rather than
 * of this screen.
 */

import clsx from "clsx";
import { motion } from "motion/react";
import { useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { Leaderboard } from "@/features/leaderboard/Leaderboard";
import { useHostSession } from "@/features/host/useHostSession";
import { useCountdown } from "@/features/play/useQuizSession";
import { adminApi, loadAdminToken } from "@/shared/api/adminClient";
import { ApiError, api } from "@/shared/api/client";
import { Banner, Button, Card, ConnectionPill, Spinner } from "@/shared/ui/primitives";

const HOST_KEY = "quizrush.host";

interface StoredHost {
  sessionId: string;
  hostToken: string;
  joinCode: string;
}

function loadStoredHost(joinCode: string): StoredHost | null {
  try {
    const raw = sessionStorage.getItem(HOST_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StoredHost;
    return parsed.joinCode === joinCode ? parsed : null;
  } catch {
    return null;
  }
}

export function HostPage() {
  const { code } = useParams<{ code: string }>();
  const navigate = useNavigate();

  const joinCode = code?.toUpperCase();
  const stored = useMemo(() => (joinCode ? loadStoredHost(joinCode) : null), [joinCode]);
  const adminToken = useMemo(() => loadAdminToken(), []);

  const credentials = useMemo(
    () => ({ hostToken: stored?.hostToken, adminToken: adminToken ?? undefined }),
    [stored?.hostToken, adminToken],
  );

  const host = useHostSession(joinCode, credentials);
  const remainingMs = useCountdown(host.deadlineAt, host.clockSkewMs);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const sessionId = host.session?.id ?? stored?.sessionId;

  if (!joinCode) {
    navigate("/host", { replace: true });
    return null;
  }

  if (!stored?.hostToken && !adminToken) {
    return (
      <main className="mx-auto flex min-h-dvh max-w-lg flex-col justify-center px-5">
        <Card className="text-center">
          <div className="mb-3 text-4xl">🔑</div>
          <h1 className="font-display text-2xl font-bold text-white">
            You aren't the host of {joinCode}
          </h1>
          <p className="mt-2 text-slate-400">
            Hosting needs the token issued when the session was created, or an admin sign-in.
          </p>
          <div className="mt-6 flex justify-center gap-2">
            <Button onClick={() => navigate("/admin")}>Sign in as admin</Button>
            <Button variant="ghost" onClick={() => navigate("/")}>
              Join as a player
            </Button>
          </div>
        </Card>
      </main>
    );
  }

  async function act(fn: () => Promise<unknown>) {
    setActionError(null);
    setBusy(true);
    try {
      await fn();
    } catch (err) {
      setActionError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  const control = (action: "start" | "next" | "end") => () =>
    act(() => {
      if (!sessionId) throw new ApiError("invalid_state", "Session not loaded yet.", 409);
      // Admin credentials drive any session; a plain host uses the per-session token.
      if (adminToken) return adminApi[action](sessionId);
      return api[action](sessionId, stored!.hostToken);
    });

  const status = host.session?.status ?? "lobby";
  const index = host.session?.current_question_index ?? -1;
  const total = host.session?.question_count ?? 0;
  const seconds = remainingMs == null ? null : Math.ceil(remainingMs / 1000);
  const playerLink = `${location.origin}/play/${joinCode}`;

  if (!host.session) {
    return (
      <main className="grid min-h-dvh place-items-center">
        {host.error ? (
          <Card className="max-w-md text-center">
            <Banner tone="error">{host.error}</Banner>
            <Button className="mt-4" variant="ghost" onClick={() => navigate("/admin")}>
              Back to admin
            </Button>
          </Card>
        ) : (
          <Spinner />
        )}
      </main>
    );
  }

  return (
    <main className="mx-auto min-h-dvh max-w-6xl px-4 py-5 sm:px-6">
      <header className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="truncate font-display text-xl font-bold text-white">
              {host.session.quiz_title}
            </h1>
            <span className="rounded-full bg-brand-500/20 px-2 py-0.5 text-[10px] font-semibold tracking-wide text-brand-400 uppercase">
              hosting
            </span>
          </div>
          <p className="text-sm text-slate-500">
            {status === "ended"
              ? "Finished"
              : index >= 0
                ? `Question ${index + 1} of ${total}`
                : "Waiting to start"}
          </p>
        </div>
        <div className="flex items-center gap-3">
          <div className="text-right">
            <div className="font-display text-2xl font-bold tabular-nums text-white">
              {host.session.participant_count}
            </div>
            <div className="-mt-1 text-xs text-slate-500">players</div>
          </div>
          <ConnectionPill state={host.connection} />
        </div>
      </header>

      {actionError && (
        <div className="mb-4">
          <Banner tone="error">{actionError}</Banner>
        </div>
      )}

      <div className="grid gap-5 lg:grid-cols-[1fr_340px]">
        <section className="space-y-5">
          {status === "lobby" && (
            <Card className="text-center">
              <p className="text-sm text-slate-400">Players join with this code</p>
              <p className="my-3 font-display text-6xl font-bold tracking-[0.25em] text-white sm:text-7xl">
                {joinCode}
              </p>
              <button
                type="button"
                onClick={() => {
                  void navigator.clipboard?.writeText(playerLink);
                  setCopied(true);
                  setTimeout(() => setCopied(false), 1500);
                }}
                className="rounded-xl border border-white/12 bg-white/5 px-3 py-2 font-mono text-xs text-slate-400 hover:bg-white/10"
              >
                {copied ? "copied!" : playerLink}
              </button>

              <div className="mt-6">
                <Button size="lg" disabled={busy || total === 0} onClick={control("start")}>
                  {busy && <Spinner />}
                  Start quiz
                </Button>
              </div>
              <p className="mt-3 text-xs text-slate-600">
                You're the host — you won't be playing. Players wait here until you start.
              </p>
            </Card>
          )}

          {status === "active" && host.question && (
            <Card>
              <div className="mb-5 flex items-center justify-between text-sm">
                <span className="text-slate-500">
                  Question {host.question.index + 1} of {total}
                </span>
                {seconds != null && (
                  <span
                    className={clsx(
                      "font-display text-2xl font-bold tabular-nums",
                      seconds <= 5 ? "text-coral-400" : "text-slate-200",
                    )}
                  >
                    {seconds}s
                  </span>
                )}
              </div>

              <h2 className="mb-6 font-display text-2xl leading-snug font-semibold text-white sm:text-3xl">
                {host.question.prompt}
              </h2>

              <div className="grid gap-3 sm:grid-cols-2">
                {host.question.choices.map((choice, i) => {
                  const isAnswer = i === host.question!.correct_index;
                  const count = host.distribution?.[i];
                  return (
                    <div
                      key={i}
                      className={clsx(
                        "flex items-center gap-3 rounded-2xl border px-4 py-3.5",
                        // The host sees the key the whole time — that is the point of a
                        // presenter screen, and players never receive this field.
                        isAnswer
                          ? "border-mint-400/55 bg-mint-500/12"
                          : "border-white/10 bg-white/[0.04]",
                      )}
                    >
                      <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-white/8 font-display text-sm font-bold">
                        {String.fromCharCode(65 + i)}
                      </span>
                      <span className="flex-1 text-slate-100">{choice}</span>
                      {isAnswer && <span className="text-mint-400">✓</span>}
                      {count != null && (
                        <span className="text-sm tabular-nums text-slate-400">{count}</span>
                      )}
                    </div>
                  );
                })}
              </div>

              {host.question.explanation && (
                <p className="mt-4 text-sm text-slate-500">{host.question.explanation}</p>
              )}

              <div className="mt-6 flex flex-wrap gap-3">
                <Button size="lg" disabled={busy} onClick={control("next")}>
                  {index + 1 >= total ? "Finish quiz" : "Next question"}
                </Button>
                <Button variant="danger" disabled={busy} onClick={control("end")}>
                  End now
                </Button>
              </div>
            </Card>
          )}

          {status === "ended" && (
            <Card className="text-center">
              <div className="mb-3 text-5xl">🏁</div>
              <h2 className="font-display text-3xl font-bold text-white">Session finished</h2>
              <p className="mt-2 text-slate-400">
                {host.session.participant_count} players ·{" "}
                {host.session.question_count} questions
              </p>
              <div className="mt-6 text-left">
                <Leaderboard frame={host.finalLeaderboard ?? host.leaderboard} compact />
              </div>
              <Button className="mt-6" variant="ghost" onClick={() => navigate("/admin")}>
                Back to admin
              </Button>
            </Card>
          )}
        </section>

        {status !== "ended" && (
          <aside className="space-y-5">
            {status === "active" && (
              <Card className="p-4 text-center sm:p-5">
                <p className="text-xs text-slate-500">Join code</p>
                <p className="font-display text-3xl font-bold tracking-[0.2em] text-white">
                  {joinCode}
                </p>
              </Card>
            )}
            <Card className="p-4 sm:p-5">
              <Leaderboard frame={host.leaderboard} compact />
            </Card>
          </aside>
        )}
      </div>

      {status === "lobby" && host.leaderboard && host.leaderboard.entries.length > 0 && (
        <motion.p
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          className="mt-4 text-center text-sm text-slate-500"
        >
          {host.leaderboard.entries.map((e) => e.display_name).join(" · ")}
        </motion.p>
      )}
    </main>
  );
}
