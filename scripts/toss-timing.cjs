// Normal simulator clock, disposable PostgreSQL schema (scripts/browser.py --toss).
const {chromium}=require('../web/node_modules/playwright')
const assert=require('node:assert/strict')
const url='http://127.0.0.1:8013/'
;(async()=>{
  const browser=await chromium.launch({channel:'chrome'})
  try {
    const context=await browser.newContext({serviceWorkers:'block'})
    const p=await context.newPage(), q=await context.newPage()
    const rows=[], transitions=[]
    p.on('websocket',ws=>ws.on('framereceived',({payload})=>{
      const e=JSON.parse(payload)
      if(e.type==='ball') rows.push({...e,at:performance.now()})
    }))
    await Promise.all([p.goto(url),q.goto(url)])
    const poster=page=>page.locator('.toss')
    const info=page=>page.locator('.winner').textContent()
    for(let i=0;i<2;i++) {
      await p.waitForFunction(()=>Number(document.querySelector('.scoreboard')?.dataset.seq)>0)
      await p.locator('.cast.break').waitFor({timeout:41000})
      await q.locator('.cast.break').waitFor()
      await p.locator('.cast.victory').waitFor({timeout:5000})
      await q.locator('.cast.victory').waitFor()
      assert.match(await p.locator('.cast-result').innerText(),/Won by 10 wickets/i)
      await p.waitForFunction(()=>!!document.querySelector('.toss'))
      await q.waitForFunction(()=>!!document.querySelector('.toss'))
      const final=rows.at(-1)
      const t=final.upcoming
      assert.equal(t.cycle,final.cycle+1)
      const delay=performance.now()-final.at
      assert.equal(await info(p),await info(q))
      assert((await info(p)).includes(t.winner))
      const before=await p.locator('.scoreboard').boundingBox()
      if(i===0) {
        await q.waitForTimeout(180)
        await q.reload()
      } else {
        await q.waitForTimeout(180)
        await q.evaluate(()=>dispatchEvent(new Event('live:retry')))
      }
      await q.waitForFunction(()=> {
        const animation=document.querySelector('.poster')?.getAnimations()[0]
        return animation && animation.currentTime-animation.effect.getTiming().delay>125
      },null,{timeout:1500}).catch(async e=>{
        console.log('Sync failed',i,performance.now()-final.at,await q.locator('.scoreboard').innerText())
        throw e
      })
      assert.equal(await info(q),await info(p))
      await p.locator('[data-seq="'+(final.seq+1)+'"]').waitFor({timeout:4000})
      const next=rows.at(-1)
      assert.deepEqual(next.toss,t)
      assert.equal(next.team,t.order[0])
      assert.equal(next.striker,t.openers[0])
      assert.equal(next.bowler,t.opener)
      assert.equal(await poster(p).count(),0)
      assert.equal(next.cycle,t.cycle)
      assert.equal(next.window.over,2)
      const after=await p.locator('.scoreboard').boundingBox()
      transitions.push({cycle:t.cycle,delay,window:Date.parse(t.firstBallAt)-Date.parse(t.startedAt),
        gap:next.at-final.at,height:[before.height,after.height]})
      await q.reload()
      await q.locator('.scoreboard .live-tag').waitFor()
      assert.equal(await poster(q).count(),0)
    }
    assert(rows.length>=21)
    const summary=numbers=>({min:Math.min(...numbers),max:Math.max(...numbers),avg:numbers.reduce((a,b)=>a+b,0)/numbers.length,violations:numbers.filter(n=>n>3000).length})
    const gaps=fn=>summary(rows.slice(1).map((e,i)=>fn(e)-fn(rows[i])))
    const server=gaps(x=>Date.parse(x.committedAt)),client=gaps(x=>x.at)
    assert.equal(rows.at(-1).seq-rows[0].seq,rows.length-1)
    console.log(JSON.stringify({events:rows.length,server,client,transitions}))
    assert.equal(server.violations+client.violations,0)
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
