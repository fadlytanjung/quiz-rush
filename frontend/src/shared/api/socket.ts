/**
 * The quiz WebSocket, with reconnect-and-resume (F6).
 *
 * A dropped socket must never cost a participant their game. Everything needed to recover lives
 * in the participant token plus the server's `joined` snapshot, so reconnecting is: open a
 * socket, send the token, receive the current state. There is nothing to replay and no gap to
 * reconcile — and because it is the same code path as the first connect, the resume path is
 * exercised every single time anyone connects (docs/05 §5.2).
 */

import type { ClientFrame, ServerFrame } from "@/entities/session/frames";

const WS_BASE =
  import.meta.env.VITE_WS_BASE_URL ??
  `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/v1`;

export type ConnectionState = "connecting" | "open" | "reconnecting" | "closed";

export interface QuizSocketHandlers {
  onFrame: (frame: ServerFrame) => void;
  onStateChange: (state: ConnectionState) => void;
}

/** 0.5s, 1s, 2s, 4s, 8s, then hold at 10s. */
const BACKOFF_MS = [500, 1000, 2000, 4000, 8000, 10000];

export class QuizSocket {
  private ws: WebSocket | null = null;
  private attempt = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private closedByUs = false;

  /**
   * @param joinFrame  the first frame — a player's `join`, or a host's `join_host`. Both
   *   connect to the same endpoint; the credential decides which one you become (docs/11 §2).
   * @param ackType    the frame that means "the server accepted us", used to reset the backoff.
   */
  constructor(
    private readonly joinFrame: ClientFrame,
    private readonly handlers: QuizSocketHandlers,
    private readonly ackType: string = "joined",
  ) {}

  connect(): void {
    this.closedByUs = false;
    this.handlers.onStateChange(this.attempt === 0 ? "connecting" : "reconnecting");

    const ws = new WebSocket(`${WS_BASE}/sessions/stream`);
    this.ws = ws;

    ws.onopen = () => {
      // The credential rides in the first frame, never in the URL: query strings end up in
      // access logs and proxy logs (docs/04 §2).
      this.send(this.joinFrame);
    };

    ws.onmessage = (event) => {
      let frame: ServerFrame;
      try {
        frame = JSON.parse(event.data as string) as ServerFrame;
      } catch {
        return; // undecodable frame — drop it rather than tear down a healthy socket
      }

      if (frame.type === this.ackType) {
        // Only reset the backoff once the server has actually accepted us. Resetting on `open`
        // would turn a server that accepts then immediately rejects into a tight reconnect loop.
        this.attempt = 0;
        this.handlers.onStateChange("open");
      }
      this.handlers.onFrame(frame);
    };

    ws.onclose = () => {
      if (this.closedByUs) {
        this.handlers.onStateChange("closed");
        return;
      }
      this.scheduleReconnect();
    };

    ws.onerror = () => {
      // `onclose` always follows, and that is where reconnect belongs — handling both would
      // schedule two reconnects for one failure.
    };
  }

  private scheduleReconnect(): void {
    const base = BACKOFF_MS[Math.min(this.attempt, BACKOFF_MS.length - 1)] ?? 10000;
    // Jittered, so an instance dying does not bring every client back as one synchronised
    // thundering herd (docs/05 §5.2).
    const delay = base * (0.7 + Math.random() * 0.6);
    this.attempt += 1;
    this.handlers.onStateChange("reconnecting");
    this.timer = setTimeout(() => this.connect(), delay);
  }

  send(frame: ClientFrame): boolean {
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(frame));
    return true;
  }

  close(): void {
    this.closedByUs = true;
    if (this.timer) clearTimeout(this.timer);
    this.ws?.close();
    this.ws = null;
  }
}
