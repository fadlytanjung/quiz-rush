/**
 * The live leaderboard.
 *
 * The animation is the point, not decoration: a row that *slides* from 4th to 2nd communicates
 * "you just passed someone" in a way a re-rendered number never does. Motion's `layout` prop
 * does the work — we render rows in server order and let the library tween the positions.
 *
 * Ordering is always the server's. Sorting locally would eventually disagree with the server's
 * tie-break, and the leaderboard would flicker between two orderings.
 */

import clsx from "clsx";
import { AnimatePresence, motion } from "motion/react";

import type { LeaderboardEntry, LeaderboardFrame } from "@/entities/session/types";

interface Props {
  frame: LeaderboardFrame | null;
  /** Highlights the viewer's own row. */
  meId?: string | null;
  ownEntry?: LeaderboardEntry | null;
  compact?: boolean;
}

const MEDALS: Record<number, string> = { 1: "🥇", 2: "🥈", 3: "🥉" };

export function Leaderboard({ frame, meId, ownEntry, compact = false }: Props) {
  if (!frame) {
    return (
      <div className="py-10 text-center text-sm text-slate-500">Waiting for scores…</div>
    );
  }

  if (frame.entries.length === 0) {
    return (
      <div className="py-10 text-center text-sm text-slate-500">
        No one has joined yet. Share the code!
      </div>
    );
  }

  return (
    <div>
      <div className="mb-3 flex items-baseline justify-between">
        <h2 className="font-display text-lg font-semibold text-slate-100">Leaderboard</h2>
        <span className="text-xs text-slate-500">
          {frame.participant_count} {frame.participant_count === 1 ? "player" : "players"}
        </span>
      </div>

      <ol className="space-y-2">
        <AnimatePresence initial={false}>
          {frame.entries.map((entry) => (
            <Row
              key={entry.participant_id}
              entry={entry}
              isMe={entry.participant_id === meId}
              compact={compact}
            />
          ))}
        </AnimatePresence>
      </ol>

      {/* Outside the top N, the server attaches your own row. In a 300-person session most
          people are never in the top 20, and a leaderboard that never mentions you is
          demotivating (F5 AC-5). */}
      {ownEntry && !frame.entries.some((e) => e.participant_id === meId) && (
        <>
          <div className="my-3 flex items-center gap-3 text-xs text-slate-600">
            <span className="h-px flex-1 bg-white/10" />
            your position
            <span className="h-px flex-1 bg-white/10" />
          </div>
          <ol>
            <Row entry={ownEntry} isMe compact={compact} />
          </ol>
        </>
      )}
    </div>
  );
}

function Row({
  entry,
  isMe,
  compact,
}: {
  entry: LeaderboardEntry;
  isMe: boolean;
  compact: boolean;
}) {
  return (
    <motion.li
      layout
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, height: 0 }}
      transition={{ type: "spring", stiffness: 420, damping: 34 }}
      className={clsx(
        "flex items-center gap-3 rounded-2xl border px-3.5 transition-colors",
        compact ? "py-2" : "py-3",
        isMe
          ? "border-brand-400/45 bg-brand-500/15"
          : "border-white/8 bg-white/[0.035] hover:bg-white/[0.06]",
      )}
    >
      {/* A medal on a player with nothing on the board reads as a bug. Ranks are still real —
          they just aren't worth celebrating until someone has actually scored. */}
      <span
        className={clsx(
          "grid h-8 w-8 shrink-0 place-items-center rounded-xl text-sm font-bold tabular-nums",
          entry.rank <= 3 && entry.score > 0
            ? "bg-white/10"
            : "bg-white/5 text-slate-400",
        )}
      >
        {entry.score > 0 ? (MEDALS[entry.rank] ?? entry.rank) : entry.rank}
      </span>

      <span className="min-w-0 flex-1 truncate font-medium text-slate-100">
        {entry.display_name}
        {isMe && <span className="ml-2 text-xs font-normal text-brand-400">you</span>}
      </span>

      {!compact && (
        <span className="shrink-0 text-xs text-slate-500">{entry.correct_count} ✓</span>
      )}

      {/* Tabular figures: without them, digits change width and the whole column jitters on
          every update — which on a leaderboard that updates constantly is very visible. */}
      <motion.span
        key={entry.score}
        initial={{ scale: 1.25, color: "#35e0a1" }}
        animate={{ scale: 1, color: "#e8ecf8" }}
        transition={{ duration: 0.4 }}
        className="w-16 shrink-0 text-right font-display text-lg font-bold tabular-nums"
      >
        {entry.score}
      </motion.span>
    </motion.li>
  );
}
