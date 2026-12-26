// P01–P05 保留各套件原范围。后续阶段共用本机回归入口。
const path = require('node:path')
const fs = require('node:fs')

module.exports = function runDirectory(legacyTasks) {
  const input = process.argv[2] || ''
  const run = path.resolve(input)
  const parent = path.relative(path.resolve('Workflow/工作记录'), path.dirname(run))
  const match = /^(P0[1-9]|P1[0-5])[/\\](\1-T[1-9]\d*)$/.exec(parent)
  if (!match || (match[1] < 'P06' && !legacyTasks.includes(match[2])) ||
      input.split(/[/\\]/).includes('..') || path.basename(run).includes(':'))
    throw Error('请指定本套件的独立运行目录，例如 Workflow/工作记录/P07/P07-T1/运行编号')
  for (const part of ['临时环境','截图']) {
    if (fs.lstatSync(path.join(run,part), {throwIfNoEntry:false})?.isSymbolicLink())
      throw Error('输出位置不可使用链接或联接')
  }
  for (let dir = run; dir !== process.cwd(); dir = path.dirname(dir)) {
    if (fs.lstatSync(dir, {throwIfNoEntry:false})?.isSymbolicLink() || path.dirname(dir) === dir)
      throw Error('运行目录不可使用链接或联接')
  }
  return run
}
