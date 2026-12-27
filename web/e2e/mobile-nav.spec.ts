import { expect, test } from '@playwright/test'

test('floating mobile destinations and desktop layout at all supported widths', async ({page}) => {
  await page.goto('/')
  await page.locator('[data-seq]').first().waitFor()
  const nav = page.locator('nav')
  for (const width of [320,360,375,390,412,430,768,1024,1366,1920]) {
    await page.setViewportSize({width,height:844})
    const mobile = width <= 790
    await expect(nav).toHaveCSS('position',mobile ? 'fixed' : 'static')
    await expect(page.locator('.login-button svg')).toBeVisible({visible:mobile})
    for (const path of ['/','/scorecard','/predictions','/rankings','/chat']) {
      const link = nav.locator('a[href="'+path+'"]')
      await link.click()
      await expect(link).toHaveAttribute('aria-current','page')
      await expect(nav.locator('.active')).toHaveCount(1)
      expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      if (mobile) {
        expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(44)
        expect(await link.evaluate(el=>el.scrollWidth <= el.clientWidth+1)).toBe(true)
      }
    }
  }
  await page.setViewportSize({width:390,height:844})
  await page.goBack()
  await expect(nav.locator('.active')).toHaveAttribute('href','/rankings')
  await page.goForward()
  await expect(nav.locator('.active')).toHaveAttribute('href','/chat')
  await page.locator('.login-button').click()
  await expect(nav).toBeHidden()
  await page.keyboard.press('Escape')
  await page.setViewportSize({width:740,height:360})
  await page.locator('input[aria-label="Message"]').focus()
  await expect(nav).toBeHidden()
  await expect(page.locator('input[aria-label="Message"]')).toBeInViewport()
})

test('mobile safe area, floating score clearance, history and keyboard resize',async ({page,context})=>{
  await page.setViewportSize({width:390,height:690})
  const cdp=await context.newCDPSession(page)
  await cdp.send('Emulation.setSafeAreaInsetsOverride',{insets:{top:24,bottom:30}})
  await page.goto('/')
  const nav=page.locator('nav')
  await expect(nav).toHaveCSS('bottom','42px')
  await expect(page.locator('header')).toHaveCSS('padding-top','24px')
  await page.locator('.scoreboard').waitFor({timeout:5000})
  await page.evaluate(()=>document.fonts.ready)
  await page.locator('.ask').waitFor()
  await page.evaluate(()=>window.scrollTo(0,document.body.scrollHeight))
  const score=page.locator('.floating-score:not([inert])')
  await expect(score).toBeVisible()
  await expect.poll(async()=> {
    const r=await score.boundingBox()
    return r && (r.y+r.height<=(await nav.boundingBox())!.y)
  }).toBe(true)
  await expect.poll(async()=>{
    // Live commentary can grow between the first scroll and the layout pass.
    await page.evaluate(()=>window.scrollTo(0,document.body.scrollHeight))
    return page.evaluate(()=>{
      const box=document.querySelector('.floating-score')!.getBoundingClientRect()
      return document.querySelector('.ask')!.getBoundingClientRect().bottom<=box.top &&
        box.bottom<=document.querySelector('nav')!.getBoundingClientRect().top
    })
  }).toBe(true)
  await page.evaluate(()=>window.scrollTo(0,510))
  await expect.poll(()=>page.evaluate(()=>scrollY)).toBe(510)
  await nav.locator('a[href="/chat"]').click()
  await expect(page).toHaveURL(/chat$/)
  await page.goBack()
  // The live over can change the score panel height during navigation.
  await expect.poll(()=>page.evaluate(()=>Math.abs(scrollY-510))).toBeLessThanOrEqual(16)
  await page.goForward()
  const message=page.locator('input[aria-label="Message"]')
  await expect(message).toBeEnabled()
  await message.focus()
  await expect(message).toBeFocused()
  await page.setViewportSize({width:390,height:345})
  await expect(message).toBeInViewport({ratio:1})
  await expect.poll(async()=> (await message.boundingBox())!.y).toBeGreaterThan(81)
  await expect(nav).toBeHidden()
  await message.blur()
  await expect(nav).toBeVisible()
})
