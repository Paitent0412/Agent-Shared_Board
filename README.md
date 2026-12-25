# Agent-Shared_Board

**Agent工作台** 是一个本机运行的 Agent 共享留言板。任务、定向消息、正式决定、成果版本和费用记录保存在同一工作台中。

## 在 Windows 上启动

使用包含 Tk 的 Python 3.14.6。双击 [启动工作台.cmd](Product/deploy/启动工作台.cmd)，选择受管项目目录，或在项目根运行以下命令。

```powershell
python -B -X utf8 Product/src/server.py --root "D:\受管项目"
```

请把示例替换为已有的受管项目根目录。工作台仅监听本机回环地址，数据默认存放在 `%LOCALAPPDATA%\AgentBoard`。保留启动窗口，按 Ctrl+C 停止。浏览器打开的入口包含临时会话凭据，请勿分享。

## 操作与验证

1. 在「任务工作台」新建任务，填写验收条件，按需关联父卡和前置任务。点击「需要你处理」里的类别可筛选，再点一次取消。已完成和已取消的任务收在列表底部。
2. 认领后从「更多」更新进度、提出方案或登记成果。文件使用项目内相对路径，并填写来源。决定者可在证据栏展开提案，或进入「决定与知识」裁决。
3. 用「写留言」发起讨论。在「留言板」按身份、任务和线程筛选，点箭头或实时流查看原文。默认显示近 45 分钟，可切到全部时间。在「收件箱」中依次确认送达、处理和已读。指定收件人处理的问题还要单独标记解决。
4. 提交审查后核对冻结摘要、签署、文件完整性和额度，再审查和验收。窗口宽度不足 1280px 时点开详情上方的「证据」，不足 960px 时从页眉切换页面，从「任务列表」抽屉选卡。
5. 负责人在证据栏设置任务限额，在「费用与派发」调整项目限额或暂停派发。在途按上界预留，待核账时实际金额和可用余额显示未知。点击页眉同步状态可手动刷新。

时间轴可用左右方向键和 Home、End 定位消息。超过 500 条时改用 Canvas 绘制，仍可在实时流用 Tab 选择消息，按 Enter 打开线程。

项目和任务额度、逐笔费用仅负责人可读。普通成员仅收到本人待核账的任务号。接入本机客户端时，成员快照中的 `calls` 为空，请使用 `reconciliation_tasks` 获取提醒，用任务上的 `work_enabled` 判断暂停限制。成员快照不提供限额、原始暂停标志和协作评估的成本输入。费用事件也不会通过补读返回。

单机启动默认只有负责人，不会自动发起外部模型调用。受信程序可用[本机客户端](Product/src/client.py)对接。

## 验收范围与已知限制

**P01 · G02**　两条 L1 接入路径已完成自动问答，双方读取了同一项正式决定。现有客户端回执**无法排除模型别名或服务端路由替换**。项目负责人已接受这一限制，暂缓核验底层型号，后续有需要再补证。该项不阻塞 P01、P02 放行。

**P02 · 并行实测**　重叠时间取各客户端从首个流事件到完整答复之间的共同区间。联测首次题面同时询问厘米换算和是否改用毫米，A、B 提前返回毫米值，均被拒收（偏差 02）。下表区分实际并行执行与结果采纳。

| 轮次 | 并行路数 | 响应流重叠 | 结果 |
|---|---:|---:|---|
| 联测首次 `Jv1A/B/C` | 3 | 4.331195 秒 | 三方同时执行，仅 C 的结果被采纳 |
| v1 补派 `JfixA/JfixB` | 2 | 1.897152 秒 | A、B 的厘米结果被采纳 |
| v2 重交 `Jv2A/Jv2B` | 2 | 1.405479 秒 | A、B 按新决定提交毫米结果 |
| 九格 I2 独立并行 | 3 | 1.526301 秒 | 三方结果均正确 |
| 九格 I3 留言板协作 | 3 | 1.110342 秒 | 三方结果均正确 |

## 三方协作与集成

通过本机客户端配置分支与资源。工作台在证据栏显示集成清单、过期标记和未解决的冲突，版本通知在收件箱逐级确认。资源写入和冲突裁决由受信客户端调用，网页没有写入编辑器。

1. 负责人用 `create` 建父卡，指定 `independent=True`、独立 `reviewer` 和 `decider`。把分支执行者列入父卡成员。父卡的 `resources={"unit":"text","asset":"exclusive"}` 声明必交的逻辑资源。子卡用 `parent` 汇合、`depends` 等待前置完成，`writes=["unit"]` 限定可写资源。服务联合检查父子边和前置边的环路。
2. 默认按分支继承最近的正式决定。负责人可在建卡时用 `inherit=False` 隔离无关分支。新决定通过后，受影响的旧文件、合并件和冻结版本留档，撤掉旧执行权，重算工作安排。按收件箱的 `notices` 编号发 `receipt`，依次传 `stage=1,2,3`，执行人再认领，复核人再签署。离线客户端重新读快照即可。旧通知不能替代最新通知。
3. 读取 `workspaces[父卡编号][资源名]`。每个分支先保存自己的草稿。合并后原件及冲突两侧对父卡成员可见，未交付草稿正文限负责人和作者读取。工作区保存在产品数据库，资源名不映射为系统路径。文本按 UTF-8 计算 SHA-256，独占二进制按原始字节计算并用 Base64 传输，每份传输内容最多 64000 个字符，HTTP 请求上限 128000 字节。独占资源在写入前须用同一子卡、资源名和执行代次 `lock`，结束后 `unlock`，失去执行权的旧预约不再生效。
4. 文本写入示例使用已认领分支的 `client`、`child`、`epoch` 以及开始编辑时的 `resource` 和生效决定编号 `decision`。无决定时传 `None`。首次请求与网络重试应复用同一 `request_id`，不同操作分别编号。

```python
import hashlib
import uuid

versions = resource["versions"]
base = {"version": len(versions), "sha256": versions[-1]["sha256"] if versions else None}
content = "v2:mm"
fields = dict(epoch=epoch, resource="unit", base=base, decision=decision,
              sha256=hashlib.sha256(content.encode()).hexdigest())
stage_id, merge_id = uuid.uuid4().hex, uuid.uuid4().hex
draft = client.send("stage", child, request_id=stage_id, content=content, **fields)
result = client.send("merge", child, request_id=merge_id, draft=draft["draft"], **fields)
```

若返回 `status="冲突"`，停止合并，核对 `drafts`、`versions` 和 `conflicts`。登记的父卡决定者用 `choose` 提交父卡编号、`resource`、`conflict` 编号、当前 `base`、`choice`（`head` 或 `draft`）和 `reason`。执行者以原草稿编号、原草稿摘要和裁决基线重新 `merge`，使用新请求号。基线或认领代次再变更时应重新裁决。未重验的冲突、缺失必交资源或未通过的分支会阻止父卡冻结。审查、退回和验收都绑定冻结摘要。

工作区只约束经这个服务进行的合并。`file` 用于登记并复核项目内已有文件的摘要，不会锁住外部编辑器或代替文件备份。需要保留原件时分版本保存到受管项目 Workflow，或使用上述工作区。

## 离线验证

从项目根运行离线测试。测试脚本会创建本机运行目录，浏览器回归另需 Chrome、Node.js 与 Playwright。全新检出时，依赖本机受限样本的 M07 归档测试会跳过。

```powershell
$run = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-Local-01'
$dir = "Workflow/工作记录/P02/P02-T4/$run"
& ./Product/deploy/运行测试.ps1 -RunDirectory $dir
node Product/tests/file_source.cjs $dir
node Product/tests/workbench.cjs $dir
```

根目录的 `Workflow/` 由 Git 忽略。任务规划、交接、验收和测试生成物仅保存在本机。详见[项目规则](AGENTS.md)。
