import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { KeyRound } from 'lucide-react';
import { ApiError, SIGNED_OUT, api, post } from './api';
import { tokenFromHash, type AuthStatus } from './access';
import { AuthProvider } from './auth';
import { Button } from './components/ui';
import { RunRailMark } from './components/Brand';
import { rrws } from './ws';

/* ─── Sign-in ──────────────────────────────────────────────
   Nothing of the app mounts until the server says this browser is signed in:
   the pages would only fill with errors, and the live connection would be
   refused. A sign-in link (/sign-in#token=…) is used here and the token taken
   out of the address bar before anything else, so it does not stay in the
   history, a screenshot or a copied URL. */

type Outcome = { status: AuthStatus | null; error: string | null };

const reasonOf = (error: unknown) =>
  error instanceof ApiError ? error.message : 'Could not reach RunRail. Is it still running?';

async function arrive(): Promise<Outcome> {
  let error: string | null = null;
  if (location.pathname === '/sign-in') {
    const token = tokenFromHash(location.hash);
    history.replaceState(null, '', '/');
    if (token) {
      try { return { status: await post<AuthStatus>('/auth/sign-in', { token }), error: null }; }
      catch (caught) { error = reasonOf(caught); }
    }
  }
  try { return { status: await api<AuthStatus>('/auth/status'), error }; }
  catch (caught) { return { status: null, error: error ?? reasonOf(caught) }; }
}

/* Once per page load, whatever React does with effects in development. */
let arrival: Promise<Outcome> | null = null;

export function SignInGate({ children }: { children: ReactNode }) {
  const [signedIn, setSignedIn] = useState<boolean | null>(null);
  const [status, setStatus] = useState<AuthStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    arrival ??= arrive();
    void arrival.then(({ status, error: problem }) => {
      if (!current) return;
      setStatus(status);
      setSignedIn(status ? status.signed_in || !status.sign_in_required : false);
      setError(problem);
    });
    const signedOut = () => { setSignedIn(false); setError('You were signed out. Sign in again to carry on.'); };
    window.addEventListener(SIGNED_OUT, signedOut);
    return () => { current = false; window.removeEventListener(SIGNED_OUT, signedOut); };
  }, []);

  // The live connection follows sign-in: open while signed in, closed otherwise.
  useEffect(() => {
    if (!signedIn) return;
    rrws.start();
    return () => rrws.stop();
  }, [signedIn]);

  if (signedIn === null) return <div className="signin" aria-busy="true" />;
  if (signedIn && status) return <AuthProvider status={status}>{children}</AuthProvider>;
  return <SignInPage error={error} onSignedIn={next => { setError(null); setStatus(next); setSignedIn(true); }} />;
}

function SignInPage({ error, onSignedIn }: { error: string | null; onSignedIn: (status: AuthStatus) => void }) {
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(error);
  useEffect(() => setProblem(error), [error]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const value = token.trim();
    if (!value || busy) return;
    setBusy(true); setProblem(null);
    try {
      // A whole sign-in link pasted here works as well as the token alone.
      const pasted = value.includes('#') ? tokenFromHash(value.slice(value.indexOf('#'))) : null;
      const next = await post<AuthStatus>('/auth/sign-in', { token: pasted ?? value });
      setToken('');
      onSignedIn(next);
    } catch (caught) { setProblem(reasonOf(caught)); }
    finally { setBusy(false); }
  };

  return (
    <main className="signin">
      <form className="signin-card" onSubmit={submit} aria-labelledby="signin-title">
        <div className="signin-brand"><RunRailMark size={26} title="" /><b>RunRail</b></div>
        <h1 id="signin-title">Sign in</h1>
        <p className="signin-lead">
          Open the sign-in link RunRail showed when it started, or paste the link or a token here.
        </p>
        <label className="field" htmlFor="signin-token"><span>Token</span>
          <input id="signin-token" type="password" value={token} autoFocus autoComplete="off" spellCheck={false}
                 placeholder="rr_…" onChange={e => setToken(e.target.value)} />
        </label>
        {problem && <p className="settings-error" role="alert">{problem}</p>}
        <Button type="submit" disabled={busy || token.trim() === ''}><KeyRound size={14} /> {busy ? 'Signing in…' : 'Sign in'}</Button>
        <p className="signin-hint">
          No link to hand? On the machine RunRail runs on, <code>runrail token</code> prints it again.
        </p>
      </form>
    </main>
  );
}
