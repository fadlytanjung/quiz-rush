/**
 * Owns the socket for the lifetime of a play session.
 *
 * The token is persisted to `sessionStorage` so a page refresh resumes the same participant
 * rather than stranding them — the server side of that is F6, and this is the half that makes
 * it reachable from a browser.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { QuizSocket } from "@/shared/api/socket";
import { useQuizStore } from "@/store/quizStore";

const TOKEN_KEY = "quizrush.participant_token";

export function saveParticipantToken(token: string): void {
  try {
    sessionStorage.setItem(TOKEN_KEY, token);
  } catch {
    // Private mode, or storage disabled. The session still works — it just will not survive a
    // refresh. Never let a storage failure break the game.
  }
}

export function loadParticipantToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function clearParticipantToken(): void {
  try {
    sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

export function useQuizSession(participantToken: string | null) {
  const socketRef = useRef<QuizSocket | null>(null);
  const applyFrame = useQuizStore((s) => s.applyFrame);
  const setConnection = useQuizStore((s) => s.setConnection);
  const markAnswered = useQuizStore((s) => s.markAnswered);

  useEffect(() => {
    if (!participantToken) return;

    const socket = new QuizSocket({ type: "join", participant_token: participantToken }, {
      onFrame: applyFrame,
      onStateChange: setConnection,
    });
    socketRef.current = socket;
    socket.connect();

    return () => {
      socket.close();
      socketRef.current = null;
    };
  }, [participantToken, applyFrame, setConnection]);

  const submitAnswer = useCallback(
    (questionId: string, choiceIndex: number) => {
      // Optimistic only about *having answered*, never about the score. Locking the choices
      // immediately makes the UI feel instant; predicting points would risk showing a number
      // the server disagrees with, and in a competitive context being right beats being early
      // (docs/05 §6.1).
      markAnswered();
      return socketRef.current?.send({
        type: "answer",
        question_id: questionId,
        choice_index: choiceIndex,
        client_msg_id: `${questionId}:${choiceIndex}`,
      });
    },
    [markAnswered],
  );

  return { submitAnswer };
}

/**
 * Milliseconds remaining on the current question, or null when none is open.
 *
 * Anchored to the server's `deadline_at`, corrected by the skew the server reports in each
 * `question_started` frame — so a client with a wrong system clock still sees a sane countdown.
 * It is cosmetic either way: the server decides lateness (ADR-002).
 */
export function useCountdown(deadlineAt: number | null, skewMs: number): number | null {
  const [remaining, setRemaining] = useState<number | null>(null);

  useEffect(() => {
    if (deadlineAt == null) {
      setRemaining(null);
      return;
    }

    const tick = () => setRemaining(Math.max(0, deadlineAt - (Date.now() + skewMs)));
    tick();
    // 100 ms: smooth enough for a progress bar, cheap enough to ignore.
    const id = setInterval(tick, 100);
    return () => clearInterval(id);
  }, [deadlineAt, skewMs]);

  return remaining;
}
