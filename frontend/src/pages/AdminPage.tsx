/** Admin console shell: login, then quizzes + sessions (docs/10 §2). */

import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import type { AdminCapabilities, QuizAdmin, SessionAdmin } from "@/entities/admin/types";
import { GenerateQuiz } from "@/features/admin/GenerateQuiz";
import { QuizManager } from "@/features/admin/QuizManager";
import { SessionManager } from "@/features/admin/SessionManager";
import { adminApi, clearAdminToken, loadAdminToken } from "@/shared/api/adminClient";
import { ApiError } from "@/shared/api/client";
import { Banner, Button, Card, Spinner, TextInput } from "@/shared/ui/primitives";

export function AdminPage() {
  const [capabilities, setCapabilities] = useState<AdminCapabilities | null>(null);
  const [authed, setAuthed] = useState(() => Boolean(loadAdminToken()));

  useEffect(() => {
    adminApi.capabilities().then(setCapabilities).catch(() => setCapabilities(null));
  }, []);

  if (!capabilities) {
    return (
      <main className="grid min-h-dvh place-items-center">
        <Spinner />
      </main>
    );
  }

  if (!capabilities.admin_enabled) {
    return (
      <main className="mx-auto flex min-h-dvh max-w-lg flex-col justify-center px-5">
        <Card>
          <h1 className="font-display text-2xl font-bold text-white">Admin is disabled</h1>
          <p className="mt-2 text-slate-400">
            This deployment has no <span className="font-mono">ADMIN_PASSWORD</span> set, so the
            admin API is switched off. That is the default — an admin surface with a known
            password would be worse than none.
          </p>
        </Card>
      </main>
    );
  }

  if (!authed) return <LoginScreen onSuccess={() => setAuthed(true)} />;

  return (
    <Dashboard
      capabilities={capabilities}
      onLogout={() => {
        clearAdminToken();
        setAuthed(false);
      }}
    />
  );
}

function LoginScreen({ onSuccess }: { onSuccess: () => void }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await adminApi.login(password);
      onSuccess();
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center px-5">
      <div className="mb-6 text-center">
        <div className="mb-2 text-4xl">🔐</div>
        <h1 className="font-display text-2xl font-bold text-white">Admin</h1>
        <p className="mt-1 text-sm text-slate-500">QuizRush console</p>
      </div>
      <Card>
        <form onSubmit={submit} className="space-y-4">
          <div>
            <label htmlFor="pw" className="mb-1.5 block text-sm text-slate-300">
              Password
            </label>
            <TextInput
              id="pw"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoFocus
              required
            />
          </div>
          {error && <Banner tone="error">{error}</Banner>}
          <Button type="submit" className="w-full" disabled={busy || !password}>
            {busy && <Spinner />}
            Sign in
          </Button>
        </form>
      </Card>
    </main>
  );
}

function Dashboard({
  capabilities,
  onLogout,
}: {
  capabilities: AdminCapabilities;
  onLogout: () => void;
}) {
  const navigate = useNavigate();
  const [quizzes, setQuizzes] = useState<QuizAdmin[]>([]);
  const [sessions, setSessions] = useState<SessionAdmin[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [launched, setLaunched] = useState<{ code: string; token: string } | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [q, s] = await Promise.all([adminApi.listQuizzes(), adminApi.listSessions()]);
      setQuizzes(q);
      setSessions(s);
      setError(null);
    } catch (err) {
      const apiError = err as ApiError;
      if (apiError.status === 401) {
        onLogout();
        return;
      }
      setError(apiError.message);
    } finally {
      setLoading(false);
    }
  }, [onLogout]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function launch(quizId: string) {
    try {
      const created = await adminApi.createSession(quizId);
      setLaunched({ code: created.session.join_code, token: created.host_token });
      await refresh();
    } catch (err) {
      setError((err as ApiError).message);
    }
  }

  return (
    <main className="mx-auto min-h-dvh max-w-6xl px-4 py-6 sm:px-6">
      <header className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-2xl font-bold text-white">Admin console</h1>
          <p className="text-sm text-slate-500">
            Manage quizzes, run sessions, add test players
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="ghost" onClick={() => navigate("/")}>
            Player view
          </Button>
          <Button variant="ghost" onClick={onLogout}>
            Sign out
          </Button>
        </div>
      </header>

      {error && (
        <div className="mb-4">
          <Banner tone="error">{error}</Banner>
        </div>
      )}

      {launched && (
        <div className="mb-4">
          <Card className="p-5">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <p className="text-sm text-slate-400">Session created — share this code</p>
                <p className="font-display text-4xl font-bold tracking-[0.2em] text-white">
                  {launched.code}
                </p>
              </div>
              <div className="flex gap-2">
                <Button onClick={() => navigate(`/host/${launched.code}`)}>
                  Open host view
                </Button>
                <Button variant="ghost" onClick={() => setLaunched(null)}>
                  Dismiss
                </Button>
              </div>
            </div>
            {/* Shown once, because only its hash is stored (docs/03 §2.3). An admin does not
                need it — they can drive any session from here — so it is offered for a
                non-admin host rather than presented as something to keep. */}
            <details className="mt-3">
              <summary className="cursor-pointer text-xs text-slate-500">
                Host token (for a non-admin host — shown once)
              </summary>
              <code className="mt-2 block break-all rounded-xl bg-ink-950/60 p-2 text-xs text-slate-400">
                {launched.token}
              </code>
            </details>
          </Card>
        </div>
      )}

      <div className="grid gap-5 lg:grid-cols-2">
        <div className="space-y-5">
          <SessionManager
            sessions={sessions}
            loading={loading}
            maxBots={capabilities.simulation_max_bots}
            onChanged={refresh}
          />
          <QuizManager
            quizzes={quizzes}
            loading={loading}
            onChanged={refresh}
            onLaunch={launch}
          />
        </div>
        <div>
          <GenerateQuiz
            enabled={capabilities.generation_enabled}
            model={capabilities.model}
            onGenerated={refresh}
          />
        </div>
      </div>
    </main>
  );
}
