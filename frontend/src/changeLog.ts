/* ─── The change log: the parts with no React in them ──────────────────── */

export interface Change {
  id: number;
  at: string;
  /** The owner, a token's name, or the OS account for the runrail command. */
  who: string;
  token_id: number | null;
  source: 'api' | 'cli';
  action: string;
  kind: string;
  thing_id: number | null;
  name: string | null;
  workflow_id: number | null;
  /** Only the fields that changed. Hidden values arrive already hidden. */
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
}

export interface ChangePage {
  entries: Change[];
  /** What to ask for as `before` to get the next page; null on the last. */
  next_before: number | null;
  kinds?: string[];
  people?: string[];
}

export interface ChangeFilters {
  kind: string;
  who: string;
  name: string;
  /** Days as a date input gives them, YYYY-MM-DD, in the viewer's time. */
  from: string;
  to: string;
}

export const NO_FILTERS: ChangeFilters = { kind: '', who: '', name: '', from: '', to: '' };

export const filtering = (filters: ChangeFilters): boolean =>
  Object.values(filters).some(value => value.trim() !== '');

const KIND_LABELS: Record<string, string> = {
  access: 'Sign-in', configuration: 'Files and backups', database: 'Database', run: 'Approvals',
  settings: 'Settings', system: 'Pause and resume', token: 'Tokens',
};

/** A kind as the filter lists it: "Workflows", "Tokens". */
export function kindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? `${kind.charAt(0).toUpperCase()}${kind.slice(1)}s`;
}

const localMidnight = (day: string, addDays = 0): string | null => {
  const [year, month, date] = day.split('-').map(Number);
  if (!year || !month || !date) return null;
  return new Date(year, month - 1, date + addDays).toISOString();
};

/** The request for one page. `to` is inclusive: the whole of that day. */
export function changeLogPath(filters: ChangeFilters, before?: number | null, limit = 25): string {
  const query = new URLSearchParams({ limit: String(limit) });
  if (filters.kind) query.set('kind', filters.kind);
  if (filters.who) query.set('who', filters.who);
  if (filters.name.trim()) query.set('name', filters.name.trim());
  const since = filters.from && localMidnight(filters.from);
  const until = filters.to && localMidnight(filters.to, 1);
  if (since) query.set('since', since);
  if (until) query.set('until', until);
  if (before != null) query.set('before', String(before));
  return `/change-log?${query}`;
}

/** What someone did, to follow their name: "updated workflow nightly". */
export function changeSentence(entry: Pick<Change, 'action' | 'kind' | 'name' | 'after'>): string {
  const name = entry.name ?? '';
  const thing = `${entry.kind} ${name}`.trim();
  switch (entry.action) {
    case 'token made': return `made the token ${name}`;
    case 'token revoked': return `revoked the token ${name}`;
    case 'sign-in failed': {
      const address = entry.after?.address;
      const from = typeof address === 'string' ? ` from ${address}` : '';
      const attempts = entry.after?.attempts;
      return typeof attempts === 'number'
        ? `tried ${attempts} wrong tokens${from}; more wrong ones from there wait a few minutes`
        : `tried to sign in${from} with a token that is not valid`;
    }
    case 'sign-in link reset': return 'made a new sign-in link';
    case 'file applied': return `applied ${name || 'a file'}`;
    case 'backup restored':
      return entry.kind === 'database' ? `restored the database from ${name || 'a backup'}`
        : 'restored the configuration from a backup';
    case 'imported': return `imported ${name || 'a data folder'}`;
    case 'approved': case 'rejected': return `${entry.action} ${name}`;
    case 'snooze ended': return `ended the snooze on ${thing}`;
  }
  if (entry.kind === 'settings') return `${entry.action} the settings`;
  if (entry.kind === 'system') return `${entry.action} RunRail`;
  return `${entry.action} ${thing}`;
}

/** Who to name. A failed sign-in has nobody. */
export const changeWho = (entry: Pick<Change, 'who' | 'action'>): string =>
  entry.action === 'sign-in failed' ? 'Someone' : entry.who;

const FIELD_LABELS: Record<string, string> = {
  after: 'Runs after', approval_prompt: 'Approval prompt', auto_pause_failures: 'Pause after failures',
  available_to: 'Available to', clean_task_env: 'Clean task environment', task_env_pass_through: 'Pass through',
  backup_made: 'Backup made', base_executable: 'Base Python', change_log_days: 'Keep the change log for',
  code_tracking: 'Code tracking', conda_env: 'Conda environment', cwd: 'Working folder',
  default_environment: 'Default environment', depends_on: 'Depends on', enabled: 'Enabled',
  env_type: 'Type', env_vars: 'Environment variables', expires_at: 'Expires',
  lock_mode: 'Lock mode', lock_resource: 'Resource lock', max_concurrent_runs: 'Max active runs',
  missed_run_grace_minutes: 'Missed-run grace (minutes)', notify_events: 'Events to send',
  notify_webhook_url: 'Webhook', pause_runs: 'Pauses runs', quiet_hours: 'Quiet hours',
  requires_approval: 'Needs approval', restart_policy: 'Restart', retention_days: 'Keep runs for',
  retry_delay_seconds: 'Retry delay (seconds)', root_path: 'Folder', run_parameters: 'Run form',
  runrail_version: 'RunRail version', schedule_cron: 'Schedule', schedule_timezone: 'Time zone',
  sla_minutes: 'Deadline (minutes)', start_mode: 'Starts', stop_timeout_seconds: 'Stop timeout (seconds)',
  task_parallelism: 'Tasks per run', task_type: 'Type', timeout_seconds: 'Timeout (seconds)',
  timezone: 'Time zone', windows: 'Windows', worker_concurrency: 'Concurrent runs',
};

export function fieldLabel(key: string): string {
  const known = FIELD_LABELS[key];
  if (known) return known;
  const words = key.replace(/_/g, ' ');
  return `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

/** A stored value as text, or null for "nothing there". */
export function valueText(value: unknown): string | null {
  if (value == null || value === '') return null;
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'string') return value;
  if (typeof value === 'number') return String(value);
  if (Array.isArray(value)) {
    if (value.length === 0) return null;
    return value.every(item => typeof item === 'string' || typeof item === 'number')
      ? value.join(', ') : JSON.stringify(value);
  }
  const pairs = Object.entries(value as Record<string, unknown>);
  if (pairs.length === 0) return null;
  return pairs.every(([, item]) => item == null || ['string', 'number', 'boolean'].includes(typeof item))
    ? pairs.map(([name, item]) => `${name}=${item ?? ''}`).join('\n') : JSON.stringify(value);
}

export interface ChangeRow { key: string; label: string; before: string | null; after: string | null }

/** One row per field in the entry, in the order the server kept them. */
export function changeRows(entry: Pick<Change, 'before' | 'after'>): ChangeRow[] {
  const keys = [...new Set([...Object.keys(entry.after ?? {}), ...Object.keys(entry.before ?? {})])];
  return keys.map(key => ({
    key, label: fieldLabel(key),
    before: valueText(entry.before?.[key]), after: valueText(entry.after?.[key]),
  })).filter(row => row.before != null || row.after != null);
}

/** Whether the detail has two sides to show, or just one list of values. */
export const hasBothSides = (entry: Pick<Change, 'before' | 'after'>): boolean =>
  entry.before != null && entry.after != null;

/** The change-log keep time as the Settings choice shows it. */
export const CHANGE_LOG_PRESETS: { days: number; label: string }[] = [
  { days: 90, label: '90 days' }, { days: 365, label: '1 year' }, { days: 1095, label: '3 years' },
];
