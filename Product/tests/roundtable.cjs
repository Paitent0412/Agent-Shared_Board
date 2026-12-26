/* 从项目根运行 node Product/tests/roundtable.cjs <P04-T4 运行目录> */
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path')
const {once}=require('node:events'),{spawn}=require('node:child_process')
const {chromium}=require('playwright')
const fixture=String.raw`
import sys,json,threading
from pathlib import Path
assert sys.version_info[:3]==(3,14,6)
sys.path.insert(0,"Product/src")
from board import Board,member
from server import Service
work=Path(sys.argv[1])
root=work/"project"
root.mkdir()
b=Board(work/"data")
b.register("demo",root,{"B":member(grant="本机测试")})
b.apply("demo","owner","create",dict(title="选择单位",executors=["owner","B"]))
with Service(b,"demo") as s:
    threading.Thread(target=s.serve_forever,daemon=True).start()
    print(json.dumps([s.url+"/#"+s.issue(a,a) for a in ("owner","B")]),flush=True)
    sys.stdin.readline()
    s.shutdown()
`
async function main(){
 const dir=path.resolve(process.argv[2]||'.')
 assert.ok(['P04/P04-T4','P05/P05-T4'].some(t=>path.dirname(dir)===path.resolve('Workflow/工作记录',t)))
 const temp=path.join(dir,'临时环境')
 const photos=path.join(dir,'截图')
 for(const d of [temp,photos])fs.mkdirSync(d,{recursive:true})
 const work=fs.mkdtempSync(path.join(temp,'roundtable-'))
 process.env.TEMP=process.env.TMP=work
 const child=spawn('python',['-I','-B','-X','utf8','-c',fixture,work],
     {windowsHide:true,stdio:['pipe','pipe','inherit']})
 const end=once(child,'exit')
 let browser
 try{
  const urls=await Promise.race([once(child.stdout,'data').then(([x])=>JSON.parse(String(x))),
    end.then(()=>{throw Error('服务启动失败')})])
  browser=await chromium.launch({channel:'chrome',headless:true})
  const errors=[]
  const pages=[]
  const click=(p,op)=>p.locator('[data-op="'+op+'"]').first().click()
  const tab=(p,name)=>p.locator('.tabs').getByText(name,{exact:true}).click()
  for(const url of urls){
   const p=await browser.newPage({viewport:{width:1280,height:860}})
   p.setDefaultTimeout(5000)
   p.on('pageerror',e=>errors.push(e.message))
   await p.goto(url)
   await p.locator('nav [data-id="3"]').click()
   await tab(p,'圆桌')
   pages.push(p)
  }
  const [a,b]=pages
  async function form(p,op,fields){
   await click(p,op)
   for(const [key,v] of Object.entries(fields))await p.locator('#form [name="'+key+'"]').fill(v)
   await p.locator('#form button.primary').click()
   await p.locator('#modal').waitFor({state:'hidden'})
  }
  await form(a,'convene',{topic:'交接时沿用米还是厘米？',budget:'4'})
  await form(a,'opinion',{body:'米 <b>不可执行</b>',basis:'原始量纲'})
  await b.locator('[data-op="opinion"]').waitFor()
  assert.doesNotMatch(await b.locator('main').innerText(),/原始量纲/)
  await form(b,'opinion',{body:'厘米',basis:'展示精度'})
  await form(a,'challenge',{body:'换算如何校对？',basis:'原始量纲'})
  await form(b,'challenge',{body:'是否保留原值？',basis:'可追溯'})
  await form(a,'minutes',{consensus:'保留原始数值',dispute:'显示单位',basis:'来源',items:'B|补充换算示例'})
  await a.getByText(/补充换算示例/).waitFor()
  await a.screenshot({path:path.join(photos,'圆桌.png'),fullPage:true})
  await tab(a,'决定')
  await click(a,'approve')
  await a.getByText('未采纳',{exact:false}).waitFor()
  await tab(a,'有效记忆')
  await a.locator('#matches .paper').waitFor()
  await form(a,'withdraw',{reason:'仅测试撤回'})
  await a.getByText('没有匹配的知识').waitFor()
  await click(a,'past')
  await a.locator('#form').getByText(/已撤回/).waitFor()
  await click(a,'close')
  await tab(a,'只读回放')
  await click(a,'play')
  await a.locator('#report').getByText(/显示单位/).waitFor()
  for(const text of ['结案通过率','尝试通过率','已取消 0','已阻塞 0','其他未结 1','合计历时']){
   assert.ok((await a.locator('#report').innerText()).includes(text),text)
  }
  assert.equal(await a.locator('#report p b').filter({hasText:'不可执行'}).count(),0)
  await a.screenshot({path:path.join(photos,'只读回放.png'),fullPage:true})
  await a.setViewportSize({width:360,height:800})
  assert.equal(await a.evaluate(()=>document.body.scrollWidth),360)
  assert.deepEqual(errors,[])
  console.log('PASS Chrome',browser.version(),'双身份盲交、质询、纪要、单选、撤回、历史、回放及窄屏')
 }finally{
  child.stdin.end()
  if(browser)await browser.close()
  const [rc]=await end
  assert.equal(rc,0)
 }
}
main().catch(e=>{console.error(e);process.exitCode=1})
