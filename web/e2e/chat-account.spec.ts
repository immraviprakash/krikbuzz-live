import { expect, test, type Page } from '@playwright/test'
import { register } from './mail'

test.use({serviceWorkers:'block'})
test.skip(!process.env.KRIKBUZZ_INBOX, 'Isolated browser fixture only')
const capture = async (page:Page, name:string) => {
  if (process.env.KRIK_REVIEW_DIR)
    await page.screenshot({path:process.env.KRIK_REVIEW_DIR+'/'+name+'.png',animations:'disabled'})
}
const widths = [320,360,390,430,768,1024,1366,1920]
async function size(page:Page,width:number) {
  await page.setViewportSize({width,height:width>1000?920:844})
  await page.evaluate(()=>document.fonts.ready)
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
}

for (const colorScheme of ['light','dark'] as const) {
  test('six slots, paste, expiry and recovery '+colorScheme,async ({page})=>{
    await page.emulateMedia({colorScheme})

    let calls=0
    for(const path of ['signup','reset','signup/resend']) {
      await page.route('**/api/auth/'+path,r=>{
        calls++
        return r.fulfill({json:{destination:'f•••@example.test',attempt:'synthetic'+calls,
          serverTime:'2026-01-01T12:00:00Z',expiresAt:'2026-01-01T12:04:45Z',retryAfter:60}})
      })
    }
    await page.route('**/api/auth/signup/verify',r=>r.fulfill({status:400,json:{detail:'Invalid or expired code.'}}))
    await page.goto('/')
    await page.locator('.login-button').click()
    await page.locator('.switch-account').click()
    await page.locator('#access-name').fill('Fan')
    await page.locator('#access-username').fill('spectator')
    await page.locator('#access-email').fill('fan@example.test')
    await page.locator('#access-password').fill('synthetic-test')
    await page.locator('#access-repeat').fill('synthetic-test')
    await page.locator('.auth-submit').click()
    const input=page.locator('#access-code')
    await expect(input).toHaveAttribute('autocomplete','one-time-code')
    await expect(page.getByRole('timer')).toHaveText(/04:4[0-5]/)
    await expect(page.locator('#resend')).toBeDisabled()
    for(const w of widths){
      await size(page,w)
      const rects=await page.locator('.code-slots > span').evaluateAll(nodes=>nodes.map(n=>n.getBoundingClientRect().toJSON()))
      expect(rects.length).toBe(6)
      expect(rects.every(r=>r.top===rects[0].top && r.right<=w && Math.abs(r.width-r.height)<1 && r.width>=32)).toBe(true)
    }
    await size(page,colorScheme==='dark'?1366:390)
    await input.focus()
    await input.pressSequentially('01')
    await input.press('ArrowLeft')
    await expect.poll(()=>input.evaluate((el:HTMLInputElement)=>el.selectionStart)).toBe(1)
    await input.press('ArrowRight')
    await input.press('Backspace')
    await expect(input).toHaveValue('0')
    await input.press('x')
    await expect(input).toHaveValue('0')
    await input.press('Backspace')
    await capture(page,'signup-code-'+colorScheme)
    await input.press('9')
    await input.evaluate(el=>{
      const data=new DataTransfer()
      data.setData('text/plain','001234')
      if(el.dispatchEvent(new ClipboardEvent('paste',{bubbles:true,cancelable:true,clipboardData:data})))
        document.execCommand('insertText',false,data.getData('text/plain'))
    })
    await expect(input).toHaveValue('001234')
    await page.locator('.auth-submit').click()
    await expect(page.locator('#auth-error')).toContainText('Invalid or expired')
    await page.evaluate(()=>{const now=Date.now(); Date.now=()=>now+61000;document.dispatchEvent(new Event('visibilitychange'))})
    await expect(page.locator('#resend')).toBeEnabled()
    await page.locator('#resend').click()
    await expect(input).toHaveValue('')
    await expect(page.locator('#resend')).toBeDisabled()
    await page.evaluate(()=>{const now=Date.now(); Date.now=()=>now+286000;document.dispatchEvent(new Event('visibilitychange'))})
    await expect(page.locator('#code-hint')).toContainText('expired')
    await expect(page.locator('.auth-submit')).toBeDisabled()
    await page.getByText('Request new code').click()
    await expect(page.locator('#access-email')).toHaveValue('fan@example.test')
    await page.locator('.switch-account').click()
    await page.locator('.forgot').click()
    await page.locator('.auth-submit').click()
    await expect(input).toBeEditable()
    await size(page,colorScheme==='light'?1366:390)
    await input.focus()
    await capture(page,'recovery-code-'+colorScheme)
    expect(calls).toBe(3)
  })

  test('dropdown, cancellation, logout retry and revocation '+colorScheme,async ({page})=>{
    await page.emulateMedia({colorScheme})
    const email='long_fan_'+colorScheme+'@example.test'
    const account=await register(page.request,{data:{name:'Ananya Kumar',email,password:'synthetic-test'}})
    const session=await account.json()
    await page.goto('/')
    const accountButton=page.getByRole('button',{name:'Account',exact:true})
    const popup=page.locator('#account-links')
    await accountButton.click()
    await expect(popup).toContainText('@long_fan_'+colorScheme)
    for(const width of widths) {
      await size(page,width)
      await expect(popup).toBeInViewport({ratio:1})
    }
    await size(page,colorScheme==='light'?1366:390)
    await capture(page,'menu-'+colorScheme)
    const start=popup.getByRole('button',{name:'Log out'})
    const modal=page.getByRole('dialog',{name:'Log out?'})
    const cancel=modal.getByText('Cancel')
    const confirm=modal.getByRole('button',{name:'Log out',exact:true})
    await start.click()
    await expect(cancel).toBeFocused()
    await page.keyboard.press('Shift+Tab')
    await expect(confirm).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(cancel).toBeFocused()
    for (const width of widths){
      await size(page,width)
      await expect(confirm).toBeInViewport({ratio:1})
    }
    await size(page,colorScheme==='light'?390:1366)
    await capture(page,'logout-'+colorScheme)
    await page.keyboard.press('Escape')
    await expect(accountButton).toBeFocused()
    await accountButton.click()
    await start.click()
    await page.mouse.click(3,5)
    await expect(modal).toHaveCount(0)
    await accountButton.click()
    await popup.getByText('Settings').click()
    const settings=page.locator('.settings .logout')
    await settings.click()
    await cancel.click()
    await expect(settings).toBeFocused()
    await expect(accountButton).toBeVisible()
    let requests=0
    await page.route('**/api/auth/logout',async r=>{
      if(++requests===1) return r.fulfill({status:503,json:{detail:'Unavailable'}})
      await new Promise(resolve=>setTimeout(resolve,200))
      return r.continue()
    })
    if(colorScheme==='dark'){ await accountButton.click();await start.click() }
    else await settings.click()
    await confirm.click()
    await expect(modal.getByRole('alert')).toContainText('try again')
    await expect(accountButton).toBeVisible()
    await confirm.dblclick()
    await expect(page.locator('.logout-toast')).toBeVisible()
    await expect(page.locator('.login-button')).toBeVisible()
    expect(requests).toBe(2)
    const denied=await page.request.post('/api/auth/username',{headers:{Authorization:'Bearer '+session.token},data:{username:'test_revoke'}})
    expect(denied.status()).toBe(401)
    await page.reload()
    await expect(page.locator('.login-button')).toBeVisible()
  })
}

test('authenticated chat with lost acknowledgement, replay and unknown text',async ({browser,baseURL,page})=>{
  const other=await browser.newPage({baseURL,viewport:{width:390,height:844},isMobile:true,hasTouch:true,colorScheme:'dark'})
  const input=(p:Page)=>p.locator('input[aria-label=Message]')
  const submit=async (p:Page,text:string)=>{
    await input(p).fill(text)
    await p.getByRole('button',{name:'Send message'}).click()
  }
  const row=(p:Page,text:string)=>p.locator('.chat-message p').getByText(text,{exact:true})
  try {
    await size(page,1366)
    for (const [p,name,email] of [[page,'Arjun Shah','arjun4311@example.test'],[other,'Riya Rao','riya4311@example.test']] as const){
      expect((await register(p.request,{data:{name,email,password:'synthetic-test'}})).ok()).toBeTruthy()
      await p.goto('/chat')
      await expect(p.locator('.chat-status')).toHaveText('Live')
      await expect(p.getByRole('button',{name:'Account'})).toBeVisible()
    }
    await submit(page,'Hi guys')
    await expect(row(other,'Hi guys')).toHaveCount(1)
    await submit(other,'Kya shot hai bhai!')
    await expect(row(page,'Kya shot hai bhai!')).toHaveCount(1)
    await submit(page,'Nice shot, unreviewed text')
    await expect(page.getByRole('alert')).toContainText('further review')
    await expect(input(page)).toBeEditable()
    await page.context().setOffline(true)
    await expect(page.locator('.chat-status')).toHaveText(/Offline|Reconnecting/)
    await submit(other,'What a six!')
    await expect(row(other,'What a six!')).toHaveCount(1)
    await page.context().setOffline(false)
    await expect(page.locator('.chat-status')).toHaveText('Live')
    await expect(row(page,'What a six!')).toHaveCount(1)
    await expect(input(page)).toHaveValue('Nice shot, unreviewed text')
    const ids:string[]=[]
    await page.route('**/api/matches/demo/chat',async route=>{
      if(route.request().method()!=='POST')return route.continue()
      ids.push(route.request().postDataJSON().requestId)
      if(ids.length===1){
        const result=await route.fetch()
        expect(result.status()).toBe(200)
        return route.abort()
      }
      return route.continue()
    })
    await submit(page,'Come on Bolts!')
    await expect(page.getByRole('alert')).toContainText('Connection interrupted')
    await expect(input(page)).toHaveValue('Come on Bolts!')
    await page.getByText('Retry message').click()
    await expect(input(page)).toHaveValue('')
    expect(ids).toHaveLength(2)
    expect(ids[0]).toBe(ids[1])
    await expect(row(other,'Come on Bolts!')).toHaveCount(1)
    await expect(row(other,'Nice shot, unreviewed text')).toHaveCount(0)
    await other.reload()
    await expect(row(other,'Come on Bolts!')).toHaveCount(1)
    await expect(other.getByRole('button',{name:'Account'})).toBeVisible()
    await other.locator('.conversation').scrollIntoViewIfNeeded()
    await capture(page,'fan-chat-light')
    await capture(other,'mobile-chat-dark')
    await input(other).focus()
    await other.setViewportSize({width:390,height:370})
    await expect(input(other)).toBeInViewport({ratio:1})
  } finally { await other.close() }
})
