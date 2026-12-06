/* ─── Secret references and what looks like a credential ───
   A value in an environment's or a service's variables, or an alert address,
   can be kept in a secret and referred to as {{ secrets.NAME }}. The server
   reads the secret when the value is used; the reference is all that is
   stored and shown. This file is the part with no React in it: spotting a
   value that should be a secret, naming the secret, and rewriting the text. */

const REFERENCE = /\{\{\s*secrets\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}/;

export const secretReference = (name: string) => `{{ secrets.${name} }}`;

export const hasSecretReference = (value: string) => REFERENCE.test(value);

/** The secret a value refers to, when the whole value is one reference. */
export function referencedSecret(value: string): string | null {
  const match = value.trim().match(new RegExp(`^${REFERENCE.source}$`));
  return match ? match[1] : null;
}

/** Names that say the value is a credential: API_TOKEN, db_password, AWS_SECRET_ACCESS_KEY. */
const CREDENTIAL_NAME = /(TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|WEBHOOK|(^|_)(PWD|AUTH|KEY)($|_))/i;
/** A URL that carries its own password: postgres://user:pass@host/db. */
const URL_WITH_PASSWORD = /^[a-z][a-z0-9+.-]*:\/\/[^/\s:@]+:[^/\s@]+@/i;
/** A secret shorter than this could not be hidden in logs; the server refuses it. */
const MIN_SECRET_LENGTH = 4;

/** Whether a plain environment value should be offered a move to a secret. */
export function looksLikeCredential(name: string, value: string): boolean {
  if (value.length < MIN_SECRET_LENGTH || hasSecretReference(value)) return false;
  return CREDENTIAL_NAME.test(name) || URL_WITH_PASSWORD.test(value);
}

/** A webhook address is a credential whatever it is called: whoever has it can
 *  post. So is an Apprise URL (discord://, tgram://…), which carries its token. */
export function webhookIsCredential(value: string): boolean {
  const text = value.trim();
  return /^[a-z][a-z0-9+.-]*:\/\/\S+$/i.test(text) && !hasSecretReference(text);
}

const RESERVED = new Set([
  'PATH', 'PYTHONPATH', 'PYTHONHOME', 'PYTHONNOUSERSITE', 'PYTHONUNBUFFERED',
  'VIRTUAL_ENV', 'JUPYTER_PATH', 'COMSPEC', 'SYSTEMROOT',
]);

/** A name for a new secret, from what the value was called: upper-case,
 *  letters, digits and underscores, and not one that is already taken. */
export function secretNameFor(hint: string, taken: string[]): string {
  let base = hint.trim().toUpperCase().replace(/[^A-Z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'SECRET';
  if (/^[0-9]/.test(base)) base = `S_${base}`;
  if (base.startsWith('RUNRAIL_')) base = base.slice('RUNRAIL_'.length) || 'SECRET';
  if (RESERVED.has(base)) base = `${base}_SECRET`;
  base = base.slice(0, 120);
  const used = new Set(taken.map(name => name.toUpperCase()));
  if (!used.has(base)) return base;
  for (let n = 2; ; n += 1) if (!used.has(`${base}_${n}`)) return `${base}_${n}`;
}

/** How a form writes environment variables: KEY=value lines, or a JSON object. */
export type EnvFormat = 'lines' | 'json';

export interface EnvCandidate { key: string; value: string }

function entries(text: string, format: EnvFormat): [string, unknown][] {
  if (format === 'json') {
    try {
      const parsed: unknown = JSON.parse(text);
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? Object.entries(parsed) : [];
    } catch { return []; }
  }
  const out: [string, unknown][] = [];
  for (const raw of text.split('\n')) {
    const line = raw.trim();
    const at = line.indexOf('=');
    if (!line || line.startsWith('#') || at < 1) continue;
    out.push([line.slice(0, at).trim(), line.slice(at + 1)]);
  }
  return out;
}

/** The values in an environment-variables field that look like credentials.
 *  Nothing while the text does not parse: the form says that itself on save. */
export function envCandidates(text: string, format: EnvFormat): EnvCandidate[] {
  return entries(text, format)
    .filter((entry): entry is [string, string] => typeof entry[1] === 'string')
    .filter(([key, value]) => looksLikeCredential(key, value))
    .map(([key, value]) => ({ key, value }));
}

/** The field's text with one key's value replaced, everything else as typed. */
export function replaceEnvValue(text: string, format: EnvFormat, key: string, next: string): string {
  if (format === 'json') {
    const parsed = JSON.parse(text) as Record<string, unknown>;
    return JSON.stringify({ ...parsed, [key]: next }, null, 2);
  }
  return text.split('\n').map(raw => {
    const at = raw.indexOf('=');
    if (at < 1 || raw.trim().startsWith('#') || raw.slice(0, at).trim() !== key) return raw;
    return `${raw.slice(0, at)}=${next}`;
  }).join('\n');
}

/** What a task or service was started with: names only, never values. */
export interface Received { variables?: string[]; secrets?: string[] }

/** Null when nothing was recorded (a run from before this was kept) or nothing was given. */
export function receivedNames(received: Received | null | undefined): { variables: string[]; secrets: string[] } | null {
  if (!received) return null;
  const variables = received.variables ?? [];
  const secrets = received.secrets ?? [];
  return variables.length + secrets.length > 0 ? { variables, secrets } : null;
}
