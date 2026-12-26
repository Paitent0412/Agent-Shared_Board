/* node Product/tests/dispatch.cjs <P03-T4 运行目录> */
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path')
const {once}=require('node:events'),{spawn}=require('node:child_process')
const {chromium}=require('playwright')
async function main(){
 const dir=path.resolve(process.argv[2]||'.')
 assert.ok(['P03/P03-T4','P04/P04-T4','P05/P05-T4'].some(t=>path.dirname(dir)===path.resolve('Workflow/工作记录',t)))
 const temp=path.join(dir,'临时环境')
 fs.mkdirSync(temp,{recursive:true})
 const work=fs.mkdtempSync(path.join(temp,'runner-'))
 process.env.TEMP=process.env.TMP=work
 const child=spawn('python',['-I','-B','-X','utf8','Product/tests/dispatch_fixture.py',work],
    {windowsHide:true,stdio:['pipe','pipe','inherit']})
 const end=once(child,'exit')
 let browser
 try{
  const url=await Promise.race([once(child.stdout,'data').then(([v])=>String(v).trim()),
      end.then(()=>{throw Error('服务启动失败')})])
  browser=await chromium.launch({channel:'chrome',headless:true})
  const page=await browser.newPage({viewport:{width:1440,height:900}})
  page.setDefaultTimeout(5500)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.goto(url)
  const click=sel=>page.locator(sel).first().click()
  const enqueue=async()=>{
   await click('[data-op="enqueue"]')
   await click('#form button.primary')
  }
  await enqueue()
  await page.locator('.evidence').getByText('下一步 · 乘 4').waitFor()
  assert.equal(await page.locator('[data-op="claim"]').count(),0)
  await click('.detail .more summary')
  await click('[data-op="handoff"]')
  await page.locator('#form textarea').fill('由接班人完成余下计算')
  await click('#form button.primary')
  await enqueue()
  await page.locator('[data-op="review"]').first().waitFor()
  await click('nav [data-id="4"]')
  assert.equal(await page.locator('.call').count(),2)
  assert.match(await page.locator('main').innerText(),/估算/)
  assert.deepEqual(errors,[])
  console.log('PASS Chrome',browser.version(),'本机离线入队、检查点、撤权、接力、提交、两笔结算')
 }finally{
  child.stdin.end()
  if(browser)await browser.close()
  const [rc]=await end
  if(rc)process.exitCode=1
 }
}
main().catch(e=>{console.error(e.message.replace(/127\.0\.0\.1:\d+\/#\S+/g,'[local]'));process.exitCode=1})
