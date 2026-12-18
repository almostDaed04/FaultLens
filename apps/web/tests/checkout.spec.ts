import { test, expect } from '@playwright/test';

for (const [name, signature, decision] of [
  ['Duplicate charge', 'duplicate_charge', 'approval'],
  ['Payment timeout', 'payment_timeout', 'rejection'],
  ['Schema mismatch', 'invalid_payment_response', 'approval'],
]) {
  test(name + ' through review', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (e) => errors.push(e.message));
    if (decision === 'rejection') await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/');
    const start = page.getByRole('link', { name: 'Open workspace', exact: true });
    await expect(start).toBeInViewport();
    await start.click();
    await expect(page.getByRole('button', { name: 'Trigger failure' })).toBeInViewport();
    await page.getByRole('button', { name: new RegExp(name) }).click();
    if (decision === 'rejection') await page.getByLabel('Investigate automatically').uncheck();
    await page.getByRole('button', { name: 'Trigger failure' }).click();
    await expect(page.getByText(new RegExp(signature)).first()).toBeVisible();
    if (decision === 'rejection')
      await page.getByRole('button', { name: 'Investigate', exact: true }).click();
    await expect(page.getByText('Required gate passed')).toHaveCount(3);
    await page.getByRole('tab', { name: 'Evidence' }).click();
    await expect(page.locator('.evidence-card').first()).toBeVisible();
    await page.getByRole('tab', { name: 'Trace waterfall' }).click();
    await expect(page.locator('.trace-row').first()).toBeVisible();
    await page.getByRole('tab', { name: 'Patch & verification' }).click();
    await expect(page.locator('.diff-view')).toBeVisible();
    await page
      .getByRole('button', { name: decision === 'approval' ? 'Review & approve' : 'Reject patch' })
      .click();
    await page.getByLabel('Review note').fill('Checked the diff and all recorded test results.');
    await page.getByRole('checkbox').check();
    await page.getByRole('button', { name: 'Record ' + decision }).click();
    const review = 'Review recorded: ' + (decision === 'approval' ? 'approve' : 'reject');
    await expect(page.getByText(review, { exact: true })).toBeVisible();
    await page.reload();
    await page.getByRole('tab', { name: 'Patch & verification' }).click();
    await expect(page.getByText(review, { exact: true })).toBeVisible();
    expect(errors).toEqual([]);
  });
}
