/** Small shared UI pieces. Presentation only — no data fetching, no rules. */

import clsx from "clsx";
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode } from "react";

export function Card({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return <div className={clsx("glass rounded-3xl p-6 sm:p-8", className)}>{children}</div>;
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "ghost" | "danger";
  size?: "md" | "lg";
};

export function Button({
  variant = "primary",
  size = "md",
  className,
  children,
  ...props
}: ButtonProps) {
  return (
    <button
      {...props}
      className={clsx(
        "inline-flex items-center justify-center gap-2 rounded-2xl font-semibold",
        "transition active:translate-y-px disabled:cursor-not-allowed disabled:opacity-45",
        size === "lg" ? "px-7 py-4 text-base" : "px-5 py-2.5 text-sm",
        variant === "primary" &&
          "bg-brand-500 text-white shadow-lg shadow-brand-600/25 hover:bg-brand-400",
        variant === "ghost" &&
          "border border-white/12 bg-white/5 text-slate-200 hover:bg-white/10",
        variant === "danger" && "bg-coral-500/90 text-white hover:bg-coral-400",
        className,
      )}
    >
      {children}
    </button>
  );
}

export function TextInput({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      {...props}
      className={clsx(
        "w-full rounded-2xl border border-white/12 bg-ink-900/70 px-4 py-3.5",
        "text-base text-slate-100 placeholder:text-slate-500",
        "focus:border-brand-400 focus:outline-none",
        className,
      )}
    />
  );
}

/** Connection status. Always visible during a session — a silent socket is the worst failure. */
export function ConnectionPill({ state }: { state: string }) {
  const map: Record<string, { label: string; dot: string; text: string }> = {
    open: { label: "Live", dot: "bg-mint-400", text: "text-mint-400" },
    connecting: { label: "Connecting", dot: "bg-gold-400", text: "text-gold-400" },
    reconnecting: { label: "Reconnecting", dot: "bg-gold-400", text: "text-gold-400" },
    closed: { label: "Offline", dot: "bg-coral-400", text: "text-coral-400" },
  };
  const s = map[state] ?? map.closed!;
  return (
    <span
      className="inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/5 px-3 py-1 text-xs font-medium"
      role="status"
      aria-live="polite"
    >
      <span
        className={clsx(
          "h-1.5 w-1.5 rounded-full",
          s.dot,
          state !== "open" && "animate-pulse",
        )}
      />
      <span className={s.text}>{s.label}</span>
    </span>
  );
}

export function Banner({
  tone = "info",
  children,
}: {
  tone?: "info" | "error" | "success";
  children: ReactNode;
}) {
  return (
    <div
      role={tone === "error" ? "alert" : undefined}
      className={clsx(
        "rounded-2xl border px-4 py-3 text-sm",
        tone === "error" && "border-coral-500/35 bg-coral-500/10 text-coral-400",
        tone === "success" && "border-mint-500/35 bg-mint-500/10 text-mint-400",
        tone === "info" && "border-white/12 bg-white/5 text-slate-300",
      )}
    >
      {children}
    </div>
  );
}

export function Spinner() {
  return (
    <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/25 border-t-white" />
  );
}
