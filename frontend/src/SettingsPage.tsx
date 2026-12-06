import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent, type DragEvent, type ReactNode } from 'react';
import {
  Archive, Bell, BellOff, CalendarClock, Check, Copy, Cpu, Database, Download, ExternalLink, Eye,
  EyeOff, FileArchive, FileCode2, HardDrive, History, KeyRound, Lock, Minus, Moon, PackageOpen, Pause, Pencil, Play, Plus,
  LogOut, RefreshCw, Server, ShieldCheck, Sun, Trash2, Upload,
} from 'lucide-react';
import clsx from 'clsx';
import { ApiError, api, errorMessage, post, put } from './api';
import {
  EXPIRY_CHOICES, SCOPES, expiryLine, exposureNotice, scopeLabel, tokenNameProblem,
  type AccessToken, type NewToken, type Scope, type TokensResponse,
} from './access';
import { useAuth, useCan } from './auth';
import {
  CHANGE_LOG_PRESETS, NO_FILTERS, changeLogPath, filtering, kindLabel, type ChangeFilters,
} from './changeLog';
import { ChangeList, useChangePages } from './components/ChangeHistory';
import { useNow, useVisibleInterval } from './hooks';
import { useLive, useLiveEvents } from './live';
import { formatDate, timeAgo, viewerZone } from './format';
import { Button } from './components/ui';
import { useToast } from './components/toast';
import { WebhookInput } from './components/SecretOffer';
import {
  CODE_TRACKING_OPTIONS, MASK, RETENTION_PRESETS, basename, cleanupLine, eventLabel, keyLine,
  lastCleanupLine, formatCountdown, formatSize, formatUptime, groupEvents, lockedNote, overrideLine, parseServices,
  parseCount, parseDays, pausedBanner, provenance, quietSpans, restoreSummaryLine,
  retentionSentence, sameValue, secretValueProblem, settledSentence, storageSegments,
  systemHeadline, variableNameProblem, type CodeTracking, type VariableRow, type VariablesResponse,
  EVERYTHING, NOWHERE, PLACE_KINDS, availableLine, parseNames, receivedLine, referredLine,
  PLACE_FILTER_FROM, chosenPlaces, filterPlaces, placeCount,
  type AvailableTo, type Place, type PlaceKind, type Places,
  type BackupPreview, type CleanupState, type LastCleanup, type NotifyTestResult, type QuietHours,
  type RestorePoint, type RestoreSummary, type RetentionPreview, type Setting, type SettingKey,
  type SettingValues, type SettingsResponse, type SystemStatus,
} from './settingsModel';

/* ─── Settings ─────────────────────────────────────────────
   The operator's panel. A hero says what state the whole system is in and
   holds the one switch that pauses everything new; tiles show the worker,
   services, the next scheduled run, the database and what the home folder
   holds; then the settings that apply without a restart, backups, and the
   theme. Every setting the environment pins is shown locked and names the
   variable; every save is per group and all-or-nothing, with the server's
   reason shown next to the group it refused. Long paths are never printed:
   a chip shows the last segment and copies the whole. */

const STATUS_POLL_MS = 10_000;
const MEASURING_POLL_MS = 3_000;
const PREVIEW_DEBOUNCE_MS = 400;
const GITHUB = 'https://github.com/rutr-labs/runrail';

type SettingsMap = Map<string, Setting>;

/** The typed value of one setting; the server's shape is pinned by key. */
function valueOf<K extends SettingKey>(settings: SettingsMap, key: K): SettingValues[K] | undefined {
  return settings.get(key)?.value as SettingValues[K] | undefined;
}

/** A zip posted as the request body, the way /system/restore wants it. */
async function uploadZip<T>(path: string, file: File): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: file,
  });
  if (!response.ok) throw new ApiError(errorMessage(await response.text(), response.status), response.status);
  return response.json();
}

const reasonOf = (error: unknown, fallback: string) => error instanceof Error ? error.message : fallback;

/* ─── Page ─────────────────────────────────────────────────── */

export function SettingsPage() {
  const { toast } = useToast();
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [settings, setSettings] = useState<SettingsMap | null>(null);
  const [eventKinds, setEventKinds] = useState<string[]>([]);
  const now = useNow(true, 30_000);
  const can = useCan();
  const full = can('full');

  const loadStatus = useCallback((refresh = false) => {
    void api<SystemStatus>(`/system/status${refresh ? '?refresh=1' : ''}`)
      .then(next => { setStatus(next); setStatusError(null); })
      .catch(error => setStatusError(reasonOf(error, 'Could not reach the server')));
  }, []);
  const applySettings = useCallback((response: SettingsResponse) => {
    setSettings(new Map(response.settings.map(s => [s.key, s])));
    setEventKinds(response.event_kinds);
  }, []);
  const loadSettings = useCallback(() => {
    void api<SettingsResponse>('/settings').then(applySettings)
      .catch(error => toast(reasonOf(error, 'Could not load settings'), 'error'));
  }, [applySettings, toast]);

  useEffect(() => { loadStatus(); loadSettings(); }, [loadStatus, loadSettings]);
  // Worker, services and the queue move with runs and services; pause and
  // settings announce themselves.
  useLive(['run_created', 'run_updated', 'service_updated', 'system_updated'], () => loadStatus(), { fallbackMs: STATUS_POLL_MS });
  // Storage sizes arrive from a background measurement; while one is
  // running, or the first has not reported yet, ask again sooner so the bar
  // fills in. Right after the server starts there are no sizes and nothing
  // measuring yet, and the tile used to say "Measuring…" until a reload.
  useVisibleInterval(status != null && (status.storage.measuring || storageSegments(status.storage) == null
                                        || status.retention.cleanup.running),
                     () => loadStatus(), MEASURING_POLL_MS);

  // A save changes what the worker does next; the tiles should agree.
  const onSaved = useCallback((response: SettingsResponse) => { applySettings(response); loadStatus(); }, [applySettings, loadStatus]);

  return (
    <div className="settings-page">
      {statusError && !status && (
        <div className="callout callout--warning" role="alert">Could not read the system status: {statusError}</div>
      )}
      <SystemHero status={status} now={now} help={settings?.get('paused')?.help ?? null}
                  onChanged={next => { setStatus(next); loadSettings(); }} />
      <StatusTiles status={status} now={now} onRefresh={() => loadStatus(true)} />

      {/* One column of sections with a way to jump between them, instead of
          two columns of unequal cards: settings are read top to bottom. */}
      <div className="settings-cols">
        <nav className="settings-nav" aria-label="Sections">
          {SECTIONS.filter(label => full || OPEN_SECTIONS.includes(label)).map(label => (
            <button key={label} type="button" onClick={() => jumpTo(label)}>{label.replace(/ and .*/, '')}</button>
          ))}
        </nav>
        <div className="settings-stack">
          {!full && (
            <p className="settings-readonly">
              Settings, variables and backups are changed with full access. This token shows who you are signed in as, and the theme.
            </p>
          )}
          {settings && full && (
            <>
              <WorkersGroup settings={settings} now={now} onSaved={onSaved} />
              <RetentionGroup settings={settings} now={now} onSaved={onSaved} cleanup={status?.retention.cleanup}
                              last={status?.retention.last} />
              <NotificationsGroup settings={settings} eventKinds={eventKinds} now={now} onSaved={onSaved} />
              <CodeTrackingGroup settings={settings} now={now} onSaved={onSaved} />
            </>
          )}
          {full && <VariablesSection />}
          {settings && full && <TaskEnvironmentGroup settings={settings} now={now} onSaved={onSaved} />}
          <AccessSection />
          {full && <ChangeLogSection settings={settings} now={now} onSaved={onSaved} />}
          {full && <BackupSection home={status?.home ?? null} />}
          <AppearanceSection />
        </div>
      </div>
      {status && <SettingsFooter status={status} />}
    </div>
  );
}

/** The sections, by the label each one carries, in page order. */
/** The ones every signed-in browser sees; the rest change things. */
const OPEN_SECTIONS = ['Access', 'Appearance'];
const SECTIONS = ['Workers', 'Retention', 'Notifications', 'Code tracking', 'Variables and secrets', 'Task environment', 'Access', 'Change log', 'Backup and restore', 'Appearance'];

function jumpTo(label: string) {
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  document.querySelector(`.settings-stack section[aria-label="${label}"]`)
    ?.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' });
}

/* ─── Shared pieces ───────────────────────────────────────── */

/** A section's heading: an icon tile, a title, and what the section is for. */
function SectionHead({ icon, title, children, tone = 'accent' }: {
  icon: ReactNode; title: string; children?: ReactNode; tone?: 'accent' | 'warning' | 'success' | 'danger';
}) {
  return (
    <header className="settings-head">
      <span className={clsx('settings-head-icon', `is-${tone}`)}>{icon}</span>
      <div>
        <h3>{title}</h3>
        {children && <p>{children}</p>}
      </div>
    </header>
  );
}

/** A path shown as its last segment; the whole path on hover, copied on click. */
function PathChip({ path, what }: { path: string; what: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    void navigator.clipboard?.writeText(path).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    });
  };
  return (
    <button type="button" className={clsx('path-chip', copied && 'is-copied')} onClick={copy}
            title={`${path}\nClick to copy`} aria-label={`Copy the ${what} path: ${path}`}>
      <span className="path-chip-name">{basename(path)}</span>
      {copied ? <Check size={11} /> : <Copy size={11} />}
      <span className="path-chip-done" aria-live="polite">{copied ? 'Copied' : ''}</span>
    </button>
  );
}

/* ─── Hero: the system's state and the pause switch ───────── */

function SystemHero({ status, now, help, onChanged }: {
  status: SystemStatus | null; now: number; help: string | null; onChanged: (next: SystemStatus) => void;
}) {
  const can = useCan();
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const set = async (next: boolean) => {
    if (next && !confirm('Pause everything new? Queued runs and services wait until you resume; what is executing finishes.')) return;
    setBusy(true);
    try { onChanged(await post<SystemStatus>('/system/pause', { paused: next })); }
    catch (error) { toast(reasonOf(error, next ? 'Could not pause' : 'Could not resume'), 'error'); }
    finally { setBusy(false); }
  };
  if (!status) {
    return (
      <section className="hero-head settings-hero is-loading" aria-busy="true">
        <p className="hero-eyebrow">This RunRail</p>
        <h1>Settings</h1>
        <p className="hero-status"><i aria-hidden="true" />Reading the system status…</p>
      </section>
    );
  }
  const headline = systemHeadline(status);
  const paused = status.worker.paused;
  return (
    <section className={clsx('hero-head settings-hero', `is-${headline.tone}`)} aria-label="System">
      <p className="hero-eyebrow">This RunRail<i>·</i>settings apply without a restart</p>
      <h1>Settings</h1>
      {/* What the system is doing, as the page's verdict. */}
      <p className="hero-status">
        <i aria-hidden="true" />{headline.title}<span>·</span>Up {formatUptime(status.started_at, now)}<span>·</span>{headline.detail}
      </p>
      {paused ? (
        <div className="settings-pause-banner" role="status">
          <span>{pausedBanner(status.worker.running)}</span>
          {can('run') && <Button onClick={() => set(false)} disabled={busy}><Play size={13} /> Resume</Button>}
        </div>
      ) : can('run') && (
        <div className="detail-actions settings-hero-action">
          <Button variant="ghost" className="settings-pause-btn" onClick={() => set(true)} disabled={busy}
                  title={help ?? undefined}>
            <Pause size={13} /> Pause everything new
          </Button>
          <small>Queued runs and services wait; what is executing finishes.</small>
        </div>
      )}
    </section>
  );
}

/* ─── Tiles ───────────────────────────────────────────────── */

function Tile({ icon, label, value, children, tone = 'default', action, className }: {
  icon: ReactNode; label: string; value: ReactNode; children?: ReactNode;
  tone?: 'default' | 'warning' | 'success'; action?: ReactNode; className?: string;
}) {
  return (
    <div className={clsx('sys-card', `sys-card--${tone}`, className)}>
      <div className="sys-card-top">
        <span className="sys-card-icon">{icon}</span>
        <span className="sys-card-label">{label}</span>
        {action}
      </div>
      <strong className="sys-card-value">{value}</strong>
      {children && <div className="sys-card-note">{children}</div>}
    </div>
  );
}

/** One cell per worker slot, filled for each run executing: how busy the
 *  pool is, at a glance. Capped so a pool of 64 still fits. */
function SlotMeter({ used, size }: { used: number; size: number }) {
  const cells = Math.min(size, 16);
  const filled = size > cells ? Math.round((used / size) * cells) : used;
  return (
    <div className="slot-meter" role="img" aria-label={`${used} of ${size} run slots in use`}>
      {Array.from({ length: cells }, (_, i) => <span key={i} className={clsx(i < filled && 'is-on')} />)}
    </div>
  );
}

function StatusTiles({ status, now, onRefresh }: { status: SystemStatus | null; now: number; onRefresh: () => void }) {
  if (!status) return <div className="sys-grid" aria-hidden="true">{[0, 1, 2, 3, 4].map(i => <div key={i} className="sys-card is-skeleton" />)}</div>;
  const { worker, services, storage, database } = status;
  const bar = storageSegments(storage);
  return (
    <div className="sys-grid settings-status" aria-label="Status">
      <Tile icon={<Cpu size={15} />} label="Worker" tone={worker.paused ? 'warning' : 'default'}
            value={worker.paused ? <>Paused <em>· {worker.running} finishing</em></> : <>{worker.running} <em>running</em></>}>
        <SlotMeter used={worker.running} size={worker.concurrency} />
        <span>{worker.concurrency} at once · {worker.queued} queued · {worker.waiting_approval} waiting approval</span>
      </Tile>
      <Tile icon={<Server size={15} />} label="Services" tone={services.supervised || services.total === 0 ? 'default' : 'warning'}
            value={<>{services.running} <em>of {services.total} running</em></>}>
        {services.total > 0 && (
          <div className="service-dots" aria-hidden="true">
            {Array.from({ length: Math.min(services.total, 16) }, (_, i) => <span key={i} className={clsx(i < services.running && 'is-on')} />)}
          </div>
        )}
        <span>{services.total === 0 ? 'None defined'
          : services.supervised ? 'Supervised' : 'Nothing is supervising them — start runrail serve or runrail worker'}</span>
      </Tile>
      <Tile icon={<CalendarClock size={15} />} label="Next scheduled run"
            value={status.scheduler.next_fire_at ? formatCountdown(status.scheduler.next_fire_at, now) : 'Nothing scheduled'}>
        <span>{status.scheduler.next_fire_at ? formatDate(status.scheduler.next_fire_at) : 'No enabled workflow has a schedule'}</span>
      </Tile>
      <Tile icon={<Database size={15} />} label="Database"
            value={<>{database.backend === 'postgresql' ? 'PostgreSQL' : database.backend === 'sqlite' ? 'SQLite' : database.backend}
              {database.size_bytes != null && <em> · {formatSize(database.size_bytes)}</em>}</>}>
        <PathChip path={database.location} what="database" />
      </Tile>
      <Tile icon={<HardDrive size={15} />} label="Home folder" className="sys-card--storage"
            value={<>{bar ? formatSize(bar.total) : 'Measuring…'}
              {storage.measured_at && <em> · measured {timeAgo(storage.measured_at, now)}</em>}</>}
            action={
              <button type="button" className="icon-button sys-card-action" onClick={onRefresh}
                      disabled={storage.measuring} aria-label="Measure storage again" title="Measure again">
                <RefreshCw size={12} className={storage.measuring ? 'icon-spin' : undefined} />
              </button>
            }>
        {bar ? (
          <>
            <div className="storage-bar" role="img"
                 aria-label={bar.segments.map(s => `${s.label} ${formatSize(s.bytes)}`).join(', ')}>
              {bar.segments.filter(s => s.share > 0).map(s => (
                <span key={s.key} className={`is-${s.key}`} style={{ flexGrow: s.share }} />
              ))}
            </div>
          </>
        ) : <div className="storage-bar is-measuring" />}
        <div className="sys-card-foot">
          {bar && (
            <ul className="storage-legend">
              {bar.segments.map(s => (
                <li key={s.key}><i className={`is-${s.key}`} />{s.label} <b>{formatSize(s.bytes)}</b></li>
              ))}
            </ul>
          )}
          <PathChip path={status.home} what="home folder" />
        </div>
      </Tile>
    </div>
  );
}

/* ─── Setting groups ──────────────────────────────────────── */

interface GroupProps { settings: SettingsMap; now: number; onSaved: (response: SettingsResponse) => void }

/** The save shared by every group: all-or-nothing, with the server's reason
 *  kept next to the group that was refused. */
function useGroupSave(onSaved: (response: SettingsResponse) => void) {
  const { toast } = useToast();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async (values: Partial<SettingValues>): Promise<boolean> => {
    setSaving(true); setError(null);
    try {
      onSaved(await put<SettingsResponse>('/settings', values));
      toast('Saved');
      return true;
    } catch (caught) {
      const message = reasonOf(caught, 'Could not save');
      setError(message);
      // A validation (422) or pinned (409) answer is the group's own business;
      // anything else — the server is away — deserves the toast as well.
      if (!(caught instanceof ApiError) || (caught.status !== 422 && caught.status !== 409)) toast(message, 'error');
      return false;
    } finally { setSaving(false); }
  };
  return { save, saving, error, setError };
}

function SettingField({ setting, now, htmlFor, children }: { setting: Setting; now: number; htmlFor?: string; children: ReactNode }) {
  const locked = lockedNote(setting);
  return (
    <div className={clsx('field settings-field', setting.locked && 'is-locked')}>
      <span>
        {htmlFor ? <label htmlFor={htmlFor}>{setting.title}</label> : setting.title}
        <em className={clsx('settings-provenance', `is-${setting.source}`)}>{provenance(setting, now)}</em>
      </span>
      {children}
      <small>{setting.help}</small>
      {locked && <small className="settings-locked">{locked}</small>}
    </div>
  );
}

function GroupFooter({ error, dirty, children }: { error: string | null; dirty: boolean; children: ReactNode }) {
  return (
    <div className="settings-actions">
      {error ? <p className="settings-error" role="alert">{error}</p>
        : dirty ? <p className="settings-dirty">Unsaved changes</p> : null}
      {children}
    </div>
  );
}

function Toggle({ id, checked, disabled, onChange, label }: {
  id: string; checked: boolean; disabled?: boolean; onChange: (next: boolean) => void; label: string;
}) {
  return (
    <label className="toggle">
      <input id={id} type="checkbox" checked={checked} disabled={disabled} aria-label={label}
             onChange={e => onChange(e.target.checked)} />
      <span />
    </label>
  );
}

/** − [n] + : the number stays typeable, the buttons step within range. */
function Stepper({ id, text, onText, min, max, disabled }: {
  id: string; text: string; onText: (next: string) => void; min: number; max: number; disabled?: boolean;
}) {
  const current = Number(text);
  const step = (delta: number) => {
    const base = Number.isInteger(current) ? current : min;
    onText(String(Math.min(max, Math.max(min, base + delta))));
  };
  return (
    <div className={clsx('stepper', disabled && 'is-disabled')}>
      <button type="button" onClick={() => step(-1)} disabled={disabled || current <= min} aria-label="Fewer"><Minus size={13} /></button>
      <input id={id} type="number" min={min} max={max} step={1} inputMode="numeric" value={text}
             disabled={disabled} onChange={e => onText(e.target.value)} />
      <button type="button" onClick={() => step(1)} disabled={disabled || current >= max} aria-label="More"><Plus size={13} /></button>
    </div>
  );
}

/** Only the keys the page may change go in a save; a pinned key would make
 *  the whole save a 409. */
function unlocked(settings: SettingsMap, values: Partial<SettingValues>): Partial<SettingValues> {
  const out: Partial<SettingValues> = {};
  for (const key of Object.keys(values) as SettingKey[]) {
    if (!settings.get(key)?.locked) Object.assign(out, { [key]: values[key] });
  }
  return out;
}

/* Workers: how much runs at once. */
function WorkersGroup({ settings, now, onSaved }: GroupProps) {
  const concurrency = settings.get('worker_concurrency');
  const parallelism = settings.get('task_parallelism');
  const [runsText, setRunsText] = useState(String(valueOf(settings, 'worker_concurrency') ?? ''));
  const [tasksText, setTasksText] = useState(String(valueOf(settings, 'task_parallelism') ?? ''));
  useEffect(() => { setRunsText(String(valueOf(settings, 'worker_concurrency') ?? '')); }, [concurrency?.value]);
  useEffect(() => { setTasksText(String(valueOf(settings, 'task_parallelism') ?? '')); }, [parallelism?.value]);
  const { save, saving, error, setError } = useGroupSave(onSaved);
  if (!concurrency || !parallelism) return null;
  const runs = parseCount(runsText, 1, 64);
  const tasks = parseCount(tasksText, 1, 64);
  const dirty = (runs.ok && runs.value !== concurrency.value) || (tasks.ok && tasks.value !== parallelism.value)
    || !runs.ok || !tasks.ok;
  const submit = () => {
    if (!runs.ok) { setError(`${concurrency.title}: ${runs.reason}`); return; }
    if (!tasks.ok) { setError(`${parallelism.title}: ${tasks.reason}`); return; }
    void save(unlocked(settings, { worker_concurrency: runs.value, task_parallelism: tasks.value }));
  };
  return (
    <section className="settings-section settings-group" aria-label="Workers">
      <SectionHead icon={<Cpu size={15} />} title="Workers">How much executes at once.</SectionHead>
      <div className="form-stack">
        <SettingField setting={concurrency} now={now} htmlFor="setting-worker-concurrency">
          <Stepper id="setting-worker-concurrency" text={runsText} onText={setRunsText} min={1} max={64} disabled={concurrency.locked} />
        </SettingField>
        <SettingField setting={parallelism} now={now} htmlFor="setting-task-parallelism">
          <Stepper id="setting-task-parallelism" text={tasksText} onText={setTasksText} min={1} max={64} disabled={parallelism.locked} />
        </SettingField>
      </div>
      <GroupFooter error={error} dirty={dirty && runs.ok && tasks.ok}>
        <Button onClick={submit} disabled={!dirty || saving || (concurrency.locked && parallelism.locked)}>{saving ? 'Saving…' : 'Save'}</Button>
      </GroupFooter>
    </section>
  );
}

/* Retention: how long finished runs are kept, with what a change would delete
   said before it can be saved. */
type RetentionChoice = 'forever' | 'custom' | number;

function RetentionGroup({ settings, now, onSaved, cleanup, last }: GroupProps & {
  cleanup?: CleanupState; last?: LastCleanup | null;
}) {
  const setting = settings.get('retention_days');
  const saved = valueOf(settings, 'retention_days');
  const choiceFor = (days: number | null | undefined): RetentionChoice =>
    days == null ? 'forever' : RETENTION_PRESETS.some(p => p.days === days) ? days : 'custom';
  const [choice, setChoice] = useState<RetentionChoice>(choiceFor(saved));
  const [daysText, setDaysText] = useState(saved == null ? '' : String(saved));
  useEffect(() => { setChoice(choiceFor(saved)); setDaysText(saved == null ? '' : String(saved)); }, [saved]);
  const [preview, setPreview] = useState<RetentionPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const { save, saving, error, setError } = useGroupSave(onSaved);

  const parsed = choice === 'forever' ? { ok: true as const, value: null }
    : typeof choice === 'number' ? { ok: true as const, value: choice } : parseDays(daysText);
  const wanted = parsed.ok ? parsed.value : undefined;
  // The preview for the choice on screen, ~400ms after the last change; an
  // older answer never lands over a newer question.
  // Asked again when a cleanup finishes: what it would delete has changed.
  const cleaned = cleanup && !cleanup.running ? cleanup.finished_at : null;
  const ticket = useRef(0);
  useEffect(() => {
    const mine = ++ticket.current;
    setPreview(null); setPreviewError(null);
    if (wanted == null) return;
    const timer = window.setTimeout(() => {
      void api<RetentionPreview>(`/system/retention-preview?days=${wanted}`)
        .then(result => { if (ticket.current === mine) setPreview(result); })
        .catch(caught => { if (ticket.current === mine) setPreviewError(reasonOf(caught, 'Could not preview')); });
    }, PREVIEW_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [wanted, cleaned]);
  const cleaning = cleanupLine(cleanup, now);
  // The fresh notice says it louder; otherwise the record says it quietly.
  const lastLine = cleaning ? null : lastCleanupLine(last, now);

  if (!setting) return null;
  const dirty = !parsed.ok || wanted !== saved;
  const previewReady = wanted == null || (preview != null && preview.days === wanted);
  const pick = (next: RetentionChoice) => {
    setChoice(next);
    if (typeof next === 'number') setDaysText(String(next));
    if (next === 'custom' && !daysText) setDaysText(String(saved ?? 60));
  };
  const submit = () => {
    if (!parsed.ok) { setError(`${setting.title}: ${parsed.reason}`); return; }
    if (preview && preview.runs > 0 && !confirm(`${retentionSentence(preview)}. Finished runs older than ${preview.days} days are deleted with their logs and artifacts now, and every six hours after. Continue?`)) return;
    void save({ retention_days: parsed.value });
  };
  const shown = preview && preview.days === wanted ? preview : null;
  // The saved figure is a status, not a warning; only a new choice is.
  const settled = !dirty && wanted != null;
  const options: { value: RetentionChoice; label: string }[] = [
    { value: 'forever', label: 'Forever' }, ...RETENTION_PRESETS.map(p => ({ value: p.days, label: p.label })),
    { value: 'custom', label: 'Custom' },
  ];
  return (
    <section className="settings-section settings-group" aria-label="Retention">
      <SectionHead icon={<Trash2 size={15} />} title="Retention" tone={saved == null ? 'accent' : 'warning'}>
        How long finished runs are kept.
      </SectionHead>
      <div className="form-stack">
        <SettingField setting={setting} now={now}>
          <div className="segmented" role="radiogroup" aria-label="Keep runs for">
            {options.map(option => (
              <label key={String(option.value)} className={clsx('segmented-option', choice === option.value && 'is-on')}>
                <input type="radio" name="retention" checked={choice === option.value} disabled={setting.locked}
                       onChange={() => pick(option.value)} />
                {option.label}
              </label>
            ))}
          </div>
          {choice === 'custom' && (
            <div className="settings-inline-field">
              <input id="setting-retention-days" type="number" min={1} step={1} inputMode="numeric" value={daysText}
                     aria-label="Days to keep runs" disabled={setting.locked} onChange={e => setDaysText(e.target.value)} />
              <span className="settings-unit">days</span>
            </div>
          )}
        </SettingField>
        {cleaning && (
          <p className={clsx('retention-cleanup', `is-${cleaning.tone}`)} role="status">
            {cleaning.tone === 'busy' ? <RefreshCw size={12} className="icon-spin" /> : <Check size={12} />}
            {cleaning.text}
          </p>
        )}
        {lastLine && <p className="retention-last">{lastLine}</p>}
        {!setting.locked && !cleanup?.running && (
          <div className={clsx('retention-card', !settled && shown && shown.runs > 0 && 'is-destructive',
                               wanted === null && 'is-forever', settled && 'is-settled')}>
            {shown && !settled && (
              <div className="retention-figures" aria-hidden="true">
                <div><b>{shown.partial ? '≥ ' : ''}{shown.runs.toLocaleString('en-US')}</b><span>runs deleted</span></div>
                <div><b>{shown.partial ? '≥ ' : ''}{formatSize(shown.bytes)}</b><span>freed</span></div>
                <div><b>{shown.runs_kept.toLocaleString('en-US')}</b><span>runs kept</span></div>
              </div>
            )}
            <p className="retention-preview" role="status">
              {wanted === null ? 'Nothing is ever deleted.'
                : !parsed.ok ? parsed.reason
                : previewError ? `Could not preview: ${previewError}`
                : shown ? (settled ? settledSentence(shown) : retentionSentence(shown))
                : 'Working out what this would delete…'}
            </p>
          </div>
        )}
      </div>
      <GroupFooter error={error} dirty={dirty && parsed.ok}>
        <Button onClick={submit} disabled={!dirty || saving || setting.locked || !previewReady}>{saving ? 'Saving…' : 'Save'}</Button>
      </GroupFooter>
    </section>
  );
}

/** The 24 hours with the quiet span shaded. */
function QuietBar({ start, end }: { start: string; end: string }) {
  const spans = quietSpans(start, end);
  return (
    <div className="quiet-bar" aria-hidden="true">
      <div className="quiet-track">
        {spans.map(([from, to], i) => <span key={i} style={{ left: `${from * 100}%`, width: `${(to - from) * 100}%` }} />)}
      </div>
      <div className="quiet-ticks"><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></div>
    </div>
  );
}

/* Notifications: where alerts go, which ones, and when not to. */
function NotificationsGroup({ settings, eventKinds, now, onSaved }: GroupProps & { eventKinds: string[] }) {
  const webhook = settings.get('notify_webhook_url');
  const events = settings.get('notify_events');
  const quiet = settings.get('quiet_hours');
  const services = settings.get('apprise_services');
  const savedServices = valueOf(settings, 'apprise_services') ?? [];
  const [servicesText, setServicesText] = useState(savedServices.join(', '));
  useEffect(() => { setServicesText(savedServices.join(', ')); }, [services?.value]);
  const savedUrl = valueOf(settings, 'notify_webhook_url') ?? null;
  const savedEvents = valueOf(settings, 'notify_events') ?? [];
  const savedQuiet = valueOf(settings, 'quiet_hours') ?? null;
  const [urlText, setUrlText] = useState(savedUrl ?? '');
  const [chosen, setChosen] = useState<string[]>(savedEvents);
  const [quietOn, setQuietOn] = useState(savedQuiet != null);
  const [start, setStart] = useState(savedQuiet?.start ?? '22:00');
  const [end, setEnd] = useState(savedQuiet?.end ?? '07:00');
  const [zone, setZone] = useState(savedQuiet?.timezone ?? viewerZone());
  useEffect(() => { setUrlText(savedUrl ?? ''); }, [savedUrl]);
  useEffect(() => { setChosen(savedEvents); }, [events?.value]);
  useEffect(() => {
    setQuietOn(savedQuiet != null);
    if (savedQuiet) { setStart(savedQuiet.start); setEnd(savedQuiet.end); setZone(savedQuiet.timezone); }
  }, [quiet?.value]);
  const zones = useMemo(() => typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : [], []);
  const groups = useMemo(() => groupEvents(eventKinds), [eventKinds]);
  const { save, saving, error } = useGroupSave(onSaved);
  const [test, setTest] = useState<{ busy: boolean; result?: NotifyTestResult | string }>({ busy: false });

  if (!webhook || !events || !quiet) return null;
  const quietValue: QuietHours | null = quietOn ? { start, end, timezone: zone.trim() || 'UTC' } : null;
  const serviceNames = parseServices(servicesText);
  const values: Partial<SettingValues> = {
    notify_webhook_url: urlText.trim() || null, notify_events: chosen, quiet_hours: quietValue,
    ...(services && !services.locked ? { apprise_services: serviceNames } : {}),
  };
  const dirty = !sameValue(values.notify_webhook_url, webhook.value) || !sameValue(chosen, events.value)
    || !sameValue(quietValue, quiet.value) || (!!services && !sameValue(serviceNames, savedServices));
  const toggleKind = (kind: string, on: boolean) =>
    setChosen(prev => on ? [...prev.filter(k => k !== kind), kind] : prev.filter(k => k !== kind));
  const sendTest = async () => {
    setTest({ busy: true });
    try { setTest({ busy: false, result: await post<NotifyTestResult>('/settings/notify-test', {}) }); }
    catch (caught) { setTest({ busy: false, result: reasonOf(caught, 'Could not send') }); }
  };
  const r = test.result;
  const allOn = eventKinds.every(kind => chosen.includes(kind));
  return (
    <section className="settings-section settings-group settings-group--wide" aria-label="Notifications">
      <SectionHead icon={<Bell size={15} />} title="Notifications">
        Where alerts go, which ones, and when to keep quiet. Everything still shows in Activity.
      </SectionHead>
      <div className="notify-layout">
        <div className="form-stack">
          <SettingField setting={webhook} now={now} htmlFor="setting-webhook-url">
            <WebhookInput id="setting-webhook-url" value={urlText} onChange={setUrlText} disabled={webhook.locked}
                          hint="alerts webhook" placeholder="https://hooks.slack.com/services/…"
                          onMoved={reference => void save(unlocked(settings, { notify_webhook_url: reference }))} />
            <div className="webhook-test">
              <button type="button" className="btn btn-ghost btn-sm" disabled={test.busy || !savedUrl} onClick={sendTest}
                      title={savedUrl ? 'Post a test message to the saved webhook' : 'Save a webhook first'}>
                <Bell size={12} /> {test.busy ? 'Sending…' : 'Send a test message'}
              </button>
              {r && (typeof r === 'string'
                ? <small className="webhook-test-result is-bad">{r}</small>
                : r.ok
                  ? <small className="webhook-test-result is-ok">{r.url_host ? `Delivered to ${r.url_host}.` : 'Delivered.'}</small>
                  : <small className="webhook-test-result is-bad">{r.url_host ? `${r.url_host} answered: ${r.error}` : r.error}</small>)}
              {!r && urlText.trim() && urlText.trim() !== savedUrl && <small className="muted">Save first to test this URL.</small>}
            </div>
          </SettingField>
          {services && (
            <SettingField setting={services} now={now} htmlFor="setting-apprise-services">
              <input id="setting-apprise-services" type="text" value={servicesText} disabled={services.locked}
                     spellCheck={false} autoComplete="off" placeholder="discord, tgram, ntfy"
                     onChange={e => setServicesText(e.target.value)} />
            </SettingField>
          )}
          <SettingField setting={quiet} now={now}>
            <div className="settings-toggle-row">
              <span className="settings-hint">
                {quietOn ? <><BellOff size={12} /> Nothing is posted from {start} to {end} ({zone || 'UTC'})</> : 'Off — alerts go out around the clock'}
              </span>
              <Toggle id="setting-quiet-hours" label={quiet.title} checked={quietOn} onChange={setQuietOn} />
            </div>
            {quietOn && (
              <>
                <QuietBar start={start} end={end} />
                <div className="settings-quiet">
                  <label className="field"><span>From</span>
                    <input type="time" step={60} value={start} onChange={e => setStart(e.target.value)} aria-label="Quiet hours start" /></label>
                  <label className="field"><span>Until</span>
                    <input type="time" step={60} value={end} onChange={e => setEnd(e.target.value)} aria-label="Quiet hours end" /></label>
                  <label className="field settings-quiet-zone"><span>Timezone</span>
                    <input type="text" list="settings-zones" value={zone} onChange={e => setZone(e.target.value)} aria-label="Quiet hours timezone" />
                  </label>
                  {zones.length > 0 && <datalist id="settings-zones">{zones.map(z => <option key={z} value={z} />)}</datalist>}
                </div>
              </>
            )}
          </SettingField>
        </div>
        <SettingField setting={events} now={now}>
          <div className="event-head">
            <span className="settings-hint">{chosen.length} of {eventKinds.length} kinds go out</span>
            <button type="button" className="text-button" onClick={() => setChosen(allOn ? [] : [...eventKinds])}>
              {allOn ? 'None' : 'All'}
            </button>
          </div>
          <div className="event-groups" role="group" aria-label={events.title}>
            {groups.map(group => (
              <div key={group.title} className="event-group">
                <span className="event-group-title">{group.title}</span>
                <div className="event-chips">
                  {group.kinds.map(kind => {
                    const on = chosen.includes(kind);
                    return (
                      <label key={kind} className={clsx('event-chip', on && 'is-on')}>
                        <input type="checkbox" checked={on} onChange={e => toggleKind(kind, e.target.checked)} />
                        <span className="event-chip-box">{on && <Check size={11} />}</span>
                        {eventLabel(kind)}
                      </label>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        </SettingField>
      </div>
      <GroupFooter error={error} dirty={dirty}>
        <Button onClick={() => save(unlocked(settings, values))} disabled={!dirty || saving}>{saving ? 'Saving…' : 'Save'}</Button>
      </GroupFooter>
    </section>
  );
}

function CodeTrackingGroup({ settings, now, onSaved }: GroupProps) {
  const setting = settings.get('code_tracking');
  const saved = (valueOf(settings, 'code_tracking') ?? 'auto') as CodeTracking;
  const [choice, setChoice] = useState<CodeTracking>(saved);
  useEffect(() => { setChoice(saved); }, [saved]);
  const { save, saving, error } = useGroupSave(onSaved);
  if (!setting) return null;
  const dirty = choice !== saved;
  return (
    <section className="settings-section settings-group settings-group--wide" aria-label="Code tracking">
      <SectionHead icon={<FileCode2 size={15} />} title="Code tracking">
        What each task records of its code, so a failed run can show what changed since the last good one.
        Read-only: nothing in your folders is written, and .env files, keys and credentials are never read.
      </SectionHead>
      <SettingField setting={setting} now={now}>
        <div className="tracking-options" role="radiogroup" aria-label={setting.title}>
          {CODE_TRACKING_OPTIONS.map(option => (
            <label key={option.value} className={clsx('tracking-option', choice === option.value && 'is-on')}>
              <input type="radio" name="code-tracking" value={option.value} checked={choice === option.value}
                     disabled={setting.locked} onChange={() => setChoice(option.value)} />
              <strong>{option.title}</strong>
              <span>{option.text}</span>
            </label>
          ))}
        </div>
      </SettingField>
      <GroupFooter error={error} dirty={dirty}>
        <Button onClick={() => save(unlocked(settings, { code_tracking: choice }))} disabled={!dirty || saving || setting.locked}>
          {saving ? 'Saving…' : 'Save'}
        </Button>
      </GroupFooter>
    </section>
  );
}

/* ─── Variables & secrets ─────────────────────────────────── */

/** Sends JSON with any method; api() sets the content type. */
const send = <T,>(path: string, method: 'POST' | 'PATCH' | 'DELETE', body?: unknown) =>
  api<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });

function VariablesSection() {
  const [data, setData] = useState<VariablesResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  useEffect(() => {
    void api<VariablesResponse>('/variables').then(next => { setData(next); setLoadError(null); })
      .catch(error => setLoadError(reasonOf(error, 'Could not load variables')));
  }, []);
  const rows = data?.variables ?? [];
  const places = data?.places ?? NO_PLACES;
  const secrets = rows.filter(r => r.secret).length;
  const key = data?.key;
  return (
    <section className="settings-section settings-section--wide settings-vars" aria-label="Variables and secrets">
      <SectionHead icon={<KeyRound size={15} />} title="Variables & secrets">
        Tasks and services get these as environment variables: all of them, or only the ones you choose.
        A project&apos;s own variables win over the global ones, then an environment&apos;s, then a service&apos;s.
      </SectionHead>
      {loadError && <p className="settings-error" role="alert">{loadError}</p>}
      {key?.problem && <div className="callout callout--warning" role="alert">{keyLine(key)}</div>}
      <AddVariable rows={rows} places={places} onSaved={setData} />
      {data && (rows.length === 0 ? (
        <p className="vars-empty">Nothing yet. Add a database host, a folder, an API token — anything your scripts read from the environment.</p>
      ) : (
        <ul className="vars-list" aria-label="Saved variables">
          {rows.map(row => <VariableItem key={row.id} row={row} places={places} onSaved={setData} />)}
        </ul>
      ))}
      {key && (
        <div className="vars-foot">
          <p className="vars-foot-line">
            <Lock size={12} /> {secrets > 0 || key.source ? keyLine(key) : 'Secrets are stored encrypted.'} They show as <code>{MASK}</code> in logs, notebooks and reports.
            {key.source === 'file' && <> <PathChip path={key.path} what="secrets key" /></>}
          </p>
          <p className="vars-foot-line">
            Read them as <code>$NAME</code>, <code>%NAME%</code> in Windows commands, or <code>os.environ[&quot;NAME&quot;]</code> in Python.
            A service&apos;s or an environment&apos;s variable, or a webhook address, can take its value from a secret: <code className="code-whole">{'{{ secrets.NAME }}'}</code>.
          </p>
          <p className="vars-foot-line">
            Choosing where a secret is available keeps it out of environments that have no use for it. It guards against
            accidents, such as a script that prints its environment. It is not a wall between workflows: tasks run as
            your user, which can read RunRail&apos;s data folder.
          </p>
        </div>
      )}
    </section>
  );
}

const NO_PLACES: Places = { projects: [], workflows: [], services: [] };

/** Where a variable goes. `value` is null until a choice is made, which is
 *  how a new secret starts: it is not handed to everything by default.
 *  With many places, the chips get a filter box and scroll inside a capped
 *  height, and the chosen ones are repeated above so they stay in sight. */
function ScopeChooser({ id, value, onChange, places }: {
  id: string; value: AvailableTo | null; onChange: (next: AvailableTo) => void; places: Places;
}) {
  const [query, setQuery] = useState('');
  const chosen = value != null && !value.everything;
  const toggle = (kind: PlaceKind, placeId: number, on: boolean) => {
    const current = value ?? NOWHERE;
    onChange({ ...current, everything: false,
               [kind]: on ? [...current[kind].filter(i => i !== placeId), placeId] : current[kind].filter(i => i !== placeId) });
  };
  const kinds = PLACE_KINDS.filter(({ kind }) => places[kind].length > 0);
  const total = placeCount(places);
  const many = total >= PLACE_FILTER_FROM;
  const shown = filterPlaces(places, many ? query : '');
  const shownKinds = kinds.filter(({ kind }) => shown[kind].length > 0);
  const picked = chosen ? chosenPlaces(places, value) : [];
  const chip = (kind: PlaceKind, place: Place, key: string) => {
    const on = chosen && value[kind].includes(place.id);
    return (
      <label key={key} className={clsx('event-chip', on && 'is-on')}>
        <input type="checkbox" id={`${id}-${key}`} checked={on} onChange={e => toggle(kind, place.id, e.target.checked)} />
        <span className="event-chip-box">{on && <Check size={11} />}</span>
        {place.name}
      </label>
    );
  };
  return (
    <div className="vars-scope" role="group" aria-label="Available to">
      <div className="vars-scope-kind">
        <span className="vars-scope-label">Available to</span>
        <div className="vars-kind">
          <button type="button" aria-pressed={value?.everything === true} className={clsx(value?.everything && 'is-on')}
                  onClick={() => onChange(EVERYTHING)}>Everything</button>
          <button type="button" aria-pressed={chosen} className={clsx(chosen && 'is-on')}
                  onClick={() => onChange(value && !value.everything ? value : NOWHERE)}>Chosen places</button>
        </div>
        {value == null && <span className="settings-hint">Choose where this secret goes.</span>}
        {value?.everything && <span className="settings-hint">Every task and service gets it.</span>}
      </div>
      {chosen && (kinds.length === 0 ? (
        <span className="settings-hint">There are no projects, workflows or services to choose yet. Until there are, it is used only where a value refers to it.</span>
      ) : (
        <>
          {many && (
            <div className="vars-places-head">
              <div className="field vars-places-filter">
                <input type="search" value={query} placeholder={`Filter ${total} places`} aria-label="Filter places"
                       autoComplete="off" spellCheck={false} onChange={e => setQuery(e.target.value)}
                       onKeyDown={e => { if (e.key === 'Enter') e.preventDefault(); }} />
              </div>
              <span className="settings-hint">{picked.length === 0 ? 'None chosen yet' : `${picked.length} chosen`}</span>
            </div>
          )}
          {many && picked.length > 0 && (
            <div className="event-group vars-places-chosen">
              <span className="event-group-title">Chosen</span>
              <div className="event-chips">{picked.map(({ kind, place }) => chip(kind, place, `chosen-${kind}-${place.id}`))}</div>
            </div>
          )}
          <div className={clsx('event-groups', many && 'vars-places-list')}>
            {shownKinds.length === 0 ? (
              <span className="settings-hint">No place has &ldquo;{query.trim()}&rdquo; in its name.</span>
            ) : shownKinds.map(({ kind, title }) => (
              <div key={kind} className="event-group">
                <span className="event-group-title">{title}</span>
                <div className="event-chips">{shown[kind].map(place => chip(kind, place, `${kind}-${place.id}`))}</div>
              </div>
            ))}
          </div>
        </>
      ))}
    </div>
  );
}

function KindSwitch({ secret, onChange }: { secret: boolean; onChange: (secret: boolean) => void }) {
  return (
    <div className="vars-kind" role="group" aria-label="Kind">
      <button type="button" aria-pressed={!secret} className={clsx(!secret && 'is-on')} onClick={() => onChange(false)}>Variable</button>
      <button type="button" aria-pressed={secret} className={clsx(secret && 'is-on')} onClick={() => onChange(true)}><Lock size={11} /> Secret</button>
    </div>
  );
}

function ValueInput({ id, value, onChange, secret, placeholder, autoFocus }: {
  id: string; value: string; onChange: (value: string) => void; secret: boolean; placeholder: string; autoFocus?: boolean;
}) {
  const [shown, setShown] = useState(false);
  return (
    <div className="vars-value-input">
      <input id={id} type={secret && !shown ? 'password' : 'text'} value={value} placeholder={placeholder}
             autoComplete="off" spellCheck={false} autoFocus={autoFocus} onChange={e => onChange(e.target.value)} />
      {secret && (
        <button type="button" className="vars-peek" onClick={() => setShown(s => !s)}
                aria-label={shown ? 'Hide what you typed' : 'Show what you typed'} title={shown ? 'Hide' : 'Show what you typed'}>
          {shown ? <EyeOff size={13} /> : <Eye size={13} />}
        </button>
      )}
    </div>
  );
}

function AddVariable({ rows, places, onSaved }: { rows: VariableRow[]; places: Places; onSaved: (next: VariablesResponse) => void }) {
  const { toast } = useToast();
  const [name, setName] = useState('');
  const [value, setValue] = useState('');
  const [note, setNote] = useState('');
  const [secret, setSecret] = useState(false);
  // A project's own variable, or (null) a global one with a choice of where it goes.
  const [projectId, setProjectId] = useState<number | null>(null);
  // A plain variable goes everywhere unless narrowed. A secret has to be placed.
  const [scope, setScope] = useState<AvailableTo | null>(EVERYTHING);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const setKind = (next: boolean) => { setSecret(next); setScope(next ? null : EVERYTHING); };
  const taken = rows.filter(r => r.project_id === projectId).map(r => r.name);
  const problem = variableNameProblem(name, taken) ?? secretValueProblem(value, secret);
  const placed = projectId != null || scope != null;
  const ready = name.trim() !== '' && !problem && !busy && (!secret || value !== '') && placed;
  const submit = async (e: { preventDefault: () => void }) => {
    e.preventDefault();
    if (!ready) return;
    setBusy(true); setError(null);
    try {
      const saved = await send<VariablesResponse>('/variables', 'POST', {
        name: name.trim(), value, secret, description: note.trim() || null,
        ...(projectId != null ? { project_id: projectId } : { available_to: scope }),
      });
      onSaved(saved);
      toast(secret ? `Secret ${name.trim()} saved` : `Variable ${name.trim()} saved`);
      setName(''); setValue(''); setNote(''); setScope(secret ? null : EVERYTHING);
    } catch (caught) { setError(reasonOf(caught, 'Could not save')); }
    finally { setBusy(false); }
  };
  return (
    <form className="vars-add" onSubmit={submit} aria-label="Add a variable">
      <KindSwitch secret={secret} onChange={setKind} />
      <label className="field vars-add-name"><span>Name</span>
        <input value={name} placeholder={secret ? 'DB_PASSWORD' : 'DATA_DIR'} autoComplete="off" spellCheck={false}
               onChange={e => setName(e.target.value)} />
      </label>
      <label className="field vars-add-value" htmlFor="new-variable-value"><span>Value</span>
        <ValueInput id="new-variable-value" value={value} onChange={setValue} secret={secret}
                    placeholder={secret ? 'Hidden once saved' : '/srv/data'} />
      </label>
      <label className="field vars-add-note"><span>Note <em>optional</em></span>
        <input value={note} placeholder="What it is for" onChange={e => setNote(e.target.value)} />
      </label>
      <Button type="submit" disabled={!ready}><Plus size={13} /> {busy ? 'Saving…' : 'Add'}</Button>
      <div className="vars-add-scope">
        {places.projects.length > 0 && (
          <label className="field vars-add-owner"><span>Belongs to</span>
            <select value={projectId ?? ''} aria-label="Belongs to"
                    onChange={e => setProjectId(e.target.value === '' ? null : Number(e.target.value))}>
              <option value="">All of RunRail</option>
              {places.projects.map(project => <option key={project.id} value={project.id}>Project {project.name}</option>)}
            </select>
          </label>
        )}
        {projectId == null
          ? <ScopeChooser id="new-variable-scope" value={scope} onChange={setScope} places={places} />
          : <span className="settings-hint">Only this project&apos;s tasks and services get it, and it wins over a global one of the same name.</span>}
      </div>
      {(error || (name.trim() && problem)) && <p className="settings-error vars-add-error" role="alert">{error ?? problem}</p>}
    </form>
  );
}

function VariableItem({ row, places, onSaved }: { row: VariableRow; places: Places; onSaved: (next: VariablesResponse) => void }) {
  const { toast } = useToast();
  const now = useNow(true, 60_000);
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState('');
  const [scope, setScope] = useState<AvailableTo | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const start = () => { setValue(row.secret ? '' : row.value ?? ''); setError(null); setScope(null); setEditing(true); };
  const run = async (action: () => Promise<VariablesResponse>, done: string) => {
    setBusy(true); setError(null);
    try { onSaved(await action()); setEditing(false); setScope(null); toast(done); }
    catch (caught) { setError(reasonOf(caught, 'Could not save')); }
    finally { setBusy(false); }
  };
  const save = () => run(() => send<VariablesResponse>(`/variables/${row.id}`, 'PATCH', { value }),
                         row.secret ? `Secret ${row.name} replaced` : `Variable ${row.name} saved`);
  const saveScope = () => scope && run(() => send<VariablesResponse>(`/variables/${row.id}`, 'PATCH', { available_to: scope }),
                                       `${row.name} is now available to ${availableLine({ ...row, available_to: scope }, places).toLowerCase()}`);
  const makeSecret = () => {
    if (!confirm(`Make ${row.name} a secret? Its value will be encrypted, hidden in logs, and never shown again.`)) return;
    void run(() => send<VariablesResponse>(`/variables/${row.id}`, 'PATCH', { secret: true }), `${row.name} is now a secret`);
  };
  const remove = () => {
    const used = row.referred_in.length > 0 ? ` ${referredLine(row.referred_in)}, which will stop working.` : '';
    if (!confirm(`Delete ${row.name}? Tasks and services started from now on will not get it.${used}`)) return;
    void run(() => send<VariablesResponse>(`/variables/${row.id}`, 'DELETE'), `${row.name} deleted`);
  };
  const valueProblem = secretValueProblem(value, row.secret);
  const override = overrideLine(row.overridden_in);
  const referred = referredLine(row.referred_in);
  return (
    <li className={clsx('vars-item', row.secret && 'is-secret', row.problem && 'has-problem')}>
      <div className="vars-item-name">
        <code>{row.name}</code>
        {row.secret && <span className="vars-badge"><Lock size={10} /> Secret</span>}
        {row.project && <span className="vars-badge vars-badge--project">Project {row.project}</span>}
        {row.description && <span className="vars-note">{row.description}</span>}
      </div>
      <div className="vars-item-value">
        {editing ? (
          <form className="vars-edit" onSubmit={e => { e.preventDefault(); if (!valueProblem && !busy) void save(); }}>
            <ValueInput id={`variable-${row.id}`} value={value} onChange={setValue} secret={row.secret} autoFocus
                        placeholder={row.secret ? 'The new value' : ''} />
            <Button type="submit" size="sm" disabled={busy || !!valueProblem || (row.secret && value === '')}>{busy ? 'Saving…' : 'Save'}</Button>
            <Button variant="ghost" size="sm" onClick={() => setEditing(false)} disabled={busy}>Cancel</Button>
          </form>
        ) : row.secret ? (
          row.problem
            ? <span className="vars-problem">Not set for tasks: {row.problem}. Enter it again.</span>
            : <span className="vars-masked" title="The value is never shown again"><span aria-hidden="true">{MASK}</span> <small>set {timeAgo(row.updated_at, now)}</small></span>
        ) : (
          <span className="vars-plain" title={row.value ?? ''}>{row.value === '' ? <em>empty</em> : row.value}</span>
        )}
        {(error || (editing && valueProblem)) && <small className="settings-error" role="alert">{error ?? valueProblem}</small>}
        {!editing && (
          <small className="vars-override vars-where">
            Available to: {availableLine(row, places)}
            {row.project_id == null && scope == null && (
              <button type="button" className="text-button" onClick={() => { setError(null); setScope(row.available_to); }}
                      aria-label={`Change where ${row.name} is available`}>Change</button>
            )}
          </small>
        )}
        {scope != null && !editing && (
          <div className="vars-scope-edit">
            <ScopeChooser id={`variable-${row.id}-scope`} value={scope} onChange={setScope} places={places} />
            <div className="settings-inline-actions">
              <Button size="sm" onClick={() => void saveScope()} disabled={busy}>{busy ? 'Saving…' : 'Save'}</Button>
              <Button variant="ghost" size="sm" onClick={() => setScope(null)} disabled={busy}>Cancel</Button>
            </div>
          </div>
        )}
        {referred && !editing && <small className="vars-override">{referred}</small>}
        {!editing && <small className="vars-override">{receivedLine(row, now)}</small>}
        {override && !editing && <small className="vars-override">{override}</small>}
      </div>
      {!editing && (
        <div className="vars-item-actions">
          <button type="button" className="icon-button" onClick={start} disabled={busy}
                  title={row.secret ? 'Replace the value' : 'Edit the value'} aria-label={row.secret ? `Replace ${row.name}` : `Edit ${row.name}`}>
            <Pencil size={13} />
          </button>
          {!row.secret && (
            <button type="button" className="icon-button" onClick={makeSecret} disabled={busy}
                    title="Make it a secret" aria-label={`Make ${row.name} a secret`}><Lock size={13} /></button>
          )}
          <button type="button" className="icon-button is-danger" onClick={remove} disabled={busy}
                  title="Delete" aria-label={`Delete ${row.name}`}><Trash2 size={13} /></button>
        </div>
      )}
    </li>
  );
}

/* ─── Task environment ────────────────────────────────────── */

/** What tasks and services inherit from RunRail's own environment: all of
 *  it, or only what a program needs to start plus the names listed here. */
function TaskEnvironmentGroup({ settings, now, onSaved }: GroupProps) {
  const clean = settings.get('clean_task_env');
  const pass = settings.get('task_env_pass_through');
  const savedClean = valueOf(settings, 'clean_task_env') ?? false;
  const savedPass = valueOf(settings, 'task_env_pass_through') ?? [];
  const [on, setOn] = useState(savedClean);
  const [text, setText] = useState(savedPass.join(' '));
  useEffect(() => { setOn(savedClean); }, [savedClean]);
  useEffect(() => { setText(savedPass.join(' ')); }, [pass?.value]);
  const { save, saving, error } = useGroupSave(onSaved);
  if (!clean || !pass) return null;
  const names = parseNames(text);
  const dirty = on !== savedClean || !sameValue(names, savedPass);
  return (
    <section className="settings-section settings-group settings-group--wide" aria-label="Task environment">
      <SectionHead icon={<PackageOpen size={15} />} title="Task environment">
        What tasks and services inherit from the environment RunRail itself was started in, besides your variables and secrets.
      </SectionHead>
      <div className="form-stack">
        <SettingField setting={clean} now={now}>
          <div className="settings-toggle-row">
            <span className="settings-hint">
              {on ? 'On: only PATH, home, temp and locale are passed on, plus the names below'
                  : 'Off: tasks inherit everything in RunRail\'s own environment'}
            </span>
            <Toggle id="setting-clean-task-env" label={clean.title} checked={on} disabled={clean.locked} onChange={setOn} />
          </div>
        </SettingField>
        <SettingField setting={pass} now={now} htmlFor="setting-pass-through">
          <input id="setting-pass-through" type="text" value={text} disabled={pass.locked} spellCheck={false} autoComplete="off"
                 placeholder="HTTPS_PROXY SSL_CERT_FILE" onChange={e => setText(e.target.value)} />
        </SettingField>
      </div>
      <GroupFooter error={error} dirty={dirty}>
        <Button onClick={() => save(unlocked(settings, { clean_task_env: on, task_env_pass_through: names }))}
                disabled={!dirty || saving}>{saving ? 'Saving…' : 'Save'}</Button>
      </GroupFooter>
    </section>
  );
}

/* ─── Access ──────────────────────────────────────────────── */

function AccessSection() {
  const { toast } = useToast();
  const now = useNow(true, 60_000);
  const status = useAuth();
  const [data, setData] = useState<TokensResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [fresh, setFresh] = useState<NewToken | null>(null);
  const full = status?.scope === 'full';

  const load = useCallback(() => {
    void api<TokensResponse>('/access/tokens').then(next => { setData(next); setLoadError(null); })
      .catch(error => setLoadError(reasonOf(error, 'Could not load tokens')));
  }, []);
  useEffect(() => { if (full) load(); }, [full, load]);

  const signOut = () => {
    void post('/auth/sign-out', {}).then(() => window.location.assign('/'))
      .catch(error => toast(reasonOf(error, 'Could not sign out'), 'error'));
  };
  const revoke = (token: AccessToken) => {
    if (!confirm(`Revoke "${token.name}"? Whatever uses it stops working straight away.`)) return;
    void send<void>(`/access/tokens/${token.id}`, 'DELETE')
      .then(() => { if (fresh?.id === token.id) setFresh(null); toast(`${token.name} revoked`); load(); })
      .catch(error => toast(reasonOf(error, 'Could not revoke'), 'error'));
  };
  const notice = status ? exposureNotice(status) : null;

  return (
    <section className="settings-section settings-section--wide settings-access" aria-label="Access">
      <SectionHead icon={<ShieldCheck size={15} />} title="Access">
        Who can open this RunRail. You sign in with a link; a script, a shared screen or a colleague gets a token of their own.
      </SectionHead>
      {notice && <div className="callout callout--warning" role="alert">{notice}</div>}
      {status?.signed_in && status.sign_in_required && (
        <p className="access-you">
          <span>Signed in as <b>{status.name}</b>, with {scopeLabel(status.scope)} access.</span>
          <Button variant="ghost" size="sm" onClick={signOut}><LogOut size={13} /> Sign out</Button>
        </p>
      )}
      {status && !full && status.sign_in_required && (
        <p className="vars-empty">Tokens are made and revoked with full access.</p>
      )}
      {loadError && <p className="settings-error" role="alert">{loadError}</p>}
      {full && data && (
        <>
          <AddToken taken={data.tokens.map(t => t.name)} onCreated={created => { setFresh(created); load(); }} />
          {fresh && <FreshToken token={fresh} onDone={() => setFresh(null)} />}
          {data.tokens.length === 0 ? (
            <p className="vars-empty">No tokens yet. Make one for a script that starts runs, or a read-only one for a screen on the wall.</p>
          ) : (
            <ul className="vars-list" aria-label="Tokens">
              {data.tokens.map(token => (
                <li key={token.id} className={clsx('vars-item access-item', token.expired && 'has-problem')}>
                  <div className="vars-item-name">
                    <b className="access-name">{token.name}</b>
                    <span className="vars-badge">{scopeLabel(token.scope)}</span>
                  </div>
                  <div className="access-facts">
                    <span title="The last four characters of the token"><code>…{token.hint}</code></span>
                    <span>made {timeAgo(token.created_at, now)}</span>
                    <span>{token.last_used_at ? `last used ${timeAgo(token.last_used_at, now)}` : 'never used'}</span>
                    <span>{expiryLine(token, now)}</span>
                  </div>
                  <div className="vars-item-actions">
                    <button type="button" className="icon-button is-danger" onClick={() => revoke(token)}
                            title="Revoke" aria-label={`Revoke ${token.name}`}><Trash2 size={13} /></button>
                  </div>
                </li>
              ))}
            </ul>
          )}
          <div className="vars-foot">
            <p className="vars-foot-line">
              <Lock size={12} /> A token is shown once, when it is made. RunRail keeps only a fingerprint of it, so a lost one is replaced, not recovered.
            </p>
            <p className="vars-foot-line">
              {data.from_environment
                ? <>Your own sign-in token comes from <code>RUNRAIL_TOKEN</code>. Change it there to sign every browser out.</>
                : <>Your own link: <code>runrail token</code> prints it again, and <code>runrail token --reset</code> makes a new one and signs every browser out.</>}
            </p>
            <p className="vars-foot-line">
              Scripts send a token as <code>Authorization: Bearer &lt;token&gt;</code>.
            </p>
          </div>
        </>
      )}
    </section>
  );
}

function AddToken({ taken, onCreated }: { taken: string[]; onCreated: (token: NewToken) => void }) {
  const [name, setName] = useState('');
  const [scope, setScope] = useState<Scope>('read');
  const [expiry, setExpiry] = useState(1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const problem = tokenNameProblem(name, taken);
  const ready = name.trim() !== '' && !problem && !busy;
  const submit = async (e: { preventDefault: () => void }) => {
    e.preventDefault();
    if (!ready) return;
    setBusy(true); setError(null);
    try {
      onCreated(await send<NewToken>('/access/tokens', 'POST',
        { name: name.trim(), scope, expires_in_days: EXPIRY_CHOICES[expiry].days }));
      setName('');
    } catch (caught) { setError(reasonOf(caught, 'Could not make the token')); }
    finally { setBusy(false); }
  };
  return (
    <form className="vars-add access-add" onSubmit={submit} aria-label="Make a token">
      <label className="field"><span>Name</span>
        <input value={name} placeholder="Deploy script" autoComplete="off" onChange={e => setName(e.target.value)} />
      </label>
      <label className="field"><span>Access</span>
        <select value={scope} onChange={e => setScope(e.target.value as Scope)}>
          {SCOPES.map(s => <option key={s.scope} value={s.scope}>{s.label}</option>)}
        </select>
      </label>
      <label className="field"><span>Expires</span>
        <select value={expiry} onChange={e => setExpiry(Number(e.target.value))}>
          {EXPIRY_CHOICES.map((choice, index) => <option key={choice.label} value={index}>{choice.label}</option>)}
        </select>
      </label>
      <Button type="submit" disabled={!ready}><Plus size={13} /> {busy ? 'Making…' : 'Make token'}</Button>
      <p className="access-scope-note">{SCOPES.find(s => s.scope === scope)?.does}</p>
      {(error || problem) && <p className="settings-error vars-add-error" role="alert">{error ?? problem}</p>}
    </form>
  );
}

/** The one time a token's value is on screen. */
function FreshToken({ token, onDone }: { token: NewToken; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    void navigator.clipboard?.writeText(token.token).then(() => setCopied(true)).catch(() => setCopied(false));
  };
  return (
    <div className="callout access-fresh" role="status">
      <p><b>{token.name}</b> is ready. Copy the token now: it is not shown again.</p>
      <div className="access-fresh-row">
        <code>{token.token}</code>
        <Button size="sm" onClick={copy}>{copied ? <><Check size={13} /> Copied</> : <><Copy size={13} /> Copy</>}</Button>
        <Button variant="ghost" size="sm" onClick={onDone}>Done</Button>
      </div>
    </div>
  );
}

/* ─── Change log ──────────────────────────────────────────── */

/* Who changed what. The newest entries, filters to narrow them, and how long
   entries are kept. Nothing here edits an entry: there is no way to. */
function ChangeLogSection({ settings, now, onSaved }: {
  settings: SettingsMap | null; now: number; onSaved: (response: SettingsResponse) => void;
}) {
  const [filters, setFilters] = useState<ChangeFilters>(NO_FILTERS);
  // The name is typed; the list follows a moment after the last key.
  const [applied, setApplied] = useState<ChangeFilters>(NO_FILTERS);
  useEffect(() => {
    const timer = window.setTimeout(() => setApplied(filters), PREVIEW_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [filters]);
  const path = useCallback((before: number | null) => changeLogPath(applied, before), [applied]);
  const { entries, page, error, busy, more, paged, reload } = useChangePages(path);
  // A setting saved or a workflow edited adds an entry; show it, unless
  // someone is reading further down the list.
  useLiveEvents(['system_updated', 'workflow_updated'], () => { if (!paged) reload(); });
  const set = (key: keyof ChangeFilters) => (e: ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setFilters(current => ({ ...current, [key]: e.target.value }));

  return (
    <section className="settings-section settings-section--wide settings-changes" aria-label="Change log">
      <SectionHead icon={<History size={15} />} title="Change log">
        Who changed what, and what it was before. Entries are added as changes happen and cannot be edited.
      </SectionHead>
      <form className="vars-add change-filters" aria-label="Filter the change log" onSubmit={e => e.preventDefault()}>
        <label className="field"><span>Kind</span>
          <select value={filters.kind} onChange={set('kind')}>
            <option value="">Everything</option>
            {(page?.kinds ?? []).map(kind => <option key={kind} value={kind}>{kindLabel(kind)}</option>)}
          </select>
        </label>
        <label className="field"><span>Who</span>
          <select value={filters.who} onChange={set('who')}>
            <option value="">Anyone</option>
            {(page?.people ?? []).map(who => <option key={who} value={who}>{who}</option>)}
          </select>
        </label>
        <label className="field"><span>Name</span>
          <input value={filters.name} placeholder="A workflow, a variable…" autoComplete="off" onChange={set('name')} />
        </label>
        <label className="field"><span>From</span>
          <input type="date" value={filters.from} max={filters.to || undefined} onChange={set('from')} />
        </label>
        <label className="field"><span>To</span>
          <input type="date" value={filters.to} min={filters.from || undefined} onChange={set('to')} />
        </label>
        <Button variant="ghost" disabled={!filtering(filters)} onClick={() => setFilters(NO_FILTERS)}>Clear</Button>
      </form>
      {error && <p className="settings-error" role="alert">{error}</p>}
      {entries && entries.length === 0 && (
        <p className="vars-empty">{filtering(applied) ? 'Nothing matches these filters.' : 'Nothing has been changed yet.'}</p>
      )}
      {entries && entries.length > 0 && <ChangeList entries={entries} label="Changes" />}
      {more && <div className="change-more"><Button variant="ghost" size="sm" onClick={more} disabled={busy}>Show older</Button></div>}
      {settings && <ChangeLogKeep settings={settings} now={now} onSaved={onSaved} />}
      <div className="vars-foot">
        <p className="vars-foot-line">
          <Lock size={12} /> Values of variables and secrets, environment values and tokens are never written here, and a webhook is kept as its host only.
        </p>
        <p className="vars-foot-line">
          Changes made with the <code>runrail</code> command are recorded under the account that ran it.
        </p>
      </div>
    </section>
  );
}

/** How long entries are kept: a setting like any other, saved on its own. */
function ChangeLogKeep({ settings, now, onSaved }: GroupProps) {
  const setting = settings.get('change_log_days');
  const saved = valueOf(settings, 'change_log_days') ?? null;
  const [days, setDays] = useState<number | null>(saved);
  useEffect(() => setDays(saved), [saved]);
  const { save, saving, error } = useGroupSave(onSaved);
  if (!setting) return null;
  const options: { days: number | null; label: string }[] = [...CHANGE_LOG_PRESETS];
  // A figure set some other way (the API, the environment) is still a choice.
  if (saved != null && !options.some(option => option.days === saved)) options.push({ days: saved, label: `${saved} days` });
  options.sort((a, b) => (a.days ?? 0) - (b.days ?? 0));
  options.push({ days: null, label: 'Forever' });
  const dirty = days !== saved;
  const submit = () => {
    const shorter = days != null && (saved == null || days < saved);
    if (shorter && !confirm(`Entries older than ${days} days are deleted now, and every six hours after. Continue?`)) return;
    void save({ change_log_days: days });
  };
  return (
    <div className="change-keep">
      <SettingField setting={setting} now={now}>
        <div className="segmented" role="radiogroup" aria-label={setting.title}>
          {options.map(option => (
            <label key={String(option.days)} className={clsx('segmented-option', days === option.days && 'is-on')}>
              <input type="radio" name="change-log-days" checked={days === option.days} disabled={setting.locked}
                     onChange={() => setDays(option.days)} />
              {option.label}
            </label>
          ))}
        </div>
      </SettingField>
      <GroupFooter error={error} dirty={dirty}>
        <Button onClick={submit} disabled={!dirty || saving || setting.locked}>{saving ? 'Saving…' : 'Save'}</Button>
      </GroupFooter>
    </div>
  );
}

/* ─── Backup & restore ────────────────────────────────────── */

function BackupSection({ home }: { home: string | null }) {
  const { toast } = useToast();
  const [withKey, setWithKey] = useState(false);
  const [points, setPoints] = useState<{ points: RestorePoint[]; directory: string } | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<BackupPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [summary, setSummary] = useState<RestoreSummary | null>(null);
  const [busy, setBusy] = useState<'preview' | 'restore' | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    void api<{ points: RestorePoint[]; directory: string }>('/system/restore-points').then(setPoints).catch(() => {});
  }, []);

  const inspect = async (chosen: File | null) => {
    setFile(chosen); setPreview(null); setPreviewError(null); setSummary(null);
    if (!chosen) return;
    setBusy('preview');
    try { setPreview(await uploadZip<BackupPreview>('/system/restore/preview', chosen)); }
    catch (error) { setPreviewError(reasonOf(error, 'Could not read the backup')); }
    finally { setBusy(null); }
  };
  const pick = (e: ChangeEvent<HTMLInputElement>) => void inspect(e.target.files?.[0] ?? null);
  const drop = (e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault(); setDragging(false);
    if (busy == null) void inspect(e.dataTransfer.files?.[0] ?? null);
  };
  const restore = async () => {
    if (!file || !preview) return;
    if (!confirm('Restore the configuration from this backup? Workflows, services, projects and environments in it are created or updated; nothing is deleted.')) return;
    setBusy('restore');
    try {
      const result = await uploadZip<{ summary: RestoreSummary }>('/system/restore', file);
      setSummary(result.summary);
      toast('Configuration restored');
    } catch (error) { toast(reasonOf(error, 'Could not restore'), 'error'); }
    finally { setBusy(null); }
  };
  const reset = () => {
    setFile(null); setPreview(null); setPreviewError(null); setSummary(null);
    if (fileInput.current) fileInput.current.value = '';
  };

  const counts = preview?.manifest.counts ?? {};
  const figure = (key: 'workflows' | 'services' | 'projects' | 'environments') =>
    counts[key] ?? preview?.configuration[key] ?? 0;
  return (
    <section className="settings-section settings-section--wide settings-backup" aria-label="Backup and restore">
      <SectionHead icon={<Archive size={15} />} title="Backup & restore" tone="success">
        Take your configuration and run history with you, and bring them back.
      </SectionHead>
      <div className="backup-layout">
        <div className="backup-card">
          <span className="backup-card-icon"><FileArchive size={20} /></span>
          <div className="backup-card-body">
            <strong>Download a backup</strong>
            <ul className="backup-contents">
              <li><Check size={12} /><span>Workflows, services, projects and environments</span></li>
              <li><Check size={12} /><span>A consistent snapshot of the database, secrets encrypted</span></li>
              <li className="is-out"><Minus size={12} /><span>Logs and artifacts — copy {home ? <PathChip path={home} what="home folder" /> : 'the home folder'} for those</span></li>
            </ul>
            <label className="backup-key-option">
              <input type="checkbox" checked={withKey} onChange={e => setWithKey(e.target.checked)} />
              <span>
                <strong>Include the secrets key</strong>
                <small>{withKey
                  ? 'Anyone with this file can read your secrets. Keep it like a password.'
                  : 'Without it, the secrets in this backup open only here.'}</small>
              </span>
            </label>
            <a className="btn btn-primary btn-md" href={withKey ? '/api/system/backup?include_key=true' : '/api/system/backup'} download>
              <Download size={14} /> Download backup
            </a>
          </div>
        </div>

        <div className="restore-pane">
          {!preview ? (
            <label htmlFor="restore-file"
                   className={clsx('dropzone', dragging && 'is-dragging', busy === 'preview' && 'is-busy')}
                   onDragOver={e => { e.preventDefault(); setDragging(true); }}
                   onDragLeave={() => setDragging(false)} onDrop={drop}>
              <Upload size={18} />
              <strong>{busy === 'preview' ? 'Reading the backup…' : 'Restore from a backup'}</strong>
              <span>Drop a zip here, or click to choose one. It is inspected before anything is applied.</span>
              <input id="restore-file" ref={fileInput} type="file" accept=".zip,application/zip" onChange={pick}
                     disabled={busy != null} />
            </label>
          ) : (
            <div className="restore-manifest">
              <div className="restore-manifest-head">
                <FileArchive size={16} />
                <div>
                  <strong>{file?.name ?? 'Backup'}</strong>
                  <span>Made {preview.manifest.created_at ? formatDate(preview.manifest.created_at) : 'at an unknown time'} by RunRail {preview.manifest.runrail_version ?? '?'}</span>
                </div>
              </div>
              <div className="restore-figures">
                <div><b>{figure('workflows')}</b><span>workflows</span></div>
                <div><b>{figure('services')}</b><span>services</span></div>
                <div><b>{figure('projects')}</b><span>projects</span></div>
                <div><b>{figure('environments')}</b><span>environments</span></div>
                {counts.runs != null && <div><b>{counts.runs.toLocaleString('en-US')}</b><span>runs</span></div>}
              </div>
              <p className="settings-hint">
                {preview.includes_database ? 'Includes a database snapshot.' : 'Configuration only — no database inside.'}
                {(counts.secrets ?? 0) > 0 && (preview.includes_secrets_key
                  ? ` ${counts.secrets} secret${counts.secrets === 1 ? '' : 's'}, with the key to open them.`
                  : ` ${counts.secrets} secret${counts.secrets === 1 ? '' : 's'}, without the key: they come back with the database only where they were made.`)}
              </p>
              {!summary ? (
                <div className="settings-inline-actions">
                  <Button onClick={restore} disabled={busy != null}><Upload size={13} /> {busy === 'restore' ? 'Restoring…' : 'Restore configuration'}</Button>
                  <Button variant="ghost" onClick={reset} disabled={busy != null}>Choose another</Button>
                </div>
              ) : (
                <div className="restore-summary" role="status">
                  <strong><ShieldCheck size={13} /> Restored: {restoreSummaryLine(summary)}</strong>
                  {Object.entries(summary).filter(([, names]) => names.length > 0).map(([bucket, names]) => (
                    bucket === 'missing'
                      ? names.map(line => <div key={line} className="restore-missing">{line}</div>)
                      : <div key={bucket} className="muted">{bucket}: {names.join(', ')}</div>
                  ))}
                  <div><Button variant="ghost" size="sm" onClick={reset}>Done</Button></div>
                </div>
              )}
            </div>
          )}
          {previewError && <p className="settings-error" role="alert">{previewError}</p>}
          <p className="settings-hint">
            Here only the configuration is applied, and nothing is deleted. Run history comes back offline, with RunRail stopped:
          </p>
          <pre className="settings-command"><code>runrail restore {file?.name ?? 'runrail-backup.zip'}</code></pre>
        </div>
      </div>

      <div className="restore-points">
        <span className="event-group-title">Automatic restore points</span>
        {points == null ? <p className="muted">Loading…</p> : points.points.length === 0 ? (
          <p className="settings-hint">None yet. RunRail takes one before every schema upgrade.</p>
        ) : (
          <ol className="restore-timeline">
            {points.points.map(p => (
              <li key={p.name}>
                <i />
                <span className="restore-point-name" title={p.name}>{p.name.replace(/^runrail-/, '').replace(/\.db$/, '')}</span>
                <span className="muted">{formatSize(p.size_bytes)} · {timeAgo(p.created_at)}</span>
              </li>
            ))}
          </ol>
        )}
        {points && <div className="restore-points-foot"><span className="settings-hint">Taken before every schema upgrade; the newest three are kept in</span> <PathChip path={points.directory} what="restore points folder" /></div>}
      </div>
    </section>
  );
}

/* ─── Appearance ──────────────────────────────────────────── */

function AppearanceSection() {
  const [theme, setTheme] = useState<string>(() => document.documentElement.dataset.theme ?? 'dark');
  const switchTheme = (t: string) => {
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem('runrail-theme', t); } catch { /* private window: this session only */ }
    setTheme(t);
  };
  return (
    <section className="settings-section settings-section--wide" aria-label="Appearance">
      <SectionHead icon={theme === 'dark' ? <Moon size={15} /> : <Sun size={15} />} title="Appearance">
        Saved in this browser.
      </SectionHead>
      <div className="theme-cards" role="radiogroup" aria-label="Theme">
        {(['dark', 'light'] as const).map(t => (
          <label key={t} className={clsx('theme-card', `theme-card--${t}`, theme === t && 'is-on')}>
            <input type="radio" name="theme" checked={theme === t} onChange={() => switchTheme(t)} />
            <span className="theme-preview" aria-hidden="true">
              <span className="theme-preview-side" />
              <span className="theme-preview-main"><i /><i /><i /></span>
            </span>
            <span className="theme-card-label">{t === 'dark' ? <><Moon size={12} /> Dark</> : <><Sun size={12} /> Light</>}</span>
          </label>
        ))}
      </div>
    </section>
  );
}

/* ─── Footer: the version and friends, quietly ───────────── */

function SettingsFooter({ status }: { status: SystemStatus }) {
  return (
    <footer className="settings-footer">
      <span>RunRail v{status.version}</span>
      <span>Python {status.python}</span>
      <span>{status.platform}</span>
      <span>API {window.location.origin}/api</span>
      <a href={GITHUB} target="_blank" rel="noreferrer">GitHub <ExternalLink size={11} /></a>
    </footer>
  );
}
