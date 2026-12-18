import { test, expect } from '@playwright/test';

for (const width of [1470, 820, 390, 320]) {
  test(`Workspace navigation at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: width === 320 ? 640 : 835 });
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Turn failures into verified fixes.' })).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    expect(await page.locator('.masthead').evaluate((el) => el.getBoundingClientRect().top)).toBe(0);
    await expect(page.locator('.art-label')).toHaveText('FaultLens workflow · 01 / 06');
    if (width < 761)
      expect(await page.locator('.art-label').evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    await page.screenshot({ path: info.outputPath('intro.png'), animations: 'disabled' });
    const stage = page.getByRole('button', { name: /Show next stage/ });
    await stage.click();
    await expect(stage).toContainText('Trace analysis');
    await page.getByRole('link', { name: 'Open workspace', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Trigger failure' })).toBeInViewport();
    await expect
      .poll(() =>
        page.evaluate(() => Math.round(document.getElementById('workspace')!.getBoundingClientRect().top)),
      )
      .toBeLessThan(67);
    await page.screenshot({ path: info.outputPath('lab.png') });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    if (width < 980) await page.getByRole('button', { name: 'Open navigation' }).click();
    await page.getByRole('navigation').getByRole('link', { name: 'Incidents' }).click();
    await expect(page.getByRole('heading', { name: 'Incidents', exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Search workspace' }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).not.toBeVisible();
    if (width < 980) await page.getByRole('button', { name: 'Open navigation' }).click();
    await page.getByRole('navigation').getByRole('link', { name: 'Workspace' }).click();
    await expect(page.getByRole('button', { name: 'Trigger failure' })).toBeInViewport();
  });
}
