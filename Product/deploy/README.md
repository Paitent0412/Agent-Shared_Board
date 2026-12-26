# 0.2-dev2 部署、回退与恢复指南

V0.1 的 1.0-rc3 原安装和备份保留原名。V0.2 使用独立数据副本和版本目录，旧备份只由原版工具恢复到新位置。回退时同时切回旧程序与对应数据，禁止混用。

0.2-dev2 启用新的双身份冻结证据。保留 0.2-dev1 的程序和原库，使用新数据目录进行验证。请按[接入指南](../接入指南.md#配置真实接入)在产品数据目录管理目的地和凭据引用。生效配置随数据备份，外部登录状态和环境变量需单独授权。切换版本前先停派并核清在途请求，切勿同时运行两个副本。

**发布说明草案**　个人版保留本机单用户入口，不安装节点服务脚本。交付版另有受信节点端口、按任务授权的文件传输和断线对账。两者都支持并排安装和离线备份。仅在本机隔离目录做过 rc2 → rc3 → rc2 配套数据演练。真实两机、干净目标机、无人值守接力和独立交接仍需验证。当前不建议对外发布。

实际验收请对照[双机与干净机实测](双机与干净机实测.md)。本机工作台的 Agent 专属入口只供本机使用，不能代替下文的节点证书。备份恢复后网页登记的宿主身份也将禁用，需负责人核对后编辑授权并重新签发。

## 安装一种形态

Windows、NTFS、Python 3.14.6 和本地浏览器。使用负责人核准的同版 Product 目录，保留 src、deploy 和 config 子目录，分别核对来源与文件摘要。程序、数据、备份、证书、受管项目各用独立目录，各形态分开。下例在包含 Product 的目录用 PowerShell 执行。替换路径，先建好项目根。不要把正式数据放进 Workflow 或产品源码。安装程序不会导入开发机配置。

```powershell
$tool = ".\Product\deploy\maintenance.py"
$mode = "personal"  # 交付版改为 lan，另用独立目录
$app = "D:\Board\$mode\app"
$data = "D:\Board\$mode\data"
$root = "D:\Projects\Sample"
python -I -B -X utf8 $tool install $mode $app
python -I -B -X utf8 $tool server $mode $app -- --data $data --root $root
```

安装成功输出版本和清单 SHA-256，另存至受保护的版本台账。每次用上面的 server 命令启动，维护工具按 current.json 核对活动版本全部文件。保护安装目录写权限，摘要无法防止程序和本地台账被同时替换。保留同版部署源。默认只有 owner，浏览器令牌只在本机使用。Ctrl+C 停止。个人版到此即可使用，拒绝打开含已登记节点的库。

## 交付版的权限与接入

仅适用于同一用户控制的受信内网。每台终端装 lan 版，各自使用本机路径。节点不需要中心数据库副本。每个项目单独启动中心监听器，使用固定私网 IPv4 和不同端口，默认只听回环。仅放行指定终端地址，不做公网转发。工作台 HTTP 不对局域网开放。

|主体|允许|边界|
|---|---|---|
|中心本机负责人|建卡、登记身份、授权、派发、撤销、审查、备份恢复|独占数据库和主机管理权限，管理命令无网络路由|
|已登记的单用户终端|同步本机租约与回执，读取当前清单输入，回传指定文件和正文|每台一个活动任务，无通用工作台令牌、模型调用、费用、决定或审批接口|
|未知、过期或撤销证书|不能领取、取件和回传|撤销不能擦除已取走的副本，仍须清理终端|

由受信管理员签发专用证书，密钥分别在本机生成并限制文件访问。各身份目录分别放 ca.pem、cert.pem、key.pem。中心证书用途 serverAuth，SAN 含连接地址的 IP，客户端用途 clientAuth，每机独立证书。双方只信任这套专用 CA，保管好 CA 私钥。先核对时钟、用途、证书有效期和指纹。禁止把私钥、身份目录或真实派发码放在项目、配置、日志、备份或仓库。

1. 启动交付版工作台，从中心控制台记下项目编号。以下命令在相应主机设置本机变量。先在终端读取证书指纹，经可信渠道交给中心核对。中心使用单独窗口开启服务。

```powershell
$project = "替换为中心项目编号"
$center = "127.0.0.1"  # 跨机时两端统一改为受信中心的私网 IPv4
$identity = "D:\Protected\ThisDevice"
python -I -B -X utf8 $tool lan lan $app -- fingerprint --identity $identity
python -I -B -X utf8 $tool lan lan $app -- serve --data $data --project $project --identity $identity --host $center --port 9443
```

2. 在中心用下方 admin 命令逐份执行 UTF-8 JSON。先登记终端身份，例如 `{"action":"member","actor":"terminal1","grant":"本次算式核对","seconds":3600}`。刷新工作台，在新卡的「执行与复核」指定执行者，在「可接手的执行者」勾选备选身份。使用已满足依赖、没有待确认变更、没有受管调度或集成写区的普通子卡。负责人仍负责父卡集成。
3. 按[授权样例](../config/节点授权样例.json)为每机填写 grant。计算输入摘要可用 `(Get-FileHash -Algorithm SHA256 -LiteralPath "$root\Workflow\input.txt").Hash.ToLowerInvariant()`。输入只允许项目 Workflow 内单个明确文件，输出只允许单个文件名，每件至多 2 MiB。使用正斜杠，不允许路径穿越、链接或硬链接。节点上报与授权都要满足软件和算力下限，工具和数据标签须包含任务所需项。标签是管理员许可与终端自报，不能约束终端上其他程序。
4. admin 和 client 分别在中心、终端执行，每步更新各自的请求文件。终端工作目录先建好，每次新领取使用空目录。对派发和同步返回的会话、派发码按敏感信息保管。

```powershell
python -I -B -X utf8 $tool lan lan $app -- admin --data $data --project $project --request .\admin.json
python -I -B -X utf8 $tool lan lan $app -- client --host $center --port 9443 --project $project --identity $identity --workspace .\work --request .\client.json
```

|顺序|请求 JSON 示例和判断|
|---|---|
|终端 sync| `{"action":"sync","session":"本次真实会话编号","software":["math"],"compute":3}`。每隔小于 timeout 的时间重复，建议每 30 秒同步一次，样例离线阈值 90 秒。客户端是单次命令，无自动续租|
|中心 assign| `{"action":"assign","node":"N1","task":"T002","seconds":600}`。终端再次 sync，从 jobs 取本次的 task、session、epoch、code。心跳不会延长派发截止时间|
|终端 fetch| `{"action":"fetch","task":"T002","session":"本次真实会话编号","epoch":1,"code":"本次派发码"}`。使用实际代次。校验后独占写入工作目录下的 Workflow/input.txt。按核准方式处理，将结果置于 work/answer.txt|
|终端 submit| `{"action":"submit","task":"T002","session":"本次真实会话编号","epoch":1,"code":"本次派发码","input_sha256":"取件返回的sha256","path":"answer.txt","body":"核对结论"}`。服务端复核原件和回传摘要，文件按卡号及代次写入 Workflow/节点成果，随后冻结待审查|
|中心 status / revoke| `{"action":"status"}` 查看本项目 jobs、audit 和 denied，仅本机可读。`{"action":"revoke","node":"N1"}` 撤权并释放任务。重新授权使用新节点名和新证书|

断线时终端停止写入，重连先 sync 查回执。若已收到成果，核对摘要即可。响应丢失时可以原会话重送相同提交，改动过的提交会被拒。中心重启后用同一数据库和证书开启监听，检查 status。服务定期清理超时租约，也可用 `{"action":"sweep"}`。确认旧租约消失、无未核清外部动作后，给已授权备用终端重新 assign。旧代次无权写入。决定或输入变化后先撤销旧授权，重新核对任务与通知，需要时新建子卡。事务失败可能遗留未登记文件，按台账和摘要隔离核查，严禁直接采纳。TLS 握手失败时先查证书与地址，应用层拒绝查 denied。

## 离线备份、升级和回退

1. 先停工作台、中心及所有写入程序，封存外部调用台账。核对各项目与配置清单。备份包含数据库、data/config、各项目完整 Workflow 和其他有效登记成果，不包含其余仓库文件、外部工具和凭据。配置仅存引用。备份含项目私有内容，需在受控离线介质保管。文件扩展名检查不能替代人工清查。
2. 用当前版本的维护工具运行以下命令。目标须是不存在的新目录。记录备份清单摘要并与备份分开保存。原项目其他文件另行归档。核对完整性后再做升级。

```powershell
$bundle = "E:\Protected\personal-before"
python -I -B -X utf8 $tool backup $mode $data --target $bundle
$stamp = "替换为备份命令输出的sha256"
python -I -B -X utf8 $tool verify $mode $bundle --sha256 $stamp
$dest = "D:\Recovered\new"
python -I -B -X utf8 $tool restore $mode $bundle --target $dest --sha256 $stamp
```

3. 升级用新版本工具执行 install，原版本保留。仅在数据兼容时读原库。先验证任务、签署、项目映射、文件摘要和隔离。失败即停机，保留失败现场，使用原程序摘要和版本切回。以下示例需本地已有 rc2 和同版备份。

```powershell
python -I -B -X utf8 $tool activate $mode $app --version 1.0-rc2 --sha256 "原程序清单摘要"
```

4. 用**生成备份的版本**执行 verify 和 restore。按返回映射从新目录启动，例如 `--data "$dest\data" --root "$dest\projects\0"`。缺件、篡改、形态不符或目标已存在时停止，找回核准副本，不从其他项目拼接。不要单搬数据库或改动根目录映射。
5. 恢复后项目暂停，旧执行权、派发队列和节点失效。核对原外部台账，已发送项转待核账，未发送预留核销。旧快照之后发生的动作须另行查证。重新接入凭据、换证授权、核对差异后才可解除暂停和重新派发。禁止新旧库同时运行。
