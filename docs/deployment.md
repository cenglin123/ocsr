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
python scripts/check_agent_text.py
git diff --check
git ls-files --eol | Select-String "w/crlf"
```

`check_agent_text.py` 的每一项都替代了一条或一组原本写在 AGENTS.md / docs 里的 prose 规则；规则清单见 `docs/audit-checklist.md`。

## dsh 适配层回归

```powershell
node --test tests/adapter/*.test.mjs
python -m pytest tests/test_dsh_adapter.py -q
```

`tests/adapter/*.test.mjs` 用 Node 内置 `node:test`，针对本机真实的 dsh 运行时做 13 项契约回归（安装版本门对 0.2.2/0.3 两条支持线的接受与拒绝边界含 includePrerelease 语义、真实 SkillRegistry 的 skill provider、真实 `ToolsService` + native root 下 `ocsr_dispatch` 注册（0.2.2 线无 `dsh-tool-registry-native`（自 0.2.3-alpha.3 引入）时该项按能力 skip，0.2.3-alpha.3+ 线缺包会失败）、真实 profile loader（`loadProfileDirectory`/`composeEntries`/`resolvePluginResource`）加载 bundle 并解析两个 entry、bundle patch entry 与 package exports 对齐、tool 定义与输出 schema、Config 只收窄语义、后台 job 输出环与状态映射、`job_kill` 的 killed 映射、jobs 缺失时的 code 5）。支持 0.2.2 线（0.2.2-rc.1+）与 0.3 线（0.3.0-rc.2+）：2026-12-15 实测 0.3.0-rc.2 宿主包 13 项全过（PATH Node v25.2.0 与桌面内置 Node v24.22.3 各一次）、0.2.2-rc.5 宿主包 12 passed + 1 skipped。默认自动探测（npm 全局 `@deepseek-ai/dsh/node_modules` > `~/.dsh/profiles/node_modules` > 常见全局路径），并用包自身 `engines.dsh` + 宿主 `semver`（`includePrerelease: true`）过滤候选；注意桌面 app 与全局 npm CLI 的版本可能不同步，复核桌面版时以运行中 Runtime 的 `getVersion` 为准，并用 `DSH_RUNTIME_ROOT` 指向从 `app.asar` 提取的宿主包临时副本。设置 `DSH_RUNTIME_ROOT` 会固定运行时并关闭自动探测（值不可用即整组 skip）。用桌面内置 Node 24.22.3 复核 rc.2：`$env:DSH_RUNTIME_ROOT='<rc2 提取目录的 node_modules>'; $env:ELECTRON_RUN_AS_NODE='1'; & $env:DSH_NODE_EXECUTABLE --test tests/adapter/adapter.test.mjs`（`DSH_NODE_EXECUTABLE` 为运行中的桌面可执行文件；须先设 `DSH_RUNTIME_ROOT`，否则自动探测会命中 PATH 全局 npm 的 0.2.2-rc.5；本机 PATH Node v25.2.0 不在 rc.2 `engines.node` 内）。`OCSR_REQUIRE_ADAPTER_TESTS=1` 只把整组 skip（无支持线运行时/无 Python）变成失败；按运行时能力跳过的单项（0.2.2 线的 native-root 项）不受该变量影响。Node 25 不接受目录参数，须传文件或 glob（等价 `npm run test:adapter`）。

`python -m pytest tests/ -q` 已包含 pytest 桥 `tests/test_dsh_adapter.py`：它枚举 `tests/adapter/*.test.mjs` 并逐个传给 node；本机找不到支持线运行时或 Node 时整组 skip，不视为失败（设 `OCSR_REQUIRE_ADAPTER_TESTS=1` 则整组 skip 改为失败）。适配契约见 [../refs/dsh-integration.md](../refs/dsh-integration.md)。

## 只读面板（操作要点）

```powershell
python scripts/ocsr_board.py            # 默认 127.0.0.1:8787，自动开浏览器
python scripts/ocsr_board.py --days 30  # 扩大派发目录扫描窗口（默认 7 天；0=全部）
```

派发后（`ocsr_dispatch.py` 或 `ocsr_org.py` 均同）用自定义运行根目录时一并传 `--work-dir` / `--org-root`。面板纯只读：只扫 worker-state、session-binding、start.marker 与 `~/.ocsr/dispatch-log.jsonl`；自身可写文件仅 `~/.ocsr/board-groups.json` 与 `~/.ocsr/board.lock`。`--work-dir` 是**追加**扫描根而非替换；勿把超大目录加为扫描根（扫描期间 `/api/state` 阻塞）。退出：工具栏「⏻ 退出」、关闭 `启动面板.bat` 控制台窗口、或 `--idle-timeout` 分钟无请求自动退出（默认 30，0=禁用）。端口被其他程序占用时依次探测 8788..8797。功能说明见 [README.md](../README.md#只读面板)。

**派发目录与 worker 执行目录解耦**：派发证据（launcher/日志/worker-state）默认放 TEMP，`--dispatch-root` 可指定其父目录；`--work-dir` 只作 worker 的执行目录（默认 dispatcher 当前目录），证据不落进工作树。要让 worker 在 git worktree 里改代码，用 `--work-dir <worktree>`。**opencode 只把 git 项目目录识别为工作目录**，非 git 目录回退到 opencode 当前项目。`preflight`/`selftest` 的同名 `--work-dir` 是探测临时目录，语义不同。面板自动并入驱动器登记的 `~/.ocsr/dispatch-roots.json`，任意 `--dispatch-root` 的派发无需手工加根。

## Git hooks

`git config core.hooksPath .githooks` 启用。`pre-commit`：拒绝直提 `main`（`OCSR_ALLOW_MAIN_COMMIT=1` 豁免）、跑 `verify_ocsr_skill.py` 与 `check_agent_text.py`、阻断空白错误与 CRLF。`commit-msg`：变更加载体（`AGENTS.md`/`SKILL.md`/`refs/`）需 ≥3 条、其他治理面需 ≥1 条 `Reviewed-By: fresh-context/<provider/model>`（`OCSR_SKIP_REVIEW_GATE=1` 应急豁免）。
