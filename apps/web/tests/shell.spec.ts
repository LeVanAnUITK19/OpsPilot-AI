import { randomUUID } from 'node:crypto';
import { expect, test, type Page } from '@playwright/test';

const adminPassword = process.env.OPSPILOT_TEST_ADMIN_PASSWORD;

async function signIn(
  page: Page,
  email = 'm1-admin@example.com',
  password = adminPassword,
) {
  if (!password)
    throw new Error(
      'OPSPILOT_TEST_ADMIN_PASSWORD is required for the disposable stack.',
    );
  await page.goto('/login');
  await page.getByRole('textbox', { name: 'Email', exact: true }).fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
}

test('desktop shows live checks and preserves the selected theme', async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await signIn(page);
  await expect(page.getByText('Operational', { exact: true })).toHaveCount(2);
  await page.screenshot({
    path: testInfo.outputPath('overview-dark.png'),
    fullPage: true,
  });

  await page.getByRole('button', { name: 'Switch to light theme' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.getByLabel('Display time zone').selectOption('UTC');
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await expect(page.getByLabel('Display time zone')).toHaveValue('UTC');
});

test('mobile navigation supports keyboard focus and stays within the viewport', async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await signIn(page);
  await page.keyboard.press('Tab');
  await expect(
    page.getByRole('link', { name: 'Skip to content' }),
  ).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('main')).toBeFocused();

  const menu = page.getByRole('button', { name: 'Open navigation' });
  await menu.focus();
  await page.keyboard.press('Enter');
  const drawer = page.getByRole('dialog', { name: 'Navigation' });
  await expect(drawer).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(drawer).toBeHidden();
  await expect(menu).toBeFocused();

  await page.keyboard.press('Enter');
  await drawer.getByRole('link', { name: 'System status' }).click();
  await expect(drawer).toBeHidden();
  await expect(
    page.getByRole('region', { name: 'System status' }),
  ).toBeFocused();
  await expect(page.getByRole('link', { name: 'Skip to content' })).toHaveCSS(
    'opacity',
    '0',
  );
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    360,
  );
  await expect(page.getByText('Operational', { exact: true })).toHaveCount(2);
  await page.screenshot({
    path: testInfo.outputPath('overview-mobile.png'),
    fullPage: true,
  });
});

test('an admin can create scope and grant a viewer access to just that environment', async ({
  page,
}, testInfo) => {
  const fixture = randomUUID().slice(0, 8);
  const projectName = `Browser Project ${fixture}`;
  const environmentName = `Browser Sandbox ${fixture}`;
  const email = `browser-${fixture}@example.com`;
  const password = randomUUID();

  await signIn(page);
  await page.getByRole('link', { name: 'Projects', exact: true }).click();
  await page.getByLabel('Project name', { exact: true }).fill(projectName);
  await page
    .getByRole('button', { name: 'Create project', exact: true })
    .click();
  await expect(
    page.getByRole('button', { name: projectName, exact: true }),
  ).toHaveAttribute('aria-pressed', 'true');
  await page
    .getByLabel('Environment name', { exact: true })
    .fill(environmentName);
  await page
    .getByRole('button', { name: 'Create environment', exact: true })
    .click();
  await expect(
    page.getByRole('button', { name: `${environmentName} SANDBOX` }),
  ).toHaveAttribute('aria-pressed', 'true');

  await page.getByRole('link', { name: 'Members & access' }).click();
  await page.getByLabel('New member email').fill(email);
  await page.getByLabel('Temporary password').fill(password);
  await page
    .getByRole('button', { name: 'Create member', exact: true })
    .click();
  await expect(
    page
      .getByRole('combobox', { name: 'Member', exact: true })
      .locator('option:checked'),
  ).toHaveText(email);
  await page.getByRole('button', { name: 'Grant access' }).click();
  await expect(page.getByText('Explicit access granted.')).toBeVisible();
  await page.getByRole('button', { name: 'Sign out', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();

  await signIn(page, email, password);
  const environment = page.getByRole('combobox', {
    name: 'Environment',
    exact: true,
  });
  await expect(environment.locator('option')).toHaveText([
    `${environmentName} · SANDBOX`,
  ]);
  await expect(
    page.getByRole('link', { name: 'Members & access' }),
  ).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath('overview-viewer.png') });
  await page.goto('/settings/team');
  await expect(
    page.getByText('Administrator access is required.'),
  ).toBeVisible();
  await page.getByRole('link', { name: 'Integrations', exact: true }).click();
  await expect(
    page.getByText('No integrations are configured in this environment.'),
  ).toBeVisible();
  await expect(page.getByRole('link', { name: 'Add integration' })).toHaveCount(
    0,
  );
});

test('an incident can be investigated and closed, and ChatOps answers within its environment', async ({
  page,
}, testInfo) => {
  test.setTimeout(60_000);
  const suffix = randomUUID().slice(0, 8);
  const project = 'Incident Project ' + suffix;
  const environment = 'Incident Sandbox ' + suffix;
  const title = 'Synthetic incident ' + suffix;
  await signIn(page);
  await page.getByRole('link', { name: 'Projects', exact: true }).click();
  await page.getByLabel('Project name', { exact: true }).fill(project);
  await page
    .getByRole('button', { name: 'Create project', exact: true })
    .click();
  await expect(
    page.getByRole('button', { name: project, exact: true }),
  ).toHaveAttribute('aria-pressed', 'true');
  await page.getByLabel('Environment name', { exact: true }).fill(environment);
  await page
    .getByRole('button', { name: 'Create environment', exact: true })
    .click();
  await expect(
    page.getByRole('button', { name: environment + ' SANDBOX' }),
  ).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('link', { name: 'Incidents', exact: true }).click();
  await page.getByRole('button', { name: 'New incident' }).click();
  await page.getByLabel('Title', { exact: true }).fill(title);
  await page.getByRole('button', { name: 'Create incident' }).click();
  await expect(page.getByRole('heading', { name: title })).toBeVisible();
  await expect(
    page.getByText('Incident opened', { exact: false }),
  ).toBeVisible();
  await page.getByRole('link', { name: 'Overview', exact: true }).click();
  await expect(page.getByRole('link', { name: title })).toBeVisible();
  await expect(page.getByText('1 active', { exact: false })).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath('incident-dashboard.png'),
    fullPage: true,
  });
  await page.getByRole('link', { name: title }).click();
  await page.getByRole('button', { name: 'Start investigation' }).click();
  await page.getByRole('button', { name: 'Queue investigation' }).click();
  await expect(
    page.getByRole('heading', { name: 'Root cause assessment' }),
  ).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText('INCONCLUSIVE', { exact: true })).toBeVisible();
  await expect(page.getByText('No evidence recorded.')).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath('investigation-inconclusive.png'),
    fullPage: true,
  });
  await page.getByRole('link', { name: 'View incident', exact: true }).click();
  await page
    .getByRole('button', { name: 'Close incident', exact: true })
    .click();
  await page
    .getByLabel('Reason', { exact: true })
    .fill('Isolated UI verification');
  await page.getByRole('button', { name: 'Confirm close' }).click();
  await expect(
    page.getByText('Incident closed', { exact: false }),
  ).toBeVisible();
  await expect(page.getByRole('button', { name: 'Edit incident' })).toHaveCount(
    0,
  );
  await page.screenshot({
    path: testInfo.outputPath('incident-timeline.png'),
    fullPage: true,
  });
  await page.getByRole('link', { name: 'View incident report' }).click();
  await expect(
    page.getByRole('heading', { name: 'Incident report' }),
  ).toBeVisible();
  await expect(page.getByText('# ' + title, { exact: false })).toBeVisible();
  const report = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download JSON' }).click();
  expect((await report).suggestedFilename()).toMatch(/^incident-.*\.json$/);
  await page.getByRole('link', { name: 'Approvals', exact: true }).click();
  await expect(page.getByText('No proposals match this scope.')).toBeVisible();
  await page.getByRole('link', { name: 'Configure sandbox policy' }).click();
  await expect(
    page.getByRole('heading', { name: 'Sandbox remediation policy' }),
  ).toBeVisible();
  await page.getByRole('link', { name: 'Audit', exact: true }).click();
  await expect(
    page.getByText('CLOSE_INCIDENT · OK', { exact: true }),
  ).toBeVisible();
  await page.getByRole('link', { name: 'ChatOps', exact: true }).click();
  await page
    .getByLabel('Conversation title')
    .fill('Agent browser chat ' + suffix);
  await page.getByRole('button', { name: 'New conversation' }).click();
  await page
    .getByLabel('Question', { exact: true })
    .fill('What could explain the incident?');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect(
    page.getByText('The available telemetry does not establish a root cause.', {
      exact: true,
    }),
  ).toBeVisible({ timeout: 15_000 });
  await page.screenshot({
    path: testInfo.outputPath('chatops.png'),
    fullPage: true,
  });
  await page
    .getByRole('link', { name: 'Cache analytics', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { name: 'Cache analytics' }),
  ).toBeVisible();
  await expect(
    page.getByText('Cache analytics is disabled for this deployment.'),
  ).toBeVisible();
  await page.getByLabel('Layer').selectOption('CDN');
  await expect(
    page.getByText('Other cache statuses are separate.', { exact: false }),
  ).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath('cache-analytics-disabled.png'),
    fullPage: true,
  });
  await page
    .getByRole('link', { name: 'Performance Lab', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { name: 'Performance Lab' }),
  ).toBeVisible();
  await expect(page.getByRole('alert')).toContainText(
    'Performance Lab is disabled',
  );
  await page
    .getByRole('link', { name: 'Scaling evaluation', exact: true })
    .click();
  await expect(
    page.getByText('No aligned HPA samples for this window.'),
  ).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath('scaling-unavailable.png'),
    fullPage: true,
  });
  await page
    .getByRole('link', { name: 'Security Center', exact: true })
    .click();
  await expect(page.getByRole('alert')).toContainText(
    'Security Center is disabled',
  );
  await page.getByRole('link', { name: 'Runbooks', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Runbooks are disabled');
});
