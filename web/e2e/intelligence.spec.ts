import { register, verifySignup } from './mail'
import { test, expect } from '@playwright/test'

test('two fans see only approved messages and retain isolated Ask context', async ({
  page,
  browser,
  baseURL,
}) => {
  test.skip(process.env.KRIKBUZZ_UI_ONLY === '1', 'Requires disposable accounts')
  const fan = await browser.newPage({ baseURL })
  try {
    await fan.goto('/chat')
    await expect(fan.getByPlaceholder('Message the match…')).toBeVisible()
    await page.goto('/chat')
    await page.getByRole('button', { name: 'Log in to chat' }).click()
    await page.getByText(/New to Krikbuzz/).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Full name').fill('Fan')
    await dialog.getByLabel('Username', {exact:true}).fill('fan_chat_e2e')
    await dialog.getByLabel('Email').fill('chat-e2e@example.test')
    await dialog.locator('[name=password]').fill('browser-test-pass')
    await dialog.locator('[name=repeat]').fill('browser-test-pass')
    await dialog.getByText('Create account').click()
    await verifySignup(page, 'chat-e2e@example.test')
    await expect(dialog).toHaveCount(0)
    const send = async (text: string) => {
      await page.getByRole('textbox', { name: 'Message', exact: true }).fill(text)
      await page.getByRole('button', { name: 'Send message' }).click()
    }
    await send('idiot')
    await expect(page.getByRole('alert')).toContainText('blocked')
    await send('That was a terrible over.')
    await expect(page.getByText('Message sent')).toBeVisible()
    await expect(fan.getByText('That was a terrible over.')).toHaveCount(1)
    await expect(fan.getByText('idiot', { exact: true })).toHaveCount(0)
    await page.locator('nav a[href="/"]').click()
    const question = page.getByRole('textbox', { name: 'Ask the match' })
    await question.fill('Who is on strike?')
    await question.press('Enter')
    await expect(dialog).toHaveCount(0)
    const conversation = page.locator('.ask')
    await expect(conversation.getByText(/As of/)).toBeVisible()
    await conversation.getByRole('textbox').fill('How many balls has he faced?')
    await conversation.getByRole('textbox').press('Enter')
    await expect(conversation.getByText(/As of/)).toHaveCount(2)
    await expect(conversation.getByText('Which player do you mean?')).toHaveCount(0)
  } finally {
    await fan.close()
  }
})

if (process.env.KRIKBUZZ_MOCK_AI === '1')
  test('mocked adapters enrich actual browser surfaces', async ({ page }) => {
    await page.goto('/')
    await expect(
      page.locator('.delivery .provenance').filter({ hasText: 'AI assisted' }).first(),
    ).toBeVisible({ timeout: 12000 })
    await page.waitForFunction(
      () => Number(document.querySelector('[data-seq]')?.getAttribute('data-seq')) >= 16,
    )
    await page.reload()
    await page.locator('nav a[href="/scorecard"]').click()
    const recap = page.locator('.recap summary')
    await expect(recap).toContainText('Previous match summary')
    await recap.click()
    await expect(page.locator('.recap small')).toHaveText('AI assisted')
    await page.locator('nav a[href="/"]').click()
    const input = page.locator('.ask>form input')
    await input.fill('Catch me up')
    const reply = page.waitForResponse(r => r.url().endsWith('/ask'))
    const start = Date.now()
    await input.press('Enter')
    const result = await (await reply).json()
    expect(result.assistance).toBe('phrasing')
    await expect(page.locator('.ask').getByText(/AI assisted/)).toBeVisible()
    await expect(page.locator('.ask .reply p')).toContainText('The pair have added')
    await expect(page.locator('.ask .snapshot')).toContainText('As of ' + result.source.overs)
    console.log('Mock Gemini render ms', Date.now() - start, 'source seq', result.source.seq)
    await expect.poll(async () => Number(await page.locator('[data-seq]').first().getAttribute('data-seq'))).toBeGreaterThan(result.source.seq)
    await expect(page.locator('.ask .snapshot')).toContainText('As of ' + result.source.overs)
    await page.locator('nav a[href="/chat"]').click()
    const r = await register(page.request, {
      data: { name: 'Fan', email: 'mock-ai@example.test', password: 'test-account-only' },
    })
    const h = { Authorization: 'Bearer ' + (await r.json()).token }
    const message = 'I wonder what comes next'
    const posted = await page.request.post('/api/matches/demo/chat', {
      headers: h,
      data: { text: message },
    })
    expect(posted.ok()).toBeTruthy()
    await expect(page.getByText(message)).toHaveCount(1)
  })
