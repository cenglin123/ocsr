# 本地运行与验证

OCSR 没有服务部署。这里的“运行”指在本机调用 OpenCode CLI，以及执行离线文档回归检查。

## 依赖

- Windows PowerShell；命令需兼容 Windows PowerShell 5.1。
- Python 3；现有验证脚本仅使用标准库。
- Node.js（仅 dsh 适配层回归需要；版本按所用 dsh 线选择，`engines.node` 要求来自 dsh 包：0.2.2 线为 `>=24.9.0`，0.3.0-rc.2 为 `^24.22.3 || >=26.13.1`；PATH 上的 node 可能是 v25.2.0 这类不满足 rc.2 声明的版本，此时用桌面内置 Node 24.22.3 复核，见下）。
- OpenCode CLI 及至少一个已配置、可用的模型 provider。

Windows launcher 通过 PowerShell `Add-Type` 加载内嵌的 Win32 Job helper，运行账号必须允许该操作与 Job 绑定；受限宿主或不兼容的外层 Job 导致失败时会在调用 OpenCode 前退出。Job 属于 launcher，不属于 dispatcher；不新增常驻服务或安装任务。实现见 `scripts/ocsr_launcher_job.cs`，生命周期边界见 [pitfalls.md](pitfalls.md)「opencode 常驻后台服务」。

## 基线检查

```powershell
opencode --version
opencode models
opencode run --help
python scripts/verify_ocsr_skill.py
```

模型可用性和 CLI 参数是实时环境事实。升级 OpenCode 后，应重新验证 `run`、`--dir`、`--continue`、`--session`、`--fork`、stdout 编码行为，以及 `--standalone` + `--session` 的组合续接。

## 运行诊断

launcher 以 UTF-8 接收原生 stdout，JSONL 写入 `run.log`；stderr 独立写入 `stderr.log`。文件为文本事件记录，不是逐字节网络抓包。不要重编码覆盖历史证据。

```powershell
python scripts/ocsr_dispatch.py diagnose --worker-dir <worker-dir>
python scripts/ocsr_dispatch.py diagnose --worker-dir <worker-dir> --session-db <opencode-v2-db>
python scripts/ocsr_dispatch.py session-id --worker-dir <worker-dir>   # 只读输出 session_id（编排层 instance 取用）
```

`diagnose` 只输出 JSON，不调用模型、不改 worker 文件。默认不访问数据库；需要原生元数据时显式传入路径，可用 `opencode debug paths` 在本机确认位置。watcher 可通过 `dispatch --diagnostic-session-db <opencode-v2-db>` 在检查点附加同样的元数据。读取使用 Python 标准库 `sqlite3`（须带 JSON 函数），仅支持已核对的 OpenCode v2 `session_message` schema；未知结构、锁或缺记录明确降级，不自动猜测路径或最新会话。查询只取精确绑定且不早于本次 launcher 启动的 assistant 状态/时间/工具输入长度，不取推理、工具输入/输出正文。

看门狗终止或总期限交回时保存 `<worker-dir>/diagnostic.json`；同份摘要进入 worker-state 与派发 ledger。`diagnostic_written` 记录写盘结果，写失败时 ledger 不声明文件存在，内嵌摘要仍保留。`last_phase` 是最后观测值，`phase_source`、`phase_observed_at`、`phase_age_seconds` 给出来源和时效；`event_age_seconds` 仅指 CLI 最后一条事件的年龄。时间观察值/年龄以秒计，原生 `created_at_ms`/`updated_at_ms` 以毫秒计，`last_event_timestamp` 保留 CLI 原值。`generation_pending` 不区分排队、生成、网络或未暴露的权限等待；`tool_call_streaming` 表示参数生成尚未完成，不能当作工具已执行。`assistant_step_complete` / `step_completed` 仅指该条 assistant 消息结束，与产物验收无关；已知活动工具状态优先。诊断不参与续期、重试、恢复资格和预算裁决。

CLI 的工具状态与快照共用同一提取规则。步骤边界不会清除最近未关闭的工具观测；阶段仍保留该工具事件的原始观测时间，不把边界时间当作工具心跳。较新的原生元数据可更新较旧的保留工具观测。没有工具记录用 `not_observed`，已记录但无法解释的状态用 `unknown`。

## 文档体系检查

```powershell
python scripts/audit.py check
git diff --check
git ls-files --eol | Select-String "w/crlf"
```

## dsh 适配层回归

```powershell
node --test tests/adapter/*.test.mjs
python -m pytest tests/test_dsh_adapter.py -q
```

`tests/adapter/*.test.mjs` 用 Node 内置 `node:test`，针对本机真实的 dsh 运行时做 13 项契约回归（安装版本门对 0.2.2/0.3 两条支持线的接受与拒绝边界含 includePrerelease 语义、真实 SkillRegistry 的 skill provider、真实 `ToolsService` + native root 下 `ocsr_dispatch` 注册（0.2.2 线无 `dsh-tool-registry-native`（自 0.2.3-alpha.3 引入）时该项按能力 skip，0.2.3-alpha.3+ 线缺包会失败）、真实 profile loader（`loadProfileDirectory`/`composeEntries`/`resolvePluginResource`）加载 bundle 并解析两个 entry、bundle patch entry 与 package exports 对齐、tool 定义与输出 schema、Config 只收窄语义、后台 job 输出环与状态映射、`job_kill` 的 killed 映射、jobs 缺失时的 code 5）。支持 0.2.2 线（0.2.2-rc.1+）与 0.3 线（0.3.0-rc.2+）：2026-12-15 实测 0.3.0-rc.2 宿主包 13 项全过（PATH Node v25.2.0 与桌面内置 Node v24.22.3 各一次）、0.2.2-rc.5 宿主包 12 passed + 1 skipped。默认自动探测（npm 全局 `@deepseek-ai/dsh/node_modules` > `~/.dsh/profiles/node_modules` > 常见全局路径），并用包自身 `engines.dsh` + 宿主 `semver`（`includePrerelease: true`）过滤候选；注意桌面 app 与全局 npm CLI 的版本可能不同步，复核桌面版时以运行中 Runtime 的 `getVersion` 为准，并用 `DSH_RUNTIME_ROOT` 指向从 `app.asar` 提取的宿主包临时副本。设置 `DSH_RUNTIME_ROOT` 会固定运行时并关闭自动探测（值不可用即整组 skip）。用桌面内置 Node 24.22.3 复核 rc.2：`$env:DSH_RUNTIME_ROOT='<rc2 提取目录的 node_modules>'; $env:ELECTRON_RUN_AS_NODE='1'; & $env:DSH_NODE_EXECUTABLE --test tests/adapter/adapter.test.mjs`（`DSH_NODE_EXECUTABLE` 为运行中的桌面可执行文件；须先设 `DSH_RUNTIME_ROOT`，否则自动探测会命中 PATH 全局 npm 的 0.2.2-rc.5；本机 PATH Node v25.2.0 不在 rc.2 `engines.node` 内）。`OCSR_REQUIRE_ADAPTER_TESTS=1` 只把整组 skip（无支持线运行时/无 Python）变成失败；按运行时能力跳过的单项（0.2.2 线的 native-root 项）不受该变量影响。Node 25 不接受目录参数，须传文件或 glob（等价 `npm run test:adapter`）。

`python -m pytest tests/ -q` 已包含 pytest 桥 `tests/test_dsh_adapter.py`：它枚举 `tests/adapter/*.test.mjs` 并逐个传给 node；本机找不到支持线运行时或 Node 时整组 skip，不视为失败（设 `OCSR_REQUIRE_ADAPTER_TESTS=1` 则整组 skip 改为失败）。适配契约见 [../refs/dsh-integration.md](../refs/dsh-integration.md)。

## 只读面板

```powershell
python scripts/ocsr_board.py            # 默认 127.0.0.1:8787，自动开浏览器
python scripts/ocsr_board.py --days 30  # 扩大派发目录扫描窗口（默认 7 天；0=全部）
```

面板是纯只读观察者：扫描派发目录下的 worker-state、session-binding、start.marker 与 `~/.ocsr/dispatch-log.jsonl`，不改派发、看门狗或遥测链路；面板自身可写文件仅 `~/.ocsr/board-groups.json`（`assignments` 手动分组 + `roots` 自定义扫描根）与 `~/.ocsr/board.lock`（单实例锁，退出时清除）。

- **筛选**：顶部状态 chips 点击直筛（再点取消）；状态下拉、模型下拉、关键字、时间窗（近 1h/今天/近 3 天/近 7 天/全部，按最近活动时间判定）；chip 计数跟随其余筛选条件（facet 口径）。遥测历史同样受时间/模型/关键字筛选。
- **排序与视图**：组内按启动时间倒序/正序/状态优先排序（默认时间倒序）；卡片/列表视图切换，列表含启动时间、模型、状态、时长、session 列，行内可展开详情、可拖动分组。失败卡片直接显示人性化原因（如「进程正常退出，但产物未落盘」对应遥测 exit_0_no_artifact；非零退出码、文件名不符等）。排序与视图偏好存 localStorage。卡片蓝色进度条：进行中为看门狗时间进度（已用时长占总期限比例），已结束/滞留为实际用时参考条（30 分钟封顶）——均与上下文占用无关，hover 有说明。
- **分组**：默认按 cwd（session-binding.json 的工作目录）分组，卡片可拖到其他组标题完成手动分组并持久化；组支持折叠/展开、聚焦单组、整组归档、组内默认 6 张 + 显示全部/收起。整组归档按工作目录持续生效（**该目录后续新派发也会被归档**），恢复入口在「已归档」视图；空手动组可在组标题「删除」清除其分配。折叠/隐藏/展开状态存浏览器 localStorage，手动分组存服务端配置。
- **扫描根管理**：默认 TEMP 恒被扫描；`--work-dir`（面板启动参数）是**追加**而非替换（可重复）；「⚙ 扫描目录」面板可在线增删自定义根（绝对路径、须存在；默认/CLI 根不可移除；失效目录以「已失效」列出且可移除）。此外驱动器在每次派发启动时把派发目录父目录登记到 `~/.ocsr/dispatch-roots.json`，面板自动并入（近 30 天、存在目录）——**任意 `--dispatch-root` 的派发无需手工加根即可见**。勿把超大目录（如 `C:\`）加为扫描根：扫描期间所有 `/api/state` 请求会阻塞。扫描根、分组与显示状态互不影响 OCSR 证据。
- **派发目录与 worker 执行目录解耦**：派发目录（launcher/日志/worker-state 等证据）默认放 TEMP，`--dispatch-root` 可显式指定其父目录；`--work-dir` 只作 worker 的执行目录（opencode 位置参数目录 + launcher 的 Set-Location，默认 dispatcher 当前目录）。要让 worker 在某个 git worktree 里改代码，用 `--work-dir <worktree>`（或在该目录启动 dispatcher），派发证据不会落进工作树。**opencode 只把 git 项目目录识别为工作目录**；非 git 目录会回退到 opencode 当前项目（实测：非 git 目录不生效，git worktree 正常）。注意同名参数在其他子命令里语义不同：`preflight`/`selftest` 的 `--work-dir` 是探测临时目录，与 dispatch 的执行目录无关。
- **轮询与缓存**：前端自适应轮询（有进行中 worker 时 5s，否则 15s），面板 meta 行显示「轮询 Xs · 缓存 10s」口径；服务端 `/api/state` 另有 10s 扫描缓存，TTL 内多个客户端轮询共享同一次扫描结果，「⟳ 刷新」按钮（`fresh=1` 参数）强制绕过缓存立即重扫并刷新缓存。
- **使用与退出**：按需启动（派发后想观察时），不必常驻；无浏览器打开时面板零请求、零 CPU（仅监听端口）。退出方式：工具栏「⏻ 退出」按钮（`/api/shutdown`，仅本机回环 + application/json，先回响应再异步关闭）；双击 `启动面板.bat` 时关闭控制台窗口即退出；重复启动会 KILL 旧实例同端口重启（含锁文件识别的跨端口单实例）；`--idle-timeout` 分钟无页面请求自动退出（默认 30，0=禁用）。性能：worker 目录按关键文件 mtime+size 指纹增量扫描（内容未变不重读）、dispatch-log 按偏移只解析新增行、目录名先纯字符串过滤再 IO（避免大 TEMP 下全量 stat）；服务端另有 10s TTL 扫描缓存，前端活跃 5s/空闲 15s 自适应轮询。
- **维护**：复制 session ID 与返工命令模板（含原模型与 `-rework` label 后缀，补全 prompt 文件与输出目录后执行；实际执行仍走 CLI）。归档工作流：单卡/整组归档、批量「归档已结束」（当前筛选下所有非进行中卡片）把卡片移出主视图；「已归档」视图只看已归档项，可单张或批量恢复。归档只写浏览器 localStorage，不删任何证据文件。目录扫描默认近 7 天窗口（`--days` 可调），更老的记录随窗口与 TEMP 清理自然退出主视图；遥测历史展示最近 200 条。运行状态以 watcher 落盘证据为准：越过 `total_deadline` 或进程已退出但未验收的条目显示为灰色「滞留」，不冒充进行中；非 `--watch` 派发的正常完成（state=launched + start.marker exit=0）也会落在「◌ 已退出·未验收」这一档，属正常完成但无验收证据，并非异常。遥测中的 error 会把徽章校正为失败，`stall:`（看门狗超时止损）/`killed:`（kill 操作本身失败，目标进程可能仍在运行）会把徽章校正为超时；总期限交回（hierarchical_report）时 dispatcher 写终态遥测 `reported:handoff_required`，对应 worker 徽章来自 worker-state 的 timed_out。超时/看门狗收口时遥测的 `artifact_bytes` 实为日志大小（dispatcher 实现），成功落盘时为产物大小。遥测归属以「同 label 按启动时间划分互不重叠区间」为前提：同 label 的后续运行须在同一扫描根内才归属准确；末位 worker 的归属区间无上界，属已知投影限制。

端口：8787 被旧面板实例占用时自动 KILL 旧实例后同端口重启（经 `/api/identity` 识别）；被其他程序占用时依次探测 8788..8797。Windows 上禁用 `SO_REUSEADDR`（它会允许强行绑定已占用端口，使占用探测失效）。

## Git hook

仓库使用 `.githooks/pre-commit` 检查 OCSR 回归脚本并在检测到治理文档变更时输出独立复查提醒。`core.hooksPath` 应指向 `.githooks`。
