import { verifySignup } from './mail'
import { test, expect } from '@playwright/test'

if (process.env.KRIKBUZZ_UI_ONLY === '1') test.use({ baseURL: 'http://127.0.0.1:8000' })

test('navigation, theme, account, picks and responsive scorecard', async ({ page }) => {
  test.skip(process.env.KRIKBUZZ_UI_ONLY === '1', 'Requires a disposable database')
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  await page.goto('/')
  await expect(page.getByText(/Live simulation/).first()).toBeVisible()
  await page.getByRole('button', { name: '6–10', exact: true }).click()
  await page.getByText('Log in to predict').click()
  await page.getByText(/New to Krikbuzz/).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Full name').fill('Sample Fan')
  await dialog.getByLabel('Username', {exact:true}).fill('fan_fixture')
  await dialog.getByLabel('Email').fill('fixture@example.test')
  await dialog.locator('[name=password]').fill('browser-test-pass')
  await dialog.locator('[name=repeat]').fill('browser-test-pass')
  await dialog.getByText('Create account').click()
  await verifySignup(page, 'fixture@example.test')
  await expect(dialog).toHaveCount(0)
  await page.getByRole('link', { name: 'Predictions' }).click()
  const confirm = page.getByRole('button', { name: /^(Select a run range|Predict .+ runs for Over \d+)/i })
  if (await confirm.isDisabled()) await page.getByRole('button', { name: '6–10', exact: true }).click()
  await confirm.click()
  await expect(page.getByText(/Accepted/).first()).toBeVisible()
  await page.getByRole('button', { name: 'Account' }).press('Enter')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: 'Account' })).toBeFocused()
  await page.getByRole('button', { name: 'Account' }).click()
  await page.getByRole('link', { name: 'Profile' }).click()
  await expect(page.locator('[data-seq]')).toHaveCount(0)
  await page.getByRole('link', { name: 'Settings' }).click()
  await page.getByText('Dark', { exact: true }).click()
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-dark', 'true')
  await page.getByRole('button', { name: 'Light' }).click()
  await page.getByText('Log out').click()
  await page.getByRole('dialog').getByRole('button',{name:'Log out',exact:true}).click()
  await expect(page.getByRole('button', { name: 'Log in', exact: true })).toBeVisible()
  for (const width of [1440, 1280, 390, 360]) {
    await page.setViewportSize({ width, height: 860 })
    for (const path of ['/', '/scorecard', '/predictions', '/rankings', '/chat']) {
      await page.goto(path)
      await expect(page.locator('[data-seq]')).toBeVisible()
      await expect(page.locator('main h1,main h2').first()).toBeVisible()
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
        path + ' at ' + width,
      ).toBeLessThanOrEqual(width)
    }
  }
  await page.goto('/')
  await page.getByText('Who is the top scorer?').click()
  await expect(page.getByText(/Highest score/)).toBeVisible()
  expect(errors).toEqual([])
})

test('offline scorecard survives reload and recovers', async ({ page, context }) => {
  await page.goto('/scorecard')
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready
  })
  await expect(page.locator('[data-seq]')).toBeVisible()
  const seq = Number(await page.locator('[data-seq]').getAttribute('data-seq'))
  await context.setOffline(true)
  await page.reload()
  const scoreStatus = page.getByRole('region', { name: 'Live score' }).locator('.status')
  await expect(scoreStatus).toBeVisible()
  await expect(scoreStatus).toContainText(/Offline · saved score/)
  await expect(page.getByText(/Batting ·/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Log in' })).toBeDisabled()
  await context.setOffline(false)
  await expect(scoreStatus).toContainText(/Live simulation/)
  await expect
    .poll(async () => Number(await page.locator('[data-seq]').getAttribute('data-seq')), {
      timeout: 10000,
    })
    .toBeGreaterThan(seq)
})

test('voice consent, cancel, denial and editable transcript with mock speech', async ({ page }) => {
  let asks = 0
  page.on('request', (request) => {
    if (request.url().endsWith('/ask')) asks++
  })
  await page.addInitScript(() => {
    let attempts = 0
    class MockSpeech {
      onstart?: () => void
      onend?: () => void
      onresult?: (e: unknown) => void
      onerror?: (e: unknown) => void
      start() {
        if (++attempts === 1) {
          this.onerror?.({ error: 'not-allowed' })
          this.onend?.()
        } else this.onstart?.()
      }
      stop() {
        this.onresult?.({ results: [[{ transcript: 'How many wickets?' }]] })
        this.onend?.()
      }
      abort() {
        this.onend?.()
      }
    }
    Object.assign(window, { SpeechRecognition: MockSpeech, webkitSpeechRecognition: MockSpeech })
  })
  await page.goto('/')
  const voice = page.getByRole('button', { name: 'Voice input' })
  await voice.click()
  await expect(page.getByText(/remote speech/)).toBeVisible()
  await page.getByText('Cancel').click()
  await page.getByLabel('Dismiss voice status').click()
  await voice.click()
  await page.getByText('Start microphone').click()
  await expect(page.getByText(/permission denied|Voice unavailable/)).toBeVisible()
  await page.getByLabel('Dismiss voice status').click()
  await voice.click()
  await page.getByText('Start microphone').click()
  await page.getByRole('button', { name: 'Stop', exact: true }).click()
  const input = page.getByRole('textbox', { name: 'Ask the match' })
  await expect(input).toHaveValue('How many wickets?')
  await input.fill('How many balls?')
  expect(asks).toBe(0)
})
