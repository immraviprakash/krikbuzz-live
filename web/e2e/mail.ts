import { expect, type APIRequestContext, type Page } from '@playwright/test'
import { createHash } from 'node:crypto'
import { readFile, unlink } from 'node:fs/promises'
import { join } from 'node:path'

export async function readCode(email: string) {
  const path = join(process.env.KRIKBUZZ_INBOX!, createHash('sha256').update(email.toLowerCase()).digest('hex') + '.eml')
  let code = ''
  await expect.poll(async () => {
    const content = await readFile(path, 'utf8').catch(() => '')
    code = content.match(/^\d{6}$/m)?.[0] ?? ''
    return code.length
  }).toBe(6)
  await unlink(path)
  return code
}

export async function register(request: APIRequestContext, {data}: {data: {email:string; password:string; name:string}}) {
  const username = data.email.split('@')[0].replace(/-/g, '_')
  const pending = await request.post('/api/auth/signup', {data: {...data, username}})
  expect(pending.ok()).toBeTruthy()
  return request.post('/api/auth/signup/verify', {data:{
    attempt:(await pending.json()).attempt, code:await readCode(data.email)
  }})
}

export async function verifySignup(page: Page, email: string) {
  await page.locator('#access-code').fill(await readCode(email))
  await page.getByRole('button', {name:'Verify email'}).click()
}
