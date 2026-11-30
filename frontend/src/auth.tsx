import { createContext, useCallback, useContext, type ReactNode } from 'react';
import type { AuthStatus, Scope } from './access';

/* ─── What this browser may do ─────────────────────────────
   The server decides; this only keeps the interface honest about it. A
   button that would be refused is not drawn, so a read-only screen shows
   what there is to see and nothing that only ends in "you can't do that". */

const ORDER: Scope[] = ['read', 'run', 'full'];

/** Whether a principal with `have` may do what needs `needed`. */
export function allows(have: Scope | null | undefined, needed: Scope): boolean {
  return have != null && ORDER.indexOf(have) >= ORDER.indexOf(needed);
}

const AuthContext = createContext<AuthStatus | null>(null);

export function AuthProvider({ status, children }: { status: AuthStatus; children: ReactNode }) {
  return <AuthContext.Provider value={status}>{children}</AuthContext.Provider>;
}

export const useAuth = (): AuthStatus | null => useContext(AuthContext);

/** `can('run')`, `can('full')`. Outside a provider (a component test) it
 *  answers yes, as the app did before sign-in existed. */
export function useCan(): (needed: Scope) => boolean {
  const status = useContext(AuthContext);
  return useCallback((needed: Scope) => status === null || allows(status.scope, needed), [status]);
}

/** Children only for those who may; `otherwise` (nothing by default) for the rest. */
export function Can({ scope, children, otherwise = null }: { scope: Scope; children: ReactNode; otherwise?: ReactNode }) {
  return <>{useCan()(scope) ? children : otherwise}</>;
}
