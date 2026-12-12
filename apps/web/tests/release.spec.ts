import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';

const fixture = process.env.OPSPILOT_RELEASE_STATE;
const evidence = process.env.OPSPILOT_RELEASE_OUTPUT;

async function signIn(page: Page, [email, password]: [string, string]) {
  await page.goto('/login');
  await page.getByRole('textbox', { name: 'Email', exact: true }).fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
}

test('release views show the recorded sandbox journey and isolate the other environment', async ({
  page,
  browser,
}) => {
  test.setTimeout(60_000);
  test.skip(!fixture || !evidence, 'Run the disposable release stack.');
  const state = JSON.parse(await readFile(fixture!, 'utf8')) as {
    env: string;
    other: string;
    incident: string;
    run: string;
    verification: string;
    proposer: [string, string];
    viewer: [string, string];
  };
  await page.setViewportSize({ width: 1440, height: 900 });
  await signIn(page, state.proposer);
  await page
    .getByRole('combobox', { name: 'Environment', exact: true })
    .selectOption(state.env);

  await page.goto('/incidents/' + state.incident);
  await expect(
    page.getByRole('heading', { name: 'SandboxReleaseAlert' }),
  ).toBeVisible();
  await expect(
    page.getByText('Incident opened', { exact: false }),
  ).toBeVisible();
  await expect(
    page.getByText('Incident closed', { exact: false }),
  ).toBeVisible();
  await page.screenshot({ path: join(evidence!, '01-incident-timeline.png') });

  await page.goto('/investigations/' + state.run);
  await expect(
    page.getByRole('heading', { name: 'Root cause assessment' }),
  ).toBeVisible();
  await expect(
    page.getByRole('heading', { name: 'Evidence', exact: true }),
  ).toBeVisible();
  await page.screenshot({ path: join(evidence!, '02-investigation.png') });

  await page.goto('/verifications/' + state.verification);
  await expect(
    page.getByRole('heading', { name: 'Recovery verification' }),
  ).toBeVisible();
  await expect(page.getByText('WORKLOAD_READINESS · PASSED')).toBeVisible();
  await page.screenshot({ path: join(evidence!, '03-verification.png') });

  await page.getByRole('link', { name: 'View incident', exact: true }).click();
  await page.getByRole('link', { name: 'View incident report' }).click();
  await expect(
    page.getByRole('heading', { name: 'Incident report' }),
  ).toBeVisible();
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download JSON' }).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe('incident-' + state.incident + '.json');
  await page.screenshot({ path: join(evidence!, '04-incident-report.png') });

  const mobile = await browser.newContext({
    viewport: { width: 360, height: 800 },
  });
  try {
    const viewer = await mobile.newPage();
    await signIn(viewer, state.viewer);
    const scopes = viewer.getByRole('combobox', {
      name: 'Environment',
      exact: true,
    });
    await expect(scopes.locator('option')).toHaveCount(1);
    await expect(scopes).toHaveValue(state.other);
    await viewer.goto('/incidents/' + state.incident);
    await expect(viewer.getByRole('alert')).toBeVisible();
    await expect(
      viewer.getByRole('heading', { name: 'SandboxReleaseAlert' }),
    ).toHaveCount(0);
    expect(
      await viewer.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(360);
    await viewer.getByRole('button', { name: 'Open navigation' }).focus();
    await viewer.keyboard.press('Enter');
    await expect(
      viewer.getByRole('dialog', { name: 'Navigation' }),
    ).toBeVisible();
    await viewer.keyboard.press('Escape');
    await expect(
      viewer.getByRole('button', { name: 'Open navigation' }),
    ).toBeFocused();
    await viewer.screenshot({
      path: join(evidence!, '05-mobile-isolation.png'),
    });
  } finally {
    await mobile.close();
  }
});
