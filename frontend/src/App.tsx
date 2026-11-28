import { useEffect, useState } from "react";
import { loadConfig } from "./lib/config";
import { currentEmail, signOut } from "./lib/auth";
import { useRoute, go } from "./lib/router";
import AuthScreen from "./components/AuthScreen";
import Dashboard from "./components/Dashboard";
import ReceiptView from "./components/ReceiptView";

export default function App() {
  const [ready, setReady] = useState(false);
  const [configError, setConfigError] = useState<string | null>(null);
  const [email, setEmail] = useState<string | null>(null);
  const route = useRoute();

  useEffect(() => {
    loadConfig()
      .then(() => {
        setEmail(currentEmail());
        setReady(true);
      })
      .catch((e: Error) => setConfigError(e.message));
  }, []);

  const handleSignedOut = () => {
    signOut();
    setEmail(null);
    go("/");
  };

  if (configError) return <main className="center-screen"><p className="error">{configError}</p></main>;
  if (!ready) return null;
  if (!email) return <AuthScreen onSignedIn={(e) => setEmail(e)} />;

  return (
    <div className="shell">
      <header className="topbar">
        <a href="#/" className="brand" aria-label="ReceiptFlow home">
          <svg viewBox="0 0 32 32" width="26" height="26" aria-hidden="true">
            <path d="M7 3h18v24l-3-2-3 2-3-2-3 2-3-2-3 2z" fill="var(--stamp)" />
            <path d="M11 10h10M11 14h10M11 18h6" stroke="#fff" strokeWidth="2" />
          </svg>
          ReceiptFlow
        </a>
        <div className="account">
          <span className="muted account-email">{email}</span>
          <button className="link-button" onClick={handleSignedOut}>Sign out</button>
        </div>
      </header>
      <main className="page">
        {route.name === "receipt" ? (
          <ReceiptView id={route.id} onSignedOut={handleSignedOut} />
        ) : (
          <Dashboard onSignedOut={handleSignedOut} />
        )}
      </main>
    </div>
  );
}
