
// 从项目根运行 node Product/tests/workbench.cjs <P01-T5 运行目录>
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path')
const {once}=require('node:events'),{spawn}=require('node:child_process')
const {chromium}=require('playwright')
const run=path.resolve(process.argv[2]||'.')
assert.ok(['P01/P01-T5','P02/P02-T4','P03/P03-T4','P04/P04-T4','P05/P05-T4'].some(t=>path.dirname(run)===path.resolve('Workflow/工作记录',t)))
const photos=path.join(run,'截图'),local=path.join(run,'临时环境')
for(const dir of [photos,local])fs.mkdirSync(dir,{recursive:true})
const work=fs.mkdtempSync(path.join(local,'ui-'))
process.env.TEMP=process.env.TMP=work
async function main(){
 const proc=spawn('python',['-I','-B','-X','utf8','Product/tests/workbench_fixture.py',work],{windowsHide:true,stdio:['pipe','pipe','inherit']})
 const done=once(proc,'exit')
 let browser
 try{
  const urls=await Promise.race([once(proc.stdout,'data').then(([x])=>JSON.parse(String(x))),done.then(()=>{throw Error('服务启动失败')})])
  browser=await chromium.launch({channel:'chrome',headless:true})
  const errors=[]
  const page=await browser.newPage()
  page.setDefaultTimeout(4000)
  page.on('pageerror',err=>{errors.push(err.message);console.log(err.message)})
  const $=x=>page.locator(x),click=x=>$(x).first().click()
  const nav=i=>click(`nav [data-id="${i}"]`)
  const shot=name=>page.screenshot({path:path.join(photos,name+'.png'),fullPage:true})
  const size=async width=>{
   await page.setViewportSize({width,height:900})
   await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))))
   assert.equal(await page.evaluate(()=>document.body.scrollWidth),width,'横向越界 '+width)
  }
  await page.goto(urls[0])
  await $('.detail').waitFor()
  console.log('Chrome',browser.version())
  const count=async key=>Number((await $(`[data-op="filter"][data-id="${key}"]`).textContent()).match(/\d+$/)[0])
  assert.equal(await count('待裁决'),1)
  await checkContrast(page)
  for(const w of [1440,1280,1279,1100,960,959,390,320]){
   await size(w)
   assert.equal(await $('.evidence').isVisible(),w>=1280)
   assert.equal(await $('.list').isVisible(),w>=960)
   assert(await $('.queue').isVisible())
   assert(await $('.logo').evaluate(x=>x.clientHeight<30&&x.scrollWidth===x.clientWidth))
   if([1440,1100,390].includes(w))await shot('工作台-'+w)
  }
  await size(390)
  await click('.compact summary')
  assert(await $('.evidence').isVisible())
  await click('.mobile.bar [data-op="drawer"]')
  assert(await $('.list').isVisible())
  await click('.list .task')
  await click('[data-op="menu"]')
  await nav(1)
  await shot('留言板-390')
  await size(1440)
  await shot('留言板-1440')
  await checkContrast(page)
  assert.equal(await $('.arrow').count(),6)
  // 两条已确认的版本变更通知早于默认时间窗口。
  await click('.arrow[data-id="3"]')
  assert.equal(await $('#threadPanel article').count(),2)
  assert.equal(await $('.event[aria-current]').getAttribute('data-id'),'3')
  await click('.event[data-id="8"]')
  assert.equal(await $('.arrow[aria-current]').getAttribute('data-id'),'8')
  for(const [key,val,n] of [['actor','agent-a',3],['task','T006',2],['thread','3',2]]){
   await $('#'+key).selectOption(val)
   assert.equal(await $('.event').count(),n)
   await $('#'+key).selectOption('')
  }
  await click('.toggle')
  assert.equal(await $('.event').count(),1)
  await click('#threadPanel [data-op="pick"]')
  assert.match(await $('.detail').innerText(),/等待测试目录授权/)
  assert.equal(await $('.track [aria-current="step"]').innerText(),'执行中')
  await nav(0)
  for(const [key,id] of [['待审查','T006'],['待验收','T005'],['待裁决','T004'],['待确认','T006'],['待核账',null]]){
   await click(`[data-op="filter"][data-id="${key}"]`)
   assert.equal(await $('.task.active').count(),id?1:0)
   if(id)assert.equal(await $('.task.active').getAttribute('data-id'),id)
  }
  await click('.blank button')
  assert.equal(await $('.pastTasks').getAttribute('open'),null)
  await nav(2)
  await click('[data-op="inbox"][data-id="3"]')
  await shot('收件箱')
  await click('[data-op="receipt"]')
  await page.getByText('连续已读至 #3').waitFor()
  await click('[data-op="reply"]')
  await $('textarea').fill('已核实字段。')
  await click('form button.primary')
  await page.getByText('已核实字段。').waitFor()
  await click('[data-op="inbox"][data-id="8"]')
  for(const label of ['确认送达','标为已处理','确认已读']){
   await page.getByRole('button',{name:label,exact:true}).click()
  }
  await $('.receipt:has-text("确认")').waitFor()
  await click('[data-op="inbox"][data-id="5"]')
  assert.equal(await $('[data-op="resolve"]').count(),0)
  await click('[data-op="receipt"]')
  await click('[data-op="resolve"]')
  await page.getByText('已解决',{exact:false}).waitFor()
  assert.equal(await $('.receipt .filled').count(),3)
  await click('[data-op="receipt"]')
  await page.getByText('连续已读至 #8').waitFor()
  await nav(3)
  assert.equal(await $('[data-op="approve"]').count(),1)
  await shot('决定与知识')
  await nav(4)
  await shot('费用与派发')
  assert.match(await $('main').innerText(),/余额不足/)
  await click('[data-op="pause"]')
  await page.getByText('恢复派发').waitFor()
  await nav(0)
  for(const key of ['待审查','待验收','待裁决'])assert.equal(await count(key),0)
  await nav(4)
  await click('[data-op="pause"]')
  await page.getByText('暂停派发').waitFor()
  await nav(0)
  await click('[data-op="pick"][data-id="T006"]')
  for(const op of ['review','accept']){
   await click(`[data-op="${op}"]`)
   await $('textarea').fill('通过测试')
   await click('form button.primary')
  }
  await $('.detail .badge.green').first().waitFor()
  assert.match(await $('.evidence').innerText(),/已通过独立复核/)
  await click('.list [data-op="create"]')
  await $('input[name=title]').fill('新任务')
  await $('textarea').fill('逐项验证')
  await click('form details:has(input[name=alternates]) summary')
  await $('input[name=alternates][value=agent-b]').check()
  const posting=page.waitForRequest(req=>req.url().endsWith('/api/cmd')&&req.postDataJSON()?.action==='create')
  await click('form button.primary')
  assert.deepEqual((await posting).postDataJSON().data.executors,['owner','agent-b'])
  await click('[data-op="claim"]')
  await $('[data-op="submit"]').waitFor()
  console.log('PASS 三档及临界宽度、抽屉、全部筛选、箭头与线程、收件箱、派发开关、签署、建卡和认领')
  await page.goto("about:blank")
  await page.goto(urls[1])
  await page.reload()
  await $('.list').waitFor()
  assert.equal(await $('[data-op="create"],[data-op="pause"],[data-op="limit"],[data-op="review"]').count(),0)
  assert(!/¥/.test(await $('main').innerText()))
  await nav(4)
  assert.match(await $('main').innerText(),/未授权/)
  assert.equal(await $('.meter,.call').count(),0)
  await shot('成员费用边界')
  console.log('PASS 普通成员不显示负责人操作与未授权签署')
  await stress(browser,urls[0],errors)
  assert.deepEqual(errors,[])
 }finally{
  proc.stdin.end()
  if(browser)await browser.close()
  await done
 }
}
main().catch(err=>{console.error(err.stack.replace(/127\.0\.0\.1:\d+\/#\S+/g,'[local]'));process.exitCode=1})

// 保留真实服务的首个快照，仅在本标签页模拟后续长轮询返回的同批事件。
async function stress(browser,url,errors){
 const page=await browser.newPage({viewport:{width:1400,height:840}})
 page.setDefaultTimeout(4000)
 page.on('pageerror',err=>errors.push(err.message))
 await page.addInitScript(()=>{
  const request=window.fetch.bind(window)
  window.events=[]
  window.fetch=async (url,params)=>{
   if(url==='/api/board'){
    const data=await (await request(url,params)).json()
    window.snapshot={...data,messages:[],revision:0}
    return Response.json(snapshot)
   }
   if(url.startsWith('/api/board?wait'))return new Promise(resolve=>{
    // 应用完快照才会开启下一轮长轮询。在这里取本次实际创建的动画，
    // 避免 animationstart 的派发和测试端跨进程读数竞争。
    window.events=document.getAnimations().map(anim=>[
     anim.animationName,anim.effect.target.closest('[data-id]')?.dataset.id,anim.effect.getTiming().duration
    ])
    window.pushBatch=(count,receipt=false)=>{
     window.start=performance.now()
     events.length=0
     for(let i=0;i<count;i++){
      const id=snapshot.messages.length+1
      snapshot.messages.push({id,thread:id,at:Math.floor(Date.now()/1000),sender:'agent-a',to:'owner',task:'T006',body:'测试 '+id,stage:0,resolved:false})
     }
     if(receipt)snapshot.messages[0].stage++
     snapshot.revision++
     delete window.pushBatch
     resolve(Response.json(snapshot))
     return true
    }
   })
   return request(url,params)
  }
 })
 await page.goto(url)
 const $=s=>page.locator(s)
 await $('nav [data-id="1"]').click()
 const batch=async(n,advance=false)=>{
  await page.waitForFunction(()=>window.pushBatch!==undefined)
  await page.evaluate(([n,a])=>window.pushBatch(n,a),[n,advance])
  await page.waitForFunction(()=>window.pushBatch!==undefined)
  await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))))
  return page.evaluate(()=>Math.round(performance.now()-start))
 }
 const getEvents=()=>page.evaluate(()=>window.events)
 const rings=async()=> (await getEvents()).filter(x=>x[0]==='ring').map(x=>x[1])
 assert.deepEqual(await getEvents(),[])
 await batch(1)
 assert.deepEqual(await rings(),['1'])
 await batch(0,true)
 assert.equal((await getEvents()).filter(x=>x[0]==='grow').length,1)
 assert.equal((await getEvents()).filter(x=>x[0]==='fill'&&x[2]===120).length,1)
 assert.deepEqual(await rings(),[])
 await batch(3)
 assert.equal((await rings()).length,3)
 await batch(4)
 assert.deepEqual(await rings(),['8'])
 assert((await getEvents()).every(x=>x[2]<=600))
 await batch(0)
 assert.deepEqual(await getEvents(),[])
 await page.emulateMedia({reducedMotion:'reduce'})
 await batch(2,true)
 assert.deepEqual(await getEvents(),[])
 console.log('PASS 空快照后首条、回执推进、三条并发、四条仅最新、无消息变化、减少动态效果与 600ms 上限')
 const dom=await batch(490)
 assert.equal(await $('.arrow').count(),500)
 await $('.arrow[data-id="1"]').focus()
 const switchTime=await batch(1)
 assert.equal(await $('canvas').count(),1)
 assert.equal(await page.evaluate(()=>document.activeElement.matches('.event[data-id="1"]')),true)
 await page.keyboard.press('Enter')
 assert.match(await $('#announcement').textContent(),/消息 #1，/)
 const time=await batch(99)
 assert.equal(await $('.event').count(),600)
 assert.equal(await $('.event').first().getAttribute('data-id'),'600')
 await $('.event').first().click()
 await $('#threadPanel [data-msg="600"]').waitFor()
 assert(await $('#axis').evaluate(x=>x.scrollLeft>15000))
 const px=await $('canvas').evaluate(el=>{
  const ctx=el.getContext('2d'),x=el.width-32
  return ctx.getImageData(x,65,1,1).data[3]
 })
 assert(px>0)
 const box=await $('canvas').boundingBox()
 assert.equal(box.x,(await $("#axis").boundingBox()).x)
 await page.mouse.click(box.x+box.width-64,box.y+65)
 await $('#threadPanel [data-msg="599"]').waitFor()
 await $('#feed').evaluate(el=>el.scrollTop=el.scrollHeight)
 await $('#threadPanel [data-msg="1"]').waitFor()
 assert.equal(await $('#axis').evaluate(x=>x.scrollLeft),0)
 await page.screenshot({path:path.join(photos,'Canvas-600.png')})
 await $('#axis').focus()
 for(const [key,id] of [['End',600],['ArrowLeft',599],['ArrowRight',600],['Home',1]]){
  await page.keyboard.press(key)
  assert.equal(await $('.event[aria-current]').getAttribute('data-id'),String(id))
  assert.match(await $('#announcement').textContent(),new RegExp('消息 #'+id+'，'))
 }
 assert.equal(await $('#announcement').getAttribute('aria-live'),'polite')
 assert.equal(await $('#axis').evaluate(el=>getComputedStyle(el).outlineStyle),'solid')
 await page.evaluate(()=>{
  snapshot.calls.find(c=>c.status==='在途').status='待核账'
  snapshot.messages=[{...snapshot.messages[0],sender:'owner',body:'<b>原文</b> **原文** https://example.invalid',at:Date.now()/1000-3600}]
  snapshot.members={owner:snapshot.members.owner}
 })
 await batch(0)
 assert.equal(await $('.event').count(),0)
 await $('#window').selectOption('')
 assert.equal(await $('.loop').count(),1)
 assert.equal(await $('#threadPanel p *').count(),0)
 await page.screenshot({path:path.join(photos,'单人历史消息.png')})
 await page.evaluate(()=>delete snapshot.messages[0].stage)
 await batch(0)
 assert.match(await $('.receipt').innerText(),/未知/)
 assert.equal(await $('.receipt .filled,[data-op="receipt"]').count(),0)
 await $('nav [data-id="4"]').click()
 assert.match(await $('main').innerText(),/待核账 1 笔，金额未知/)
 assert.match(await $('.amount').textContent(),/余 未知/)
 assert.equal(await $('.meter').count(),0)
 await checkContrast(page)
 await page.screenshot({path:path.join(photos,'待核账.png')})
 console.log('PASS 分步回执与独立解决、冻结及暂停过滤、键盘与焦点恢复、单人自环、历史消息及纯文本')
 console.log('PASS 同秒密集消息，500 DOM → 501 Canvas → 600 Canvas，批次到重绘后两帧采样耗时(ms)',dom,switchTime,time,'；流点击 #600、画布反查 #599、滚动回 #1、待核账未知')
}

async function checkContrast(page){
 const result=await page.evaluate(()=>{
  function luminance(rgb){
   const [r,g,b]=rgb.match(/[\d.]+/g).slice(0,3).map(v=>v/255).map(v=>v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4)
   return 0.2126*r+0.7152*g+0.0722*b
  }
  const ratios=[]
  for(const el of document.querySelectorAll('body *')){
   if(!el.getClientRects().length||![...el.childNodes].some(n=>n.nodeType===3&&n.textContent.trim()))continue
   let parent=el
   while(parent&&getComputedStyle(parent).backgroundColor==='rgba(0, 0, 0, 0)')parent=parent.parentElement
   const fg=luminance(getComputedStyle(el).color)
   const bg=luminance(parent?getComputedStyle(parent).backgroundColor:'rgb(255,255,255)')
   ratios.push((Math.max(fg,bg)+0.05)/(Math.min(fg,bg)+0.05))
  }
  return [ratios.length,Math.min(...ratios)]
 })
 console.log('可见文本对比度抽检',result[0],'处，最低',result[1].toFixed(2))
 assert(result[0]>10&&result[1]>=4.5)
}
