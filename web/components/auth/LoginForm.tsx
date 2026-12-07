"use client";
import { FormEvent, useEffect, useState, type CSSProperties } from "react";
import Link from "next/link";
import { getBillingCheckoutSession, getLicenceReceipt, passwordLogin } from "@/lib/api";
import type { LicenceReceipt } from "@/lib/types";

const fieldStyle: CSSProperties = {
  width: "100%",
  boxSizing: "border-box",
  background: "#f3f8f9",
  border: "1px solid #c9dde0",
  borderRadius: 10,
  padding: "11px 12px",
  fontSize: 14,
  color: "var(--color-text)",
  outline: "none",
};

export function LoginForm({
  oauthError,
  paid = false,
  emailPrefill = "",
  sessionId = "",
}: {
  oauthError?: string | null;
  paid?: boolean;
  emailPrefill?: string;
  sessionId?: string;
}) {
  const [email, setEmail] = useState(emailPrefill);
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [licence, setLicence] = useState<LicenceReceipt | null>(null);
  const [copied, setCopied] = useState(false);
  const [receiptWaited, setReceiptWaited] = useState(false);
  const afterPay = paid || Boolean(sessionId);

  useEffect(() => {
    if (!sessionId) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    if (!emailPrefill) {
      getBillingCheckoutSession(sessionId)
        .then((session) => {
          if (cancelled || !session.email) return;
          setEmail(session.email);
        })
        .catch(() => {});
    }
    // The webhook can land after the redirect; give it a few tries before
    // telling the buyer to wait rather than showing an error.
    let tries = 0;
    const poll = () => {
      getLicenceReceipt(sessionId)
        .then((row) => {
          if (cancelled) return;
          setLicence(row);
        })
        .catch(() => {
          if (cancelled) return;
          if (++tries >= 8) setReceiptWaited(true);
          else timer = setTimeout(poll, 2000);
        });
    };
    poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [sessionId, emailPrefill]);

  async function copyKey() {
    if (!licence) return;
    try {
      await navigator.clipboard.writeText(licence.key);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  const oauthMessage =
    oauthError === "not_invited"
      ? afterPay
        ? "Payment is still landing. Wait a few seconds and sign in with the email you paid with."
        : "This email isn't on the platform yet. Subscribe on the pricing page, or ask the operator to add you."
      : oauthError === "oauth"
        ? "Sign-in didn't complete. Use email + password."
        : null;
  const message = error || oauthMessage;

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await passwordLogin(email, password, sessionId || undefined);
      window.location.assign("/studio");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed");
      setBusy(false);
    }
  }

  return (
    <>
      <p style={{ fontSize: 13, color: "var(--color-muted)", lineHeight: 1.5, margin: "0 0 22px" }}>
        {afterPay
          ? "Payment received. Use the email from Stripe checkout and choose a password. That signs you into Agency Studio."
          : "Use the email from checkout or an invite. First password sign-in sets that password."}{" "}
        {!afterPay && (
          <Link href="/pricing" style={{ color: "var(--color-text)", fontWeight: 600 }}>
            View pricing
          </Link>
        )}
      </p>
      {licence && (
        <div
          style={{
            fontSize: 13,
            background: "#f0f7f4",
            border: "1px solid #c3ddd2",
            borderRadius: 10,
            padding: "12px 14px",
            marginBottom: 16,
            lineHeight: 1.5,
          }}
        >
          <strong style={{ display: "block", marginBottom: 4 }}>Your licence key</strong>
          <code style={{ fontSize: 12, wordBreak: "break-all" }}>{licence.key}</code>
          <div style={{ display: "flex", gap: 10, marginTop: 8, alignItems: "center" }}>
            <button
              type="button"
              onClick={copyKey}
              style={{ background: "#172124", color: "#fff", border: "none", borderRadius: 8, padding: "6px 10px", fontSize: 12, fontWeight: 700, cursor: "pointer" }}
            >
              {copied ? "Copied" : "Copy key"}
            </button>
            <span style={{ color: "var(--color-muted)", fontSize: 12 }}>
              Paste it into the app under Activation. {licence.max_seats === 1 ? "One Mac." : `Up to ${licence.max_seats} Macs.`}
            </span>
          </div>
        </div>
      )}
      {!licence && receiptWaited && (
        <p style={{ fontSize: 12, color: "var(--color-muted)", margin: "0 0 16px" }}>
          Your key is still being issued. Finish signing in, then reload this page to see it.
        </p>
      )}
      {message && (
        <div
          role="alert"
          style={{
            fontSize: 13,
            color: "#8e6119",
            background: "#fff8eb",
            border: "1px solid #efdfbd",
            borderRadius: 10,
            padding: "10px 12px",
            marginBottom: 16,
            lineHeight: 1.45,
          }}
        >
          {message}
        </div>
      )}
      <form onSubmit={onSubmit} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <label style={{ fontSize: 12, fontWeight: 600, color: "var(--color-muted)" }}>
          Email
          <input
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            aria-label="Email"
            style={{ ...fieldStyle, marginTop: 6 }}
          />
        </label>
        <label style={{ fontSize: 12, fontWeight: 600, color: "var(--color-muted)" }}>
          {afterPay ? "Create a password" : "Password"}
          <input
            type="password"
            autoComplete={afterPay ? "new-password" : "current-password"}
            required
            minLength={8}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            aria-label={afterPay ? "Create a password" : "Password"}
            style={{ ...fieldStyle, marginTop: 6 }}
          />
        </label>
        <button
          type="submit"
          disabled={busy}
          style={{
            marginTop: 6,
            fontSize: 14,
            fontWeight: 700,
            color: "#fff",
            background: "#172124",
            border: "none",
            padding: "12px 16px",
            borderRadius: 10,
            cursor: busy ? "wait" : "pointer",
          }}
        >
          {busy ? (afterPay ? "Opening Studio…" : "Signing in…") : afterPay ? "Set password and enter" : "Sign in"}
        </button>
      </form>
    </>
  );
}
