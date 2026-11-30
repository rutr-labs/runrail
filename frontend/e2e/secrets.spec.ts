import { expect, test } from '@playwright/test';
import { addShellTask, createWorkflow, expectRunStatus, startRun, unique } from './api';

/* Secrets and where they go, against the real server: a new secret has to be
   placed before it can be saved, a run says which names it was started with,
   and a webhook address sitting in plain text moves into a secret in one
   click, leaving a reference behind. */

const variables = async (request: import('@playwright/test').APIRequestContext) =>
  (await request.get('/api/variables')).json() as Promise<{
    variables: { id: number; name: string; secret: boolean; referred_in: string[];
                 available_to: { everything: boolean; workflows: number[] } }[];
  }>;

test('a new secret is placed before it is saved, and a run shows it received it', async ({ page, request }) => {
  const workflow = await createWorkflow(request, 'placed');
  await addShellTask(request, workflow.id, 'only', 'echo started');
  const name = unique('PLACED').toUpperCase().replace(/-/g, '_');

  await page.goto('/settings');
  const section = page.getByRole('region', { name: 'Variables and secrets' });
  const form = section.getByRole('form', { name: 'Add a variable' });
  await form.getByRole('button', { name: 'Secret' }).click();
  await form.getByLabel('Name').fill(name);
  await form.getByLabel('Value', { exact: true }).fill('example-only-value');
  // Not handed to everything by default: a place has to be chosen first.
  await expect(form.getByText('Choose where this secret goes.')).toBeVisible();
  await expect(form.getByRole('button', { name: 'Add' })).toBeDisabled();
  await form.getByRole('button', { name: 'Chosen places' }).click();
  await form.locator('.event-chip', { hasText: workflow.name }).click();
  await form.getByRole('button', { name: 'Add' }).click();

  const row = section.locator('.vars-item', { hasText: name });
  await expect(row).toContainText(`Available to: workflow ${workflow.name}`);
  await expect(row).toContainText('Not received by anything yet');
  const saved = (await variables(request)).variables.find(v => v.name === name);
  expect(saved?.available_to).toMatchObject({ everything: false, workflows: [workflow.id] });

  const runId = await startRun(request, workflow.id);
  await expectRunStatus(request, runId, 'success');
  await page.goto(`/runs/${runId}`);
  const received = page.locator('.run-task-received');
  await expect(received).toContainText('Received');
  await expect(received.locator('code.is-secret', { hasText: name })).toBeVisible();
  await expect(page.locator('body')).not.toContainText('example-only-value');

  // Everything is one click away, and the row says when it was last received.
  await page.goto('/settings');
  const again = page.getByRole('region', { name: 'Variables and secrets' }).locator('.vars-item', { hasText: name });
  await expect(again).toContainText(`by run #${runId}`);
  await again.getByRole('button', { name: `Change where ${name} is available` }).click();
  await again.getByRole('button', { name: 'Everything' }).click();
  await again.getByRole('button', { name: 'Save' }).click();
  await expect(again).toContainText('Available to: Everything');
  await request.delete(`/api/variables/${saved!.id}`);
});

test('the default webhook moves to a secret in one click', async ({ page, request }) => {
  await page.goto('/settings');
  const group = page.getByRole('region', { name: 'Notifications' });
  const field = group.getByLabel('Default webhook');
  await field.fill('https://hooks.example.invalid/services/example');
  await expect(group.getByText('Anyone with this address can post to it.')).toBeVisible();
  await group.getByRole('button', { name: 'Move to a secret' }).click();
  await expect(field).toHaveValue(/^\{\{ secrets\.ALERTS_WEBHOOK(_\d+)? \}\}$/);
  await expect(group.getByRole('button', { name: 'Move to a secret' })).toHaveCount(0);

  // What is stored is the reference; the address is in the secret.
  const reference = await field.inputValue();
  await expect.poll(async () => {
    const settings = await (await request.get('/api/settings')).json();
    return settings.settings.find((s: { key: string }) => s.key === 'notify_webhook_url').value;
  }).toBe(reference);
  const name = reference.replace(/[{}\s]|secrets\./g, '');
  const secret = (await variables(request)).variables.find(v => v.name === name);
  expect(secret).toMatchObject({ secret: true, referred_in: ['the default webhook'] });
  expect(secret?.available_to.everything).toBe(false);

  await page.reload();
  const row = page.getByRole('region', { name: 'Variables and secrets' }).locator('.vars-item', { hasText: name });
  await expect(row).toContainText('Available to: Only where a value refers to it');
  await expect(row).toContainText('Referred to by the default webhook');

  // Leave the server as it was for the flows that follow.
  await request.put('/api/settings', { data: { notify_webhook_url: null } });
  await request.delete(`/api/variables/${secret!.id}`);
});

test('a service value that looks like a credential is offered a move', async ({ page, request }) => {
  await page.goto('/services');
  await page.getByRole('button', { name: 'New service' }).click();
  const form = page.locator('form.service-form');
  await form.getByText('More options').click();
  const env = form.locator('textarea[name="env_vars"]');
  await env.fill('MODE=production\nAPI_TOKEN=example-only-value');
  await expect(form.locator('.secret-offer')).toContainText('API_TOKEN looks like a credential.');
  await form.getByRole('button', { name: 'Move to a secret' }).click();
  await expect(env).toHaveValue(/^MODE=production\nAPI_TOKEN=\{\{ secrets\.API_TOKEN(_\d+)? \}\}$/);
  await expect(form.locator('.secret-offer')).toHaveCount(0);
  const made = (await variables(request)).variables.filter(v => /^API_TOKEN(_\d+)?$/.test(v.name));
  expect(made.length).toBeGreaterThan(0);
  for (const secret of made) await request.delete(`/api/variables/${secret.id}`);
});
