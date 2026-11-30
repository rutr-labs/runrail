import { expect, test } from '@playwright/test';
import { addShellTask, createWorkflow } from './api';

/* The interface follows the token. A read token sees what there is and no
   button that would only be refused; a run token can start and pause but not
   edit; the owner sees everything. */

async function tokenFor(request: import('@playwright/test').APIRequestContext, scope: 'read' | 'run') {
  const response = await request.post('/api/access/tokens', {
    data: { name: `e2e-${scope}-${Date.now().toString(36)}`, scope, expires_in_days: 1 } });
  expect(response.ok(), await response.text()).toBeTruthy();
  return (await response.json()).token as string;
}

for (const scope of ['read', 'run'] as const) {
  test(`a ${scope} token is shown only what it can do`, async ({ browser, request }) => {
    const workflow = await createWorkflow(request, `scoped-${scope}`);
    await addShellTask(request, workflow.id, 'step', 'echo ok');
    const token = await tokenFor(request, scope);

    // A browser of its own, with no session: it signs in with the token's link.
    const context = await browser.newContext({ storageState: { cookies: [], origins: [] } });
    const page = await context.newPage();
    await page.goto(`/sign-in#token=${token}`);
    await expect(page.locator('.dock-access')).toHaveText(scope === 'read' ? 'Read only' : 'Run access');

    await page.goto(`/workflows/${workflow.id}`);
    const actions = page.locator('.detail-actions');
    await expect(page.getByRole('heading', { name: workflow.name })).toBeVisible();
    await expect(actions.getByRole('button', { name: 'Edit' })).toHaveCount(0);
    await expect(actions.getByRole('button', { name: 'Add task' })).toHaveCount(0);
    await expect(actions.getByTitle('Delete this workflow')).toHaveCount(0);
    await expect(actions.getByRole('button', { name: 'Run now' })).toHaveCount(scope === 'run' ? 1 : 0);

    await page.goto('/workflows');
    await expect(page.getByRole('button', { name: 'New workflow' })).toHaveCount(0);

    await page.goto('/settings');
    await expect(page.getByRole('region', { name: 'Access' })).toContainText(`with ${scope} access`);
    await expect(page.getByRole('region', { name: 'Variables and secrets' })).toHaveCount(0);
    await expect(page.getByRole('region', { name: 'Backup and restore' })).toHaveCount(0);
    await context.close();
  });
}

test('the owner still sees every action', async ({ page, request }) => {
  const workflow = await createWorkflow(request, 'owned');
  await page.goto(`/workflows/${workflow.id}`);
  const actions = page.locator('.detail-actions');
  await expect(actions.getByRole('button', { name: 'Run now' })).toBeVisible();
  await expect(actions.getByRole('button', { name: 'Edit' })).toBeVisible();
  await expect(page.locator('.dock-access')).toHaveCount(0);
});
