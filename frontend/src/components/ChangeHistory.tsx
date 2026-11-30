import { useCallback, useEffect, useState } from 'react';
import clsx from 'clsx';
import { ChevronDown, Terminal } from 'lucide-react';
import { api } from '../api';
import { useCan } from '../auth';
import {
  changeRows, changeSentence, changeWho, hasBothSides, type Change, type ChangePage,
} from '../changeLog';
import { formatDate, timeAgo } from '../format';
import { useNow } from '../hooks';
import { Button } from './ui';

/* ─── Change log entries ───────────────────────────────────
   One line per change: who, what they did, and when. A change that carries
   detail opens to show each field as it was and as it is now. Used by the
   Change log on the Settings page and by a workflow's History. */

function Detail({ entry }: { entry: Change }) {
  const rows = changeRows(entry);
  const both = hasBothSides(entry);
  return (
    <dl className={clsx('change-fields', both && 'is-compared')}>
      {rows.map(row => (
        <div key={row.key}>
          <dt>{row.label}</dt>
          {both ? (
            <>
              <dd className="change-was" aria-label={`${row.label} before`}>{row.before ?? <em>empty</em>}</dd>
              <dd className="change-now" aria-label={`${row.label} after`}>{row.after ?? <em>empty</em>}</dd>
            </>
          ) : <dd>{row.before ?? row.after}</dd>}
        </div>
      ))}
    </dl>
  );
}

export function ChangeList({ entries, label }: { entries: Change[]; label: string }) {
  const now = useNow(true, 60_000);
  return (
    <ul className="change-list" aria-label={label}>
      {entries.map(entry => {
        const detailed = changeRows(entry).length > 0;
        const line = (
          <>
            <span className="change-line"><b>{changeWho(entry)}</b> {changeSentence(entry)}</span>
            {entry.source === 'cli' && (
              <span className="vars-badge change-source" title="Made with the runrail command, by this account on the machine">
                <Terminal size={10} /> command line
              </span>
            )}
            <time dateTime={entry.at} title={formatDate(entry.at)}>{timeAgo(entry.at, now)}</time>
          </>
        );
        return (
          <li key={entry.id} className="change-item">
            {detailed ? (
              <details>
                <summary>{line}<ChevronDown size={13} className="change-chevron" aria-hidden="true" /></summary>
                <Detail entry={entry} />
              </details>
            ) : <div className="change-plain">{line}</div>}
          </li>
        );
      })}
    </ul>
  );
}

/** Pages of entries from one address, newest first, with "Show older". */
export function useChangePages(path: (before: number | null) => string, enabled = true) {
  const [entries, setEntries] = useState<Change[] | null>(null);
  const [page, setPage] = useState<ChangePage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback((before: number | null) => {
    setBusy(true);
    void api<ChangePage>(path(before))
      .then(next => {
        setPage(next); setError(null);
        setEntries(previous => before == null || previous == null ? next.entries : [...previous, ...next.entries]);
      })
      .catch(caught => setError(caught instanceof Error ? caught.message : 'Could not load the change log'))
      .finally(() => setBusy(false));
  }, [path]);
  useEffect(() => { if (enabled) load(null); }, [enabled, load]);
  const more = page?.next_before != null ? () => load(page.next_before) : null;
  // Whether "Show older" has been used: a reload would fold the list back up.
  const paged = entries != null && page != null && entries.length > page.entries.length;
  return { entries, page, error, busy, more, paged, reload: () => load(null) };
}

/** A workflow's History: changes to it and its tasks, and approvals on its
 *  runs. Reading it takes full access, so it is not there for anyone else. */
export function WorkflowHistory({ workflowId, version }: { workflowId: number; version?: unknown }) {
  const full = useCan()('full');
  // `version` changes when the page has just saved the workflow or a task,
  // which makes this a new address to load.
  const path = useCallback((before: number | null) =>
    `/workflows/${workflowId}/history?limit=10${before != null ? `&before=${before}` : ''}`, [workflowId, version]);
  const { entries, error, busy, more } = useChangePages(path, full);
  if (!full || (!entries?.length && !error)) return null;
  return (
    <section className="panel change-panel" aria-label="History">
      <div className="panel-head">
        <div><h2>History</h2><p>Who changed this workflow and its tasks, and what it was before</p></div>
      </div>
      {error && <p className="settings-error" role="alert">{error}</p>}
      {entries && <ChangeList entries={entries} label="Changes to this workflow" />}
      {more && <div className="change-more"><Button variant="ghost" size="sm" onClick={more} disabled={busy}>Show older</Button></div>}
    </section>
  );
}
