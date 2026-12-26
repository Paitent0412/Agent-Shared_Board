/* From the repository root: node Product/tests/file_source.cjs <P01-T4 run directory> */
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { chromium } = require('playwright')

const root = path.resolve('Workflow/工作记录')
const run = path.resolve(process.argv[2] || '.')
assert.ok(['P01/P01-T4','P01/P01-T5','P02/P02-T4','P03/P03-T4','P04/P04-T4','P05/P05-T4'].some(t=>path.dirname(run)===path.join(root,t)), '请指定一次独立运行目录')
const work = path.join(run, '临时环境')
fs.mkdirSync(work, { recursive: true })
const temp = fs.mkdtempSync(path.join(work, 'browser-'))
process.env.TEMP = process.env.TMP = temp
const source = '文档 <a href="#source-probe">说明</a> & "备注" \'原始\''
const fixture = [
  "import sys; assert sys.version_info[:3]==(3,14,6)",
  "sys.path.insert(0,'Product/src')",
  "from server import Board, Service",
  "from pathlib import Path",
  "from client import Client",
  "import threading",
  "work=Path(sys.argv[1]); root=work/'project'; root.mkdir()",
  "(root/'result.txt').write_text('test', encoding='utf8')",
  "b=Board(work/'data'); b.register('demo',root)",
  "s=Service(b,'demo'); threading.Thread(target=s.serve_forever,daemon=True).start()",
  "client=Client(s.url,s.issue('owner','writer'))",
  "task=client.send('create', title='来源转义')['task']",
  "epoch=client.send('claim',task)['epoch']",
  "client.send('file',task,epoch=epoch,path='result.txt',source=sys.argv[2])",
  "assert client.read()['files'][0]['source']==sys.argv[2]",
  "print(s.url+'/#'+s.issue('owner','reader'),flush=True)",
  "sys.stdin.readline(); s.shutdown(); s.server_close()"
].join('\n')

async function main() {
  const proc = spawn('python', ['-I','-B','-X','utf8','-c',fixture,temp,source],
    {windowsHide:true,stdio:['pipe','pipe','inherit']})
  const done = once(proc,'exit')
  let browser
  try {
    const url = await Promise.race([
      once(proc.stdout,'data').then(([data])=>data.toString().trim()),
      done.then(()=>{throw Error('本机服务初始化失败')})
    ])
    browser = await chromium.launch({channel:'chrome',headless:true})
    const page=await browser.newPage()
    page.setDefaultTimeout(6000)
    await page.goto(url)
    for (let i=0;i<2;i++) {
      if(i) await page.reload()
      await page.locator('.evidence').waitFor()
      const info = page.locator('.evidence .entry p.muted')
      await info.waitFor()
      assert.equal(await info.locator('*').count(),0)
      assert.equal(await page.locator('a[href="#source-probe"]').count(),0)
      assert.ok((await info.textContent()).endsWith(source))
    }
    console.log('PASS Python 3.14.6 / Chrome · API 原文往返，首次展示和刷新后文本一致，来源子元素及链接均为 0')
  } finally {
    proc.stdin.end()
    if(browser) await browser.close()
    await done
  }
}
main().catch(error=>{console.error(error.message.split('Call log:')[0]);process.exitCode=1})
