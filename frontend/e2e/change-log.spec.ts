import { expect, test } from '@playwright/test';
import { addShellTask, createWorkflow, expectRunStatus, startRun } from './api';

/* The change log against the real server: an edit shows up in the workflow's
   History with the command as it was and as it is, the Settings page lists
   and filters the same entries, how long they are kept is a setting, and a
   run started by hand says who started it. */

test('a workflow\'s history shows a task\'s command before and after an edit', async ({ page, request }) => {
  const workflow = await createWorkflow(request, 'history');
  const task = await addShellTask(request, workflow.id, 'load', 'python old.py');
  const edit = await request.put(`/api/tasks/${task.id}`, {
    data: { name: 'load', task_type: 'shell', command: 'python new.py' },
  });
  expect(edit.ok(), await edit.text()).toBeTruthy();

  await page.goto(`/workflows/${workflow.id}`);
  const history = page.getByRole('region', { name: 'History' });
  const entry = history.getByRole('listitem').filter({ hasText: `updated task ${workflow.name} / load` });
  await expect(entry).toContainText('Owner');
  await entry.locator('summary').click();
  await expect(entry.getByLabel('Command before')).toHaveText('python old.py');
  await expect(entry.getByLabel('Command after')).toHaveText('python new.py');
  // The workflow's own beginning is there too, oldest last.
  await expect(history.getByRole('listitem').last()).toContainText(`created workflow ${workflow.name}`);
});

test('the change log on Settings lists changes and narrows them with filters', async ({ page, request }) => {
  const workflow = await createWorkflow(request, 'audited');
  const variable = await request.post('/api/variables', {
    data: { name: `E2E_${Date.now().toString(36).toUpperCase()}`, value: 'plain-value-for-e2e' },
  });
  expect(variable.ok(), await variable.text()).toBeTruthy();
  const { saved } = await variable.json();

  await page.goto('/settings');
  const log = page.getByRole('region', { name: 'Change log' });
  const changes = log.getByRole('list', { name: 'Changes' });
  await expect(changes).toContainText(`created variable ${saved.name}`);
  await expect(changes).toContainText(`created workflow ${workflow.name}`);
  // A variable's value is never part of an entry.
  await expect(log).not.toContainText('plain-value-for-e2e');

  await log.getByLabel('Kind').selectOption('variable');
  await expect(changes).not.toContainText(`created workflow ${workflow.name}`);
  await expect(changes).toContainText(`created variable ${saved.name}`);

  await log.getByLabel('Kind').selectOption('');
  await log.getByLabel('Name').fill(workflow.name);
  await expect(changes.getByRole('listitem')).toHaveCount(1);
  await log.getByLabel('Name').fill('nothing-is-called-this');
  await expect(log).toContainText('Nothing matches these filters.');
  await log.getByRole('button', { name: 'Clear' }).click();
  await expect(changes).toContainText(`created workflow ${workflow.name}`);
});

test('how long the change log is kept is a setting that survives a reload', async ({ page }) => {
  await page.goto('/settings');
  const log = page.getByRole('region', { name: 'Change log' });
  const keep = log.getByRole('radiogroup', { name: 'Keep the change log for' });
  await expect(keep.getByRole('radio', { name: '1 year' })).toBeChecked();
  await keep.getByText('3 years', { exact: true }).click();
  await log.getByRole('button', { name: 'Save' }).click();
  await expect(log.locator('.settings-provenance')).toContainText('saved');

  await page.reload();
  const again = page.getByRole('region', { name: 'Change log' });
  await expect(again.getByRole('radio', { name: '3 years' })).toBeChecked();
  // Saving it is itself a change, and on record.
  await expect(again.getByRole('list', { name: 'Changes' })).toContainText('Owner updated the settings');
});

test('a run started by hand says who started it', async ({ page, request }) => {
  const workflow = await createWorkflow(request, 'started-by');
  await addShellTask(request, workflow.id, 'only', 'echo ok');
  const runId = await startRun(request, workflow.id);
  await expectRunStatus(request, runId, 'success');

  await page.goto(`/runs/${runId}`);
  await expect(page.locator('.hero-eyebrow')).toContainText('manual by Owner');
  const facts = page.locator('.detail-aside .facts');
  await expect(facts.locator('div', { hasText: 'Started by' }).locator('dd')).toHaveText('Owner');
});
