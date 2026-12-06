import { describe, expect, it } from 'vitest';
import {
  NO_FILTERS, changeLogPath, changeRows, changeSentence, changeWho, fieldLabel, filtering, hasBothSides,
  kindLabel, valueText,
} from './changeLog';

describe('changeSentence', () => {
  const entry = (action: string, kind: string, name: string | null = null, after: Record<string, unknown> | null = null) =>
    ({ action, kind, name, after });
  it('says what was done to what', () => {
    expect(changeSentence(entry('updated', 'workflow', 'nightly'))).toBe('updated workflow nightly');
    expect(changeSentence(entry('deleted', 'task', 'nightly / load'))).toBe('deleted task nightly / load');
    expect(changeSentence(entry('paused', 'workflow', 'nightly'))).toBe('paused workflow nightly');
  });
  it('has its own words for what is not a plain edit', () => {
    expect(changeSentence(entry('updated', 'settings', 'Settings'))).toBe('updated the settings');
    expect(changeSentence(entry('paused', 'system', 'RunRail'))).toBe('paused RunRail');
    expect(changeSentence(entry('token made', 'token', 'Office TV'))).toBe('made the token Office TV');
    expect(changeSentence(entry('approved', 'run', 'nightly #4 / publish'))).toBe('approved nightly #4 / publish');
    expect(changeSentence(entry('file applied', 'configuration', 'flows.yml'))).toBe('applied flows.yml');
    expect(changeSentence(entry('backup restored', 'database', 'backup.zip'))).toBe('restored the database from backup.zip');
  });
  it('says where a failed sign-in came from, and names nobody', () => {
    const failed = entry('sign-in failed', 'access', null, { address: '127.0.0.1' });
    expect(changeSentence(failed)).toBe('tried to sign in from 127.0.0.1 with a token that is not valid');
    const many = entry('sign-in failed', 'access', null, { address: '127.0.0.1', attempts: 10 });
    expect(changeSentence(many)).toBe('tried 10 wrong tokens from 127.0.0.1; more wrong ones from there wait a few minutes');
    expect(changeWho({ who: 'Not signed in', action: 'sign-in failed' })).toBe('Someone');
    expect(changeWho({ who: 'Owner', action: 'updated' })).toBe('Owner');
  });
});

describe('changeRows', () => {
  it('pairs each changed field with what it was', () => {
    expect(changeRows({ before: { command: 'python a.py', retries: 0 }, after: { command: 'python b.py', retries: 2 } }))
      .toEqual([
        { key: 'command', label: 'Command', before: 'python a.py', after: 'python b.py' },
        { key: 'retries', label: 'Retries', before: '0', after: '2' },
      ]);
  });
  it('keeps a field that was cleared or newly set', () => {
    expect(changeRows({ before: { schedule_cron: '0 6 * * *' }, after: { schedule_cron: null } }))
      .toEqual([{ key: 'schedule_cron', label: 'Schedule', before: '0 6 * * *', after: null }]);
  });
  it('lists one side for something created or deleted', () => {
    const created = { before: null, after: { name: 'load', enabled: true } };
    expect(hasBothSides(created)).toBe(false);
    expect(changeRows(created).map(row => row.after)).toEqual(['load', 'Yes']);
  });
});

describe('valueText', () => {
  it('reads values the way a person would write them', () => {
    expect(valueText(true)).toBe('Yes');
    expect(valueText(false)).toBe('No');
    expect(valueText(['a', 'b'])).toBe('a, b');
    // Where a variable is available arrives as words or a list of named places.
    expect(valueText(['project etl', 'workflow nightly'])).toBe('project etl, workflow nightly');
    expect(fieldLabel('available_to')).toBe('Available to');
    expect(fieldLabel('task_env_pass_through')).toBe('Pass through');
    expect(valueText({ REGION: '••••••', TOKEN: 'changed' })).toBe('REGION=••••••\nTOKEN=changed');
    expect(valueText([{ days: ['mon'], start: '09:00' }])).toBe('[{"days":["mon"],"start":"09:00"}]');
  });
  it('is null for nothing', () => {
    for (const nothing of [null, undefined, '', [], {}]) expect(valueText(nothing)).toBeNull();
  });
});

describe('labels', () => {
  it('names fields and kinds in plain words', () => {
    expect(fieldLabel('notify_webhook_url')).toBe('Webhook');
    expect(fieldLabel('script_path')).toBe('Script path');
    expect(kindLabel('workflow')).toBe('Workflows');
    expect(kindLabel('run')).toBe('Approvals');
  });
});

describe('changeLogPath', () => {
  it('asks for a page with nothing else by default', () => {
    expect(changeLogPath(NO_FILTERS)).toBe('/change-log?limit=25');
    expect(filtering(NO_FILTERS)).toBe(false);
  });
  it('sends the filters that are set, and the page to continue from', () => {
    const path = changeLogPath({ ...NO_FILTERS, kind: 'workflow', who: 'Owner', name: ' nightly ' }, 40);
    expect(path).toBe('/change-log?limit=25&kind=workflow&who=Owner&name=nightly&before=40');
    expect(filtering({ ...NO_FILTERS, name: 'x' })).toBe(true);
  });
  it('covers the whole of the last day', () => {
    const query = new URLSearchParams(changeLogPath({ ...NO_FILTERS, from: '2026-11-01', to: '2026-11-02' }).split('?')[1]);
    expect(new Date(query.get('since')!).getTime()).toBe(new Date(2026, 10, 1).getTime());
    expect(new Date(query.get('until')!).getTime()).toBe(new Date(2026, 10, 3).getTime());
  });
});
