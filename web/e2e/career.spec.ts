import { test, expect, type Page, type WebSocketRoute } from '@playwright/test'
import { register } from './mail'

test.use({serviceWorkers:'block'})
test.skip(process.env.KRIKBUZZ_BROWSER_FIXTURE !== '1', 'Disposable browser server only')
const capture = async (page:Page, name:string, selector?:string) => {
  if (!process.env.KRIK_CAREER_DIR) return
  await page.evaluate(()=>document.fonts.ready)
  const path=process.env.KRIK_CAREER_DIR+'/'+name+'.png'
  if(selector) await page.locator(selector).screenshot({path,animations:'disabled'})
  else await page.screenshot({path,fullPage:page.viewportSize()!.width>790,animations:'disabled'})
}

test('career empty and first accepted prediction',async({page})=>{
  const created=await register(page.request,{data:{name:'Isha Shah',email:'isha_empty@example.test',password:'synthetic-test'}})
  const {token}=await created.json()
  await page.goto('/profile')
  await expect(page.locator('.career-grid dd')).toHaveText(['0','0','0/0','0'])
  await expect(page.locator('.career-accuracy b')).toHaveText('—')
  await expect(page.locator('.personal-history')).toContainText('Your prediction history will appear here after your first completed match.')
  await expect(page.locator('.recent-form li')).toHaveCount(0)
  await capture(page,'empty-light')
  await page.setViewportSize({width:360,height:960})
  await page.emulateMedia({colorScheme:'dark'})
  await capture(page,'empty-mobile-dark')
  const m=await (await page.request.get('/api/matches/demo/snapshot')).json()
  const saved=await page.request.post('/api/matches/demo/predictions',{headers:{Authorization:'Bearer '+token},
    data:{cycle:m.cycle,...m.window,bucket:'6-10'}})
  expect(saved.status()).toBe(200)
  await page.evaluate(()=>dispatchEvent(new Event('live:rankings')))
  await expect(page.locator('.career-grid dd')).toHaveText(['1','0','0/0','0'])
  await expect(page.locator('.personal-live')).toContainText('1 pending')
  await expect(page.locator('.personal-game')).toHaveCount(0)
})

const first='Mumbai Waves',second='Bengaluru Bolts'
function game(number:number,scores:(number|null)[]) {
  const picks=scores.map((points,i)=>({
    innings:i<2?1:2,over:i%2+1,bucket:['6-10','11+','0-5','6-10'][i],
    points,status:points===null?'void':'settled',
    actual:points===null?null:points===10?[8,14,3,9][i]:points===3?[4,7,8,12][i]:[null,3,12,null][i],
  }))
  return {first,second,number,picks,points:scores.reduce<number>((a,n)=>a+(n??0),0),
    total:scores.filter(x=>x!==null).length,correct:scores.filter(x=>x===10).length,
    completedAt:new Date(Date.UTC(2026,10,number,20,15)).toISOString()}
}

for(const colorScheme of ['light','dark'] as const) {
  test('career history, layouts and automatic rollover '+colorScheme,async({page})=>{
    await page.emulateMedia({colorScheme})
    const user={id:456,name:'Aarav Mehta',username:'aarav_plays',role:'fan',verified:true}
    const overview=[game(26,[10,3,0,10]),game(24,[10,10,10]),game(22,[null]),game(21,[3,0]),game(19,[10,10]),game(16,[3])]
    const current=game(27,[10,3,10])
    const live=await (await page.request.get('/api/matches/demo/snapshot')).json()
    let cycle=27,seq=live.lastSeq,reads=0
    let socket:WebSocketRoute
    await page.routeWebSocket(/\/ws\?/,s=>{ socket=s;s.send(JSON.stringify({type:'ready',lastSeq:seq})) })
    await page.route('**/api/auth/session',r=>r.fulfill({json:{user,token:'test-only'}}))
    await page.route('**/demo/snapshot',r=>r.fulfill({json:{...live,cycle,battingOrder:[first,second],result:null}}))
    await page.route('**/demo/predictions',r=>r.fulfill({json:{cycle,
      picks:cycle===27?[...current.picks].reverse():[],
      leaderboard:cycle===27?[{...current,id:user.id,name:user.name,rank:3}]:[]}}))
    await page.route('**/demo/career',r=>{
      reads++
      return r.fulfill({json:{matches:7,points:102,correct:9,total:15,bestStreak:4,recent:[10,3,10,10,0]}})
    })
    await page.route('**/demo/history*',r=>{
      const before=Number(new URL(r.request().url()).searchParams.get('before'))||Infinity
      const available=overview.filter(g=>g.number<before)
      return r.fulfill({json:{matches:available.slice(0,5),next:available.length>5?available[4].number:null}})
    })
    await page.goto('/profile')
    await expect(page.locator('.personal-game')).toHaveCount(5)
    await expect(page.locator('.personal-game[open]')).toHaveCount(0)
    await expect(page.locator('.career-grid dd')).toHaveText(['7','102','9/15','4'])
    await expect(page.locator('.game-name time').first()).toContainText(/27 Nov 2026.*1:45.*IST/)
    await expect(page.locator('.live-numbers dd')).toHaveText(['23','#3','2/3','67%'])
    await expect(page.locator('.form-result')).toHaveCount(5)
    for(const width of [1366,768,390,320,360,430,1024,1920]){
      await page.setViewportSize({width,height:width>800?970:width===768?1100:890})
      const type=width===390?'mobile':width===768?'tablet':'desktop'
      const boxes=await page.locator('.career-grid dd').evaluateAll(nodes=>nodes.map(n=>n.getBoundingClientRect().top))
      expect(new Set(boxes).size).toBe(width<=660?2:1)
      if([1366,768,390].includes(width)){
        await page.evaluate(()=>{(document.activeElement as HTMLElement)?.blur();window.scrollTo(0,0)})
        await capture(page,type+'-'+colorScheme)
        if(width===1366){
          await capture(page,'overview-'+colorScheme,'.career')
          await capture(page,'current-'+colorScheme,'.personal-live')
        }
      }
      const button=page.locator('.personal-game summary').first()
      await button.focus()
      await page.keyboard.press('Enter')
      await expect(page.locator('.personal-game[open] caption')).toHaveCount(2)
      await expect(page.locator('.personal-game[open] .history-outcome')).toHaveText(['Correct','Adjacent','Incorrect','Correct'])
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
      expect(await page.locator('.personal-game[open] table').evaluateAll(tables=>tables.every(t=>t.scrollWidth<=t.clientWidth+1))).toBe(true)
      if(width===390||width===1366) {
        await button.blur()
        await capture(page,'expanded-'+type+'-'+colorScheme,'.personal-game[open]')
        await button.focus()
      }
      await page.keyboard.press('Space')
      await expect(page.locator('.personal-game[open]')).toHaveCount(0)
    }
    await page.getByText('Load more').click()
    await expect(page.locator('.personal-game')).toHaveCount(6)
    await expect(page.getByText('Load more')).toHaveCount(0)
    const ball=(result:string|null)=>socket.send(JSON.stringify({type:'ball',seq:++seq,cycle,innings:1,over:1,
      patch:{bat:{},bowl:{},active:[],partnership:[0,0],wd:0,nb:0,freeHit:false},
      score:{runs:1,wickets:0,legalBalls:1},overRuns:1,window:null,result}))
    const start=reads
    ball(null)
    socket.send(JSON.stringify({type:'rankings'}))
    await page.waitForTimeout(150)
    expect(reads).toBe(start)
    overview.unshift(current)
    ball('Mumbai Waves won')
    await expect(page.locator('.personal-game').first()).toContainText('Match #27')
    cycle++
    ball(null)
    await expect(page.locator('.personal-live')).toContainText('No predictions this match')
    await expect(page.locator('.personal-game')).toHaveCount(7)
    await expect(page.locator('.career-grid dd')).toHaveText(['7','102','9/15','4'])
  })
}
