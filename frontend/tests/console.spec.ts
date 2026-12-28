import { expect, test } from '@playwright/test'

test('public example, theme and isolated interactive demo', async ({ page }) => {
  const requests: string[] = []
  await page.route('**/api/**', (route) => {
    requests.push(route.request().url().split('/api/')[1])
    return route.fulfill({ json: { configured: true, signed_in: false } })
  })
  await page.goto('/')
  await page.getByLabel('Next finding').click()
  await expect(page.getByText('checkout.py')).toBeVisible()
  await page.getByLabel('Toggle color theme').click()
  await expect(page.locator('html')).not.toHaveClass('dark')
  await page.getByText('Explore demo').click()
  await expect(page.getByText('Sample data')).toBeVisible()
  await page.getByText('Fix checkout pricing').click()
  await page.getByRole('tab', { name: 'Files changed' }).click()
  await expect(page.getByText('Pass the required quantity to subtotal')).toBeVisible()
  await page.getByRole('button', { name: 'Correct' }).first().click()
  await expect(page.getByRole('button', { name: 'Correct' }).first()).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await page.keyboard.press('Escape')
  await page.getByRole('link', { name: 'Repository rules' }).click()
  await page.getByLabel('Minimum severity').selectOption('high')
  await page.getByRole('button', { name: 'Save rules' }).click()
  await expect(page.getByText('Rules saved')).toBeVisible()
  await page.getByRole('link', { name: 'Reviews', exact: true }).click()
  await page.getByLabel('Search reviews').fill('#148')
  await expect(page.locator('button.review-row')).toHaveCount(1)
  await page.getByLabel('Filter by status').selectOption('failed')
  await expect(page.getByText(/No matching reviews/)).toBeVisible()
  expect(requests.every((r) => r === 'session')).toBeTruthy()
})

test('Overview counts high-severity findings and Analytics shows model tokens', async ({ page }) => {
  const review = {
    id: 'abc',
    repo: 'org/demo',
    pr: 1,
    head: 'abcd1234',
    title: 'Review checkout',
    created: Date.now() / 1000,
    attempts: 1,
    status: 'done',
    findings: [{ severity: 'high' }, { severity: 'medium' }, { severity: 'high' }],
    tokens_in: 48000,
    tokens_out: 1500,
  }
  await page.route('**/api/session', (r) =>
    r.fulfill({ json: { configured: true, signed_in: true } }),
  )
  await page.route('**/api/reviews', (r) =>
    r.fulfill({
      json: {
        model: 'sample',
        rules: { 'org/demo': {} },
        rows: [
          review,
          { ...review, id: 'old', created: review.created - 10 * 86400 },
          { ...review, id: 'failed', status: 'failed' },
        ],
      },
    }),
  )
  await page.goto('/#dashboard')
  const metrics = page.getByLabel('Review metrics')
  const high = metrics.getByRole('article').filter({ hasText: 'High-severity issues' }).locator('b')
  await expect(high).toHaveText('4')
  await expect(high).not.toHaveAttribute('title')
  await expect(page.getByText('Model tokens')).toHaveCount(0)
  await page.getByLabel('Time range for metrics').selectOption('7')
  await expect(high).toHaveText('2')
  await page.getByRole('link', { name: 'Analytics' }).click()
  const tokens = metrics.getByRole('article').filter({ hasText: 'Model tokens' }).locator('b')
  await expect(tokens).toHaveText('49.5K')
  await expect(tokens).toHaveAttribute('title', '49,500')
  await expect(page.getByText('Model usage')).toBeVisible()
})

test('mobile navigation, chart and repository selector fit the viewport', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto('/#demo')
  await expect(page.getByText('Finding severity')).toBeVisible()
  await page.getByLabel('Open navigation').click()
  await page.getByRole('dialog').getByRole('link', { name: 'Analytics' }).click()
  await expect(page.getByText('Finding feedback')).toBeVisible()
  await expect(page.locator('[data-slot="sheet-content"]')).toHaveCount(0)
  await page.getByLabel('Open navigation').click()
  await page
    .getByRole('dialog')
    .getByLabel('Repository', { exact: true })
    .selectOption('acme/catalog')
  await expect(page.locator('.dash-header')).toContainText('acme/catalog')
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0)
})

test('owner history, inline ratings, policy and session expiry', async ({ page }) => {
  const writes: unknown[] = []
  let expired = false
  const row = {
    id: 'abc',
    pr: 5,
    title: 'Review invoice',
    repo: 'org/billing',
    head: 'abcd1234',
    status: 'done',
    score: 6,
    created: 1200,
    attempts: 1,
    findings: [{ file: 'total.py', line: 23, severity: 'high', title: 'Missing rounding' }],
  }
  await page.route('**/api/**', (route) => {
    const req = route.request(),
      path = new URL(req.url()).pathname
    if (path === '/api/session')
      return route.fulfill({ json: { configured: true, signed_in: true } })
    if (expired) return route.fulfill({ status: 401, json: {} })
    if (req.method() === 'PUT') {
      writes.push([path, req.postDataJSON()])
      return route.fulfill({ json: req.postDataJSON() })
    }
    if (path === '/api/reviews/abc/diff')
      return route.fulfill({
        json: {
          files: [
            {
              path: 'total.py',
              patch: '@@ -20,1 +22,2 @@\n price=amount\n-old()\n+return price',
              additions: 1,
              deletions: 1,
            },
          ],
        },
      })
    return route.fulfill({ json: { rows: [row], rules: { 'org/billing': {} }, model: 'sample' } })
  })
  await page.goto('/#dashboard')
  await page.getByText('Review invoice').click()
  await page.getByRole('tab', { name: 'Files changed' }).click()
  await expect(page.getByText('Missing rounding')).toBeVisible()
  await page.getByRole('button', { name: 'False positive' }).click()
  await expect(page.getByRole('button', { name: 'False positive' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await page.keyboard.press('Escape')
  await page.getByRole('link', { name: 'Repository rules' }).click()
  await page.getByLabel('Minimum severity').selectOption('medium')
  await page.getByRole('switch').click()
  await page.getByLabel('Review guidance').fill('Check the price')
  await page.getByRole('button', { name: 'Save rules' }).click()
  await expect(page.getByText('Rules saved')).toBeVisible()
  expect(writes).toEqual([
    ['/api/reviews/abc/0', { vote: 'false_positive' }],
    [
      '/api/rules/org/billing',
      { min_severity: 'medium', include_suggestions: true, guidance: 'Check the price' },
    ],
  ])
  expired = true
  await page.getByLabel('Refresh reviews').click()
  await expect(page.getByRole('link', { name: 'Sign in with GitHub' })).toBeVisible()
  await expect(page.getByText('org/billing')).toHaveCount(0)
})

test('a running job refreshes in the open review drawer', async ({ page }) => {
  let calls = 0
  await page.route('**/api/session', (r) =>
    r.fulfill({ json: { configured: true, signed_in: true } }),
  )
  await page.route('**/api/reviews', (r) => {
    const complete = ++calls > 1
    return r.fulfill({
      json: {
        model: 'sample',
        rules: { 'org/demo': {} },
        rows: [
          {
            id: 'pending',
            pr: 3,
            title: 'Update tests',
            repo: 'org/demo',
            head: '01234567',
            created: 5000,
            attempts: 1,
            status: complete ? 'done' : 'running',
            score: complete ? 9 : null,
            findings: [],
          },
        ],
      },
    })
  })
  await page.goto('/#dashboard')
  await page.getByText('Update tests').click()
  await expect(page.getByText(/Waiting for results/)).toBeVisible()
  await expect(page.getByText(/No findings reported/)).toBeVisible({ timeout: 9000 })
})
