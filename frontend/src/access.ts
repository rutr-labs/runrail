/* ─── Sign-in and tokens: the parts with no React in them ──────────────── */

export type Scope = 'read' | 'run' | 'full';

export interface AuthStatus {
  sign_in_required: boolean;
  signed_in: boolean;
  name: string | null;
  scope: Scope | null;
  /** Reachable from other machines. */
  on_network: boolean;
  https: boolean;
}

export interface AccessToken {
  id: number;
  name: string;
  scope: Scope;
  /** The token's last four characters. */
  hint: string;
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
  expired: boolean;
}

export interface TokensResponse {
  tokens: AccessToken[];
  scopes: Scope[];
  from_environment: boolean;
}

export interface NewToken extends AccessToken { token: string }

export const SCOPES: { scope: Scope; label: string; does: string }[] = [
  { scope: 'read', label: 'Read', does: 'See workflows, runs and logs. Changes nothing.' },
  { scope: 'run', label: 'Run', does: 'Read, plus start, retry, cancel, approve, pause and restart.' },
  { scope: 'full', label: 'Full', does: 'Everything, including editing workflows, secrets and settings.' },
];

export const scopeLabel = (scope: Scope | null): string =>
  SCOPES.find(s => s.scope === scope)?.label.toLowerCase() ?? 'no';

export const EXPIRY_CHOICES: { label: string; days: number | null }[] = [
  { label: '30 days', days: 30 },
  { label: '90 days', days: 90 },
  { label: '1 year', days: 365 },
  { label: 'Does not expire', days: null },
];

/** The token in a sign-in link's fragment (`#token=…`), or null. */
export function tokenFromHash(hash: string): string | null {
  const value = new URLSearchParams(hash.replace(/^#/, '')).get('token')?.trim();
  return value || null;
}

export function tokenNameProblem(name: string, taken: string[]): string | null {
  const clean = name.trim().replace(/\s+/g, ' ');
  if (!clean) return null;
  if (clean.length > 64) return 'A name is at most 64 characters';
  if (clean.toLowerCase() === 'owner') return '"Owner" is your own sign-in; pick another name';
  if (taken.some(t => t.toLowerCase() === clean.toLowerCase())) return `There is already a token named "${clean}"`;
  return null;
}

const DAY_MS = 86_400_000;

/** "expires in 12 days", "expires today", "expired", "does not expire". */
export function expiryLine(token: Pick<AccessToken, 'expires_at' | 'expired'>, now: number): string {
  if (!token.expires_at) return 'does not expire';
  const left = new Date(token.expires_at).getTime() - now;
  if (token.expired || left <= 0) return 'expired';
  const days = Math.floor(left / DAY_MS);
  if (days === 0) return 'expires today';
  return `expires in ${days} ${days === 1 ? 'day' : 'days'}`;
}

/** What to say when RunRail can be reached in a way that exposes tokens. */
export function exposureNotice(status: Pick<AuthStatus, 'sign_in_required' | 'on_network' | 'https'>): string | null {
  if (!status.sign_in_required) {
    return 'Sign-in is turned off (RUNRAIL_SIGN_IN=false), so anything on this machine can use RunRail.';
  }
  if (status.on_network && !status.https) {
    return 'RunRail can be reached from other machines over plain HTTP, where a token can be read on the way. '
      + 'Start it with --ssl-certfile and --ssl-keyfile, or put an HTTPS proxy in front and set RUNRAIL_PUBLIC_URL.';
  }
  return null;
}
