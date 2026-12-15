/** Live session control, including simulated participants (docs/10 §4). */

import clsx from "clsx";
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import type { SessionAdmin } from "@/entities/admin/types";
import type { LeaderboardFrame } from "@/entities/session/types";
import { Leaderboard } from "@/features/leaderboard/Leaderboard";
import { adminApi } from "@/shared/api/adminClient";
import { ApiError, api } from "@/shared/api/client";
import { Banner, Button, Card, Spinner } from "@/shared/ui/primitives";

export function SessionManager({
  sessions,
  loading,
  maxBots,
  onChanged,
}: {
  sessions: SessionAdmin[];
  loading: boolean;
  maxBots: number;
  onChanged: () => void;
}) {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [board, setBoard] = useState<LeaderboardFrame | null>(null);

  const refreshBoard = useCallback(async (sessionId: string) => {
    try {
      setBoard(await api.getLeaderboard(sessionId, 10));
    } catch {
      /* transient */
    }
  }, []);

  useEffect(() => {
    if (!openId) {
      setBoard(null);
      return;
    }
    void refreshBoard(openId);
    // The admin console polls rather than holding a socket. It is one screen on a presenter's
    // laptop, and adding a host role to the participant protocol would complicate the stream
    // for every learner in order to serve one person.
    const id = setInterval(() => {
      void refreshBoard(openId);
      onChanged();
    }, 1500);
    return () => clearInterval(id);
  }, [openId, refreshBoard, onChanged]);

  async function act(sessionId: string, fn: () => Promise<unknown>) {
    setError(null);
    setBusyId(sessionId);
    try {
      await fn();
      onChanged();
      if (openId === sessionId) await refreshBoard(sessionId);
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <Card>
      <div className="mb-4 flex items-baseline justify-between">
        <h2 className="font-display text-lg font-semibold text-white">Live sessions</h2>
        <span className="text-xs text-slate-500">{sessions.length}</span>
      </div>

      {error && (
        <div className="mb-3">
          <Banner tone="error">{error}</Banner>
        </div>
      )}
      {loading && <Spinner />}
      {!loading && sessions.length === 0 && (
        <Banner tone="info">
          No live sessions. Launch a quiz to create one — you'll get a join code to share.
        </Banner>
      )}

      <div className="space-y-2">
        {sessions.map((session) => {
          const busy = busyId === session.id;
          const open = openId === session.id;
          return (
            <div
              key={session.id}
              className="rounded-2xl border border-white/8 bg-white/[0.03] p-3.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <button
                  type="button"
                  onClick={() => setOpenId(open ? null : session.id)}
                  className="min-w-0 flex-1 text-left"
                >
                  <div className="flex items-center gap-2">
                    <span className="font-display text-xl font-bold tracking-widest text-white">
                      {session.join_code}
                    </span>
                    <StatusPill status={session.status} />
                  </div>
                  <div className="truncate text-xs text-slate-500">
                    {session.quiz_title} · {session.participant_count} players
                    {session.bot_count > 0 && ` (${session.bot_count} 🤖)`}
                    {session.status === "active" &&
                      ` · Q${session.current_question_index + 1}/${session.question_count}`}
                  </div>
                </button>

                <div className="flex shrink-0 gap-2">
                  {session.status !== "ended" && (
                    <Button
                      variant="ghost"
                      onClick={() => navigate(`/host/${session.join_code}`)}
                    >
                      Host view
                    </Button>
                  )}
                  {session.status === "lobby" && (
                    <Button
                      disabled={busy}
                      onClick={() => act(session.id, () => adminApi.start(session.id))}
                    >
                      Start
                    </Button>
                  )}
                  {session.status === "active" && (
                    <Button
                      disabled={busy}
                      onClick={() => act(session.id, () => adminApi.next(session.id))}
                    >
                      {session.current_question_index + 1 >= session.question_count
                        ? "Finish"
                        : "Next"}
                    </Button>
                  )}
                  {session.status !== "ended" && (
                    <Button
                      variant="ghost"
                      disabled={busy}
                      onClick={() => act(session.id, () => adminApi.end(session.id))}
                    >
                      End
                    </Button>
                  )}
                </div>
              </div>

              {open && (
                <div className="mt-4 grid gap-4 border-t border-white/8 pt-4 sm:grid-cols-2">
                  <BotControls
                    sessionId={session.id}
                    disabled={session.status === "ended"}
                    maxBots={maxBots}
                    currentBots={session.bot_count}
                    onChanged={onChanged}
                  />
                  <div>
                    <Leaderboard frame={board} compact />
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </Card>
  );
}

function StatusPill({ status }: { status: string }) {
  return (
    <span
      className={clsx(
        "rounded-full px-2 py-0.5 text-[10px] font-semibold tracking-wide uppercase",
        status === "active" && "bg-mint-500/20 text-mint-400",
        status === "lobby" && "bg-gold-400/20 text-gold-400",
        status === "ended" && "bg-white/10 text-slate-500",
      )}
    >
      {status}
    </span>
  );
}

/**
 * Add simulated players.
 *
 * This is the feature that makes a live leaderboard demonstrable by one person: the bots are
 * real participants scoring through the real path, so if they climb the board, the board works.
 */
function BotControls({
  sessionId,
  disabled,
  maxBots,
  currentBots,
  onChanged,
}: {
  sessionId: string;
  disabled: boolean;
  maxBots: number;
  currentBots: number;
  onChanged: () => void;
}) {
  const [count, setCount] = useState(5);
  const [accuracy, setAccuracy] = useState(0.7);
  const [speed, setSpeed] = useState(3);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const remaining = Math.max(0, maxBots - currentBots);

  async function add() {
    setBusy(true);
    setNote(null);
    try {
      const result = await adminApi.addBots(sessionId, {
        count: Math.min(count, remaining),
        accuracy,
        think_seconds: speed,
      });
      setNote(`Added ${result.added}: ${result.names.join(", ")}`);
      onChanged();
    } catch (err) {
      setNote((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <h3 className="mb-3 text-sm font-semibold text-slate-200">
        Test players <span className="font-normal text-slate-500">({currentBots} active)</span>
      </h3>

      <div className="space-y-3">
        <Slider
          label={`How many: ${Math.min(count, remaining)}`}
          min={1}
          max={Math.max(1, Math.min(20, remaining))}
          step={1}
          value={count}
          onChange={setCount}
        />
        <Slider
          label={`Accuracy: ${Math.round(accuracy * 100)}%`}
          min={0}
          max={1}
          step={0.05}
          value={accuracy}
          onChange={setAccuracy}
        />
        <Slider
          label={`Think time: ${speed.toFixed(1)}s`}
          min={0.5}
          max={15}
          step={0.5}
          value={speed}
          onChange={setSpeed}
        />
      </div>

      <div className="mt-3 flex gap-2">
        <Button disabled={disabled || busy || remaining === 0} onClick={add}>
          {busy && <Spinner />}
          Add players
        </Button>
        {currentBots > 0 && (
          <Button
            variant="ghost"
            disabled={busy}
            onClick={async () => {
              await adminApi.clearBots(sessionId);
              setNote("Stopped. Their scores stay on the board.");
              onChanged();
            }}
          >
            Stop
          </Button>
        )}
      </div>

      {note && <p className="mt-2 text-xs text-slate-500">{note}</p>}
      <p className="mt-2 text-xs text-slate-600">
        They join now and answer as each question opens — through the same scoring path a human
        uses.
      </p>
    </div>
  );
}

function Slider({
  label,
  min,
  max,
  step,
  value,
  onChange,
}: {
  label: string;
  min: number;
  max: number;
  step: number;
  value: number;
  onChange: (v: number) => void;
}) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs text-slate-400">{label}</span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="w-full accent-brand-500"
      />
    </label>
  );
}
