import { useState, type FormEvent } from "react";
import { confirmSignUp, friendlyAuthError, resendCode, signIn, signUp, AuthError } from "../lib/auth";

type Mode = "signIn" | "signUp" | "confirm";

export default function AuthScreen({ onSignedIn }: { onSignedIn: (email: string) => void }) {
  const [mode, setMode] = useState<Mode>("signIn");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      if (mode === "signUp") {
        await signUp(email, password);
        setMode("confirm");
        setNote(`We sent a 6-digit code to ${email}.`);
      } else if (mode === "confirm") {
        await confirmSignUp(email, code);
        await signIn(email, password);
        onSignedIn(email);
      } else {
        await signIn(email, password);
        onSignedIn(email);
      }
    } catch (err) {
      if (err instanceof AuthError && err.code === "UserNotConfirmedException") setMode("confirm");
      setError(friendlyAuthError(err));
    } finally {
      setBusy(false);
    }
  }

  async function resend() {
    setError(null);
    try {
      await resendCode(email);
      setNote(`New code sent to ${email}.`);
    } catch (err) {
      setError(friendlyAuthError(err));
    }
  }

  const titles: Record<Mode, string> = {
    signIn: "Sign in",
    signUp: "Create your account",
    confirm: "Check your email",
  };

  return (
    <main className="auth">
      <section className="auth-intro">
        <h1>Snap the receipt. Skip the typing.</h1>
        <p>
          ReceiptFlow reads the store, date and total from a photo of any receipt and keeps a running tally of where
          your money goes each month.
        </p>
      </section>

      <form className="slip auth-slip" onSubmit={submit} noValidate>
        <h2>{titles[mode]}</h2>

        {mode !== "confirm" && (
          <>
            <label>
              Email
              <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
            </label>
            <label>
              Password
              <input
                type="password"
                autoComplete={mode === "signUp" ? "new-password" : "current-password"}
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              {mode === "signUp" && <small className="muted">At least 8 characters, with a lowercase letter and a number.</small>}
            </label>
          </>
        )}

        {mode === "confirm" && (
          <label>
            Verification code
            <input inputMode="numeric" autoComplete="one-time-code" required value={code} onChange={(e) => setCode(e.target.value.trim())} />
          </label>
        )}

        {note && <p className="note" role="status">{note}</p>}
        {error && <p className="error" role="alert">{error}</p>}

        <button className="primary" disabled={busy}>
          {busy ? "One moment…" : mode === "signUp" ? "Create account" : mode === "confirm" ? "Confirm and sign in" : "Sign in"}
        </button>

        <div className="auth-switch">
          {mode === "signIn" && (
            <button type="button" className="link-button" onClick={() => { setMode("signUp"); setError(null); }}>
              New here? Create an account
            </button>
          )}
          {mode === "signUp" && (
            <button type="button" className="link-button" onClick={() => { setMode("signIn"); setError(null); }}>
              Already have an account? Sign in
            </button>
          )}
          {mode === "confirm" && (
            <button type="button" className="link-button" onClick={resend}>Send a new code</button>
          )}
        </div>
      </form>
    </main>
  );
}
