/** The learner's screen: lobby → question → feedback → final standings. */

import clsx from "clsx";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useMemo } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { Leaderboard } from "@/features/leaderboard/Leaderboard";
import {
  clearParticipantToken,
  loadParticipantToken,
  useCountdown,
  useQuizSession,
} from "@/features/play/useQuizSession";
import { Banner, Button, Card, ConnectionPill } from "@/shared/ui/primitives";
import { useQuizStore } from "@/store/quizStore";

export function PlayPage() {
  const navigate = useNavigate();
  const { code } = useParams<{ code: string }>();
  const token = useMemo(() => loadParticipantToken(), []);

  const {
    connection,
    session,
    participant,
    question,
    deadlineAt,
    clockSkewMs,
    leaderboard,
    ownEntry,
    answered,
    feedback,
    reveal,
    finished,
    finalLeaderboard,
    error,
  } = useQuizStore();

  const { submitAnswer } = useQuizSession(token);
  const remainingMs = useCountdown(deadlineAt, clockSkewMs);

  useEffect(() => {
    // Opening a play URL without having joined sends you to the join form with the code
    // prefilled, rather than to a blank home page.
    if (!token) navigate(code ? `/join/${code}` : "/", { replace: true });
  }, [token, code, navigate]);

  if (!token) return null;

  const showLobby = !question && !finished;

  return (
    <main className="mx-auto min-h-dvh max-w-6xl px-4 py-5 sm:px-6">
      <header className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className="truncate font-display text-xl font-bold text-white">
            {session?.quiz_title ?? "Loading…"}
          </h1>
          <p className="text-sm text-slate-500">
            Code <span className="font-mono text-slate-400">{session?.join_code ?? "—"}</span>
            {/* Once it's over, the question counter is stale trivia — say "Finished" instead. */}
            {finished
              ? " · Finished"
              : session &&
                session.current_question_index >= 0 && (
                  <>
                    {" · "}Question {session.current_question_index + 1} of{" "}
                    {session.question_count}
                  </>
                )}
          </p>
        </div>

        <div className="flex items-center gap-3">
          {participant && (
            <div className="text-right">
              <div className="font-display text-2xl font-bold tabular-nums text-white">
                {participant.score}
              </div>
              <div className="-mt-1 text-xs text-slate-500">your score</div>
            </div>
          )}
          <ConnectionPill state={connection} />
        </div>
      </header>

      {/* A reconnect is normal, not an incident — say so plainly rather than alarming anyone.
          Nothing is lost: the server resumes from the token (F6). */}
      {connection === "reconnecting" && (
        <div className="mb-4">
          <Banner tone="info">
            Connection dropped — reconnecting. Your score is safe.
          </Banner>
        </div>
      )}
      {error && (
        <div className="mb-4">
          <Banner tone="error">{error}</Banner>
        </div>
      )}

      {/* Once finished, the final card carries the standings — a second copy alongside it is
          just noise, so the layout collapses to one column. */}
      <div className={finished ? "grid gap-5" : "grid gap-5 lg:grid-cols-[1fr_360px]"}>
        <section className={finished ? "mx-auto w-full max-w-2xl" : undefined}>
          {finished ? (
            <FinalCard
              frame={finalLeaderboard ?? leaderboard}
              meId={participant?.id}
              onLeave={() => {
                clearParticipantToken();
                navigate("/");
              }}
            />
          ) : showLobby ? (
            <LobbyCard participantCount={session?.participant_count ?? 0} />
          ) : (
            <QuestionCard
              key={question!.id}
              prompt={question!.prompt}
              choices={question!.choices}
              remainingMs={remainingMs}
              limitSeconds={question!.time_limit_seconds}
              answered={answered}
              chosenIndex={feedback?.questionId === question!.id ? feedback.choiceIndex : null}
              revealedIndex={
                reveal?.questionId === question!.id
                  ? reveal.correctIndex
                  : feedback?.questionId === question!.id
                    ? feedback.correctIndex
                    : null
              }
              onAnswer={(index) => submitAnswer(question!.id, index)}
            />
          )}

          <AnimatePresence>
            {feedback && question && feedback.questionId === question.id && (
              <FeedbackBar feedback={feedback} />
            )}
          </AnimatePresence>

          {reveal?.explanation && question && reveal.questionId === question.id && (
            <div className="mt-4">
              <Banner tone="info">{reveal.explanation}</Banner>
            </div>
          )}
        </section>

        {!finished && (
          <aside>
            <Card className="p-4 sm:p-5">
              <Leaderboard frame={leaderboard} meId={participant?.id} ownEntry={ownEntry} />
            </Card>
          </aside>
        )}
      </div>
    </main>
  );
}

function LobbyCard({ participantCount }: { participantCount: number }) {
  return (
    <Card className="flex min-h-[320px] flex-col items-center justify-center text-center">
      <motion.div
        animate={{ scale: [1, 1.08, 1] }}
        transition={{ repeat: Infinity, duration: 2.2 }}
        className="mb-4 text-5xl"
      >
        ⏳
      </motion.div>
      <h2 className="font-display text-2xl font-semibold text-white">You're in!</h2>
      <p className="mt-2 max-w-sm text-slate-400">
        Waiting for the host to start. {participantCount}{" "}
        {participantCount === 1 ? "player is" : "players are"} here.
      </p>
    </Card>
  );
}

function QuestionCard({
  prompt,
  choices,
  remainingMs,
  limitSeconds,
  answered,
  chosenIndex,
  revealedIndex,
  onAnswer,
}: {
  prompt: string;
  choices: string[];
  remainingMs: number | null;
  limitSeconds: number;
  answered: boolean;
  chosenIndex: number | null;
  revealedIndex: number | null;
  onAnswer: (index: number) => void;
}) {
  const seconds = remainingMs == null ? null : Math.ceil(remainingMs / 1000);
  const pct = remainingMs == null ? 0 : Math.max(0, remainingMs / (limitSeconds * 1000));
  const urgent = seconds != null && seconds <= 5;

  return (
    <Card>
      <div className="mb-5">
        <div className="mb-2 flex items-center justify-between text-sm">
          <span className="text-slate-500">
            {answered ? "Answer locked in" : "Pick your answer"}
          </span>
          {seconds != null && (
            <span
              className={clsx(
                "font-display text-lg font-bold tabular-nums",
                urgent ? "text-coral-400" : "text-slate-300",
              )}
            >
              {seconds}s
            </span>
          )}
        </div>
        {/* Cosmetic: the server owns the deadline. This is here to create urgency, not to
            decide anything (ADR-002). */}
        <div className="h-1.5 overflow-hidden rounded-full bg-white/8">
          <motion.div
            className={clsx("h-full rounded-full", urgent ? "bg-coral-500" : "bg-brand-500")}
            animate={{ width: `${pct * 100}%` }}
            transition={{ ease: "linear", duration: 0.12 }}
          />
        </div>
      </div>

      <h2 className="mb-6 font-display text-2xl leading-snug font-semibold text-white sm:text-3xl">
        {prompt}
      </h2>

      <div className="grid gap-3 sm:grid-cols-2">
        {choices.map((choice, index) => {
          const isChosen = chosenIndex === index;
          const isCorrect = revealedIndex === index;
          const isWrongChoice = isChosen && revealedIndex != null && revealedIndex !== index;

          return (
            <button
              key={index}
              type="button"
              disabled={answered}
              onClick={() => onAnswer(index)}
              className={clsx(
                "flex items-center gap-3 rounded-2xl border px-4 py-4 text-left transition",
                "disabled:cursor-default",
                isCorrect && "border-mint-400/60 bg-mint-500/18",
                isWrongChoice && "border-coral-400/60 bg-coral-500/18",
                !isCorrect &&
                  !isWrongChoice &&
                  isChosen &&
                  "border-brand-400/60 bg-brand-500/18",
                !isChosen &&
                  !isCorrect &&
                  "border-white/10 bg-white/[0.04] enabled:hover:border-brand-400/50 enabled:hover:bg-white/[0.08]",
                answered && !isChosen && !isCorrect && "opacity-50",
              )}
            >
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-white/8 font-display text-sm font-bold">
                {String.fromCharCode(65 + index)}
              </span>
              <span className="font-medium text-slate-100">{choice}</span>
            </button>
          );
        })}
      </div>
    </Card>
  );
}

function FeedbackBar({
  feedback,
}: {
  feedback: NonNullable<ReturnType<typeof useQuizStore.getState>["feedback"]>;
}) {
  const tone = feedback.correct && !feedback.isLate ? "success" : "error";
  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0 }}
      className="mt-4"
    >
      <div
        className={clsx(
          "flex items-center justify-between rounded-2xl border px-5 py-4",
          tone === "success"
            ? "border-mint-500/35 bg-mint-500/10"
            : "border-coral-500/35 bg-coral-500/10",
        )}
      >
        <div>
          <div
            className={clsx(
              "font-display text-lg font-bold",
              tone === "success" ? "text-mint-400" : "text-coral-400",
            )}
          >
            {feedback.isLate
              ? "Too slow!"
              : feedback.correct
                ? "Correct!"
                : "Not quite."}
          </div>
          {/* Surfacing a replayed submission is honest, and it explains why a frantic
              double-tap did not double the score (F4 AC-3). */}
          <div className="text-sm text-slate-400">
            {feedback.duplicate
              ? "You'd already answered — showing your original result."
              : feedback.correct && !feedback.isLate
                ? "Nice and quick."
                : "The correct answer is highlighted."}
          </div>
        </div>
        <div className="text-right">
          <div className="font-display text-2xl font-bold tabular-nums text-white">
            +{feedback.pointsAwarded}
          </div>
          <div className="-mt-1 text-xs text-slate-500">{feedback.totalScore} total</div>
        </div>
      </div>
    </motion.div>
  );
}

function FinalCard({
  frame,
  meId,
  onLeave,
}: {
  frame: ReturnType<typeof useQuizStore.getState>["leaderboard"];
  meId?: string;
  onLeave: () => void;
}) {
  const mine = frame?.entries.find((e) => e.participant_id === meId);
  return (
    <Card className="text-center">
      <div className="mb-3 text-5xl">🏁</div>
      <h2 className="font-display text-3xl font-bold text-white">That's a wrap!</h2>
      {mine && (
        <p className="mt-2 text-slate-400">
          You finished <span className="font-semibold text-white">#{mine.rank}</span> with{" "}
          <span className="font-semibold text-white">{mine.score}</span> points.
        </p>
      )}
      <div className="mt-6 text-left">
        <Leaderboard frame={frame} meId={meId} compact />
      </div>
      <Button variant="ghost" className="mt-6" onClick={onLeave}>
        Leave quiz
      </Button>
    </Card>
  );
}
