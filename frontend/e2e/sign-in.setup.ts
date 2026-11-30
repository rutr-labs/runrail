import { expect, test } from '@playwright/test';
import { SESSION_FILE } from '../playwright.config';

/* Signing in, the way a person does: nothing answers before it, the link
   signs the browser in, and the token is gone from the address bar. The
   session it leaves is what every other flow starts with. */

const token = process.env.RUNRAIL_E2E_TOKEN!;

test('the sign-in link signs this browser in and leaves no token behind', async ({ page, request }) => {
  expect((await request.get('/api/workflows')).status()).toBe(401);

  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();

  await page.goto(`/sign-in#token=${token}`);
  await expect(page.locator('.dock')).toBeVisible();
  expect(page.url()).not.toContain('token');
  expect(await page.evaluate(() => document.cookie)).toBe('');

  await page.goto('/settings');
  const access = page.getByRole('region', { name: 'Access' });
  await expect(access).toContainText('Signed in as Owner');

  await page.context().storageState({ path: SESSION_FILE });
});

test('a wrong token is refused on the sign-in page', async ({ page }) => {
  await page.goto('/');
  await page.getByLabel('Token').fill('rr_not-the-token');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('alert')).toContainText('not valid');
});
