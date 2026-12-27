import { expect, test } from '@playwright/test'
import { register } from './mail'

test('Fan Chat lifecycle across innings, matches, reconnect and reload', async ({ page }) => {
  test.skip(process.env.KRIKBUZZ_CHAT_CYCLES !== '1', 'Requires accelerated local matches')
  const fan = await register(page.request, {
    data: { email: 'fixture433@example.test', password: 'test-password', name: 'Fan' },
  })
  const headers = { Authorization: 'Bearer ' + (await fan.json()).token }
  const url = '/api/matches/demo'
  const snapshot = async () => (await page.request.get(url + '/snapshot')).json()
  const send = async (cycle: number, text: string) => {
    const response = await page.request.post(url + '/chat', { headers, data: { cycle, text } })
    expect(response.status()).toBe(200)
    return response.json()
  }
  await page.goto('/chat')
  await expect(page.getByPlaceholder('Message the match…')).toBeVisible()
  await expect.poll(async () => {
    const s = await snapshot()
    return s.innings === 1 && s.totals[0].wickets < 6
  }, { timeout: 15000 }).toBe(true)
  const { cycle } = await snapshot()
  const old = await send(cycle, 'Nice bowling')
  const previous = page.getByText('Nice bowling', { exact: true })
  await expect(previous).toBeVisible()
  await expect.poll(async () => (await snapshot()).innings, { timeout: 9000 }).toBe(2)
  await expect(previous).toBeVisible()
  await expect.poll(async () => (await snapshot()).cycle, { timeout: 9000 }).toBe(cycle + 1)
  await expect(previous).toHaveCount(0)
  await send(cycle + 1, 'Great over')
  const fresh = page.getByText('Great over', { exact: true })
  await expect(fresh).toBeVisible()
  await page.evaluate(detail => window.dispatchEvent(new CustomEvent('live:chat', { detail })), old)
  await expect(previous).toHaveCount(0)
  const reconnected = page.waitForEvent('websocket')
  await page.context().setOffline(true)
  await page.context().setOffline(false)
  await page.evaluate(() => window.dispatchEvent(new Event('online')))
  await reconnected
  await expect(page.locator('.chat-status')).toHaveAttribute('data-live', 'true')
  await expect(fresh).toHaveCount(1)
  await expect(previous).toHaveCount(0)
  await page.reload()
  await expect(fresh).toBeVisible()
  await expect(previous).toHaveCount(0)
})
