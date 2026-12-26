// 保留各套件原有的归档范围，P06 统一按调试记录编号归档。
const path = require('node:path')

module.exports = function runDirectory(legacyTasks) {
  const run = path.resolve(process.argv[2] || '.')
  const parent = path.relative(path.resolve('Workflow/工作记录'), path.dirname(run))
  const match = /^(P0[1-6])[/\\](\1-T[1-9]\d*)$/.exec(parent)
  if (match && (match[1] === 'P06' || legacyTasks.includes(match[2]))) return run
  throw Error('请指定本套件的独立运行目录，例如 Workflow/工作记录/P06/P06-T1/运行编号')
}
