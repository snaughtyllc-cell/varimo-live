"use client";
import { FormEvent, useEffect, useState } from "react";
import { KeyRound } from "lucide-react";

type State = { state: string; reason: string; days_left: number };

export default function ActivatePage() {
  const [status, setStatus] = useState<State | null>(null);
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function refresh() {
    try {
      setStatus(await fetch("/api/licence/this-mac").then((r) => r.json()));
    } catch {
      /* the launcher already gates the worst cases */
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy || !key.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/licence/this-mac", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key: key.trim() }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(body.detail || "Activation failed");
      setKey("");
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Activation failed");
    } finally {
      setBusy(false);
    }
  }

  const active = status?.state === "active" || status?.state === "offline";

  return (
    <main className="team-page">
      <div className="workspace-heading">
        <span className="workspace-heading__icon"><KeyRound size={19} /></span>
        <div>
          <p className="workspace-heading__eyebrow">This Mac</p>
          <h1>Activation</h1>
          <p className="workspace-heading__copy">
            A seat is one Mac. Paste your licence key to activate this one; reset the
            old machine from Team if you have moved.
          </p>
        </div>
      </div>

      {error && <div className="vf-alert" role="alert">{error}</div>}

      {active ? (
        <div className="vf-alert" role="status">
          This Mac is activated{status?.days_left ? ` · ${status.days_left} days offline left` : ""}.
        </div>
      ) : (
        <form onSubmit={submit} style={{ display: "flex", gap: 8, maxWidth: 520 }}>
          <input
            className="vf-input"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder="vrm_…"
            autoComplete="off"
            spellCheck={false}
          />
          <button className="vf-btn" type="submit" disabled={busy || !key.trim()}>
            {busy ? "Activating…" : "Activate"}
          </button>
        </form>
      )}

      {status && !active && status.reason && (
        <p style={{ color: "var(--color-muted)", fontSize: 12.5, marginTop: 10 }}>
          {status.reason}
        </p>
      )}
    </main>
  );
}
