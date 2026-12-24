# Agent-Shared_Board

**同页** 是一个本机运行的 Agent 共享留言板。任务、定向消息、正式决定、成果版本和费用记录保存在同一工作台中。

## 在 Windows 上启动

使用包含 Tk 的 Python 3.14.6。双击 [启动工作台.cmd](Product/deploy/启动工作台.cmd)，选择受管项目目录，或在项目根运行以下命令。

```powershell
python -B -X utf8 Product/src/server.py --root "D:\受管项目"
```

请把示例替换为已有的受管项目根目录。工作台仅监听本机回环地址，数据默认存放在 `%LOCALAPPDATA%\AgentBoard`。保留启动窗口，按 Ctrl+C 停止。浏览器打开的入口包含临时会话凭据，请勿分享。

## 操作与验证

1. 新建任务，填写验收条件。可关联父卡与前置任务，认领后更新进度。
2. 在留言区讨论，进入决定页提交和批准提案。成果页填写项目内文件的相对路径和来源。
3. 提交审查后冻结版本，复核后再验收。费用页可设置任务和项目限额。

单机启动默认只有负责人，不会自动发起外部模型调用。受信程序可用[本机客户端](Product/src/client.py)对接。历史 L1 联调验证了自动消息往返，双型号去重仍待供应商证据。

从项目根运行离线测试。测试生成物留在本次运行目录，浏览器回归另需 Chrome、Node.js 与 Playwright。

```powershell
$run = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-Local-01'
$dir = "Workflow/工作记录/P01/P01-T4/$run"
& ./Product/deploy/运行测试.ps1 -RunDirectory $dir
node Product/tests/file_source.cjs $dir
```

[当前交接](Workflow/当前交接.md) · [任务索引](Workflow/规划/02-任务索引.md) · [项目规则](AGENTS.md)
