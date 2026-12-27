# 派发操作模板与通道选择判据 — 详细参考

> 本文件由 [`SKILL.md`](../SKILL.md) 委托，收纳并发、脱管、失败看护与可复制命令的详细操作；不得放宽主文件的证据边界。预算与每 worker 尝试上限以驱动器硬校验（`MAX_ATTEMPTS`、预算门）为准；非沙箱边界见 [`docs/pitfalls.md`](../docs/pitfalls.md)「安全边界」。

## 通道选择判据（OCSR vs 框架原生子代理）

**通道选择判据**（某角色用 OCSR 还是框架原生子代理）：不枚举任务类型，按两条通用原则判断——本判据假设已通过主文件的「不要派发」判断，仅在选通道时生效——(a) **角色的价值来源**：评审的价值在跨 family 覆盖以规避同族盲区（`opencode run` 可跨厂商选模型、且天然全新上下文 → 评审类角色默认走 OCSR）；修复的核心价值在规格执行精度——确定性修复（规格逐字、验收客观）与通道无关；但修复含判断成分、或修复者与原作者同族时，跨族 executor 有规避共同盲区的价值（参照 converge 模型分层：确定性规格 + 用户授权 + 确定性验收是换通道/降档的安全前提）。(b) **协议成本与模型成本的双侧账本**：自足 prompt + 产物回收 + 看门狗是固定协议开销，任务越小占比越高；另一侧是模型档位——原生 executor 默认 inherit 主模型（验收链短但贵），OCSR 执行档便宜一个量级（验收链长但省），总效率最高的选择必须把两侧都计入。临界点无固定值，以本文件的 `dispatch-log` 遥测（`wall_min` / `artifact_bytes`）校准；本判据基于 2026-07 的模型能力与协议成本，随演进可能变化。判别样例（直觉参考，非决策规则）：几行的文字修复用原生 executor；批量转换、长收尾、成本敏感场景用 OCSR。

## 退出码契约（`ocsr_dispatch.py dispatch --watch`）

> **单一事实源。** 本节是 `dispatch` 退出码语义的权威定义，服务一切调用方——
> converge 适配层、手写观察器、层级指挥的上层编排、未来工具。
> 实现见 `scripts/ocsr_dispatch.py` 的 `EXIT_*` 常量与 `_watch_loop` 收口段。
> 修改本节须同步实现与 `tests/test_execution_layer_integrity.py`。

| 码 | 含义 | 判据 |
|---|---|---|
| `0` | 全部 worker 完成 | 每个 worker 均有 `start.marker` 中观察到的 `exit=0` 终止证据、无 `error.log`，且期望产物存在并非 0 字节（预存文件还须内容变化） |
| `1` | 看门狗超时 | 至少一个 worker 到达自己的 deadline 仍未结案 |
| `2` | 确定性失败 | 至少一个 worker 确定性失败：launcher error（`error.log` 存在）/ opencode 非零退出 / **opencode 退出码为 0 但期望产物未落盘** |
| `3` | 路径碰撞 | 派发前后快照比对发现既有文件被非预期覆盖 |

**混合结局优先级**（同一次调用同时出现多种结局时返回的码）：

```
路径碰撞(3) > 看门狗超时(1) > 确定性失败(2) > 全部成功(0)
```

排序理由：3/1 为既有语义，保持最高优先级不变；确定性失败(2) 是**已结案的失败**，
排在**未结案失联**(1) 之后——避免已记录在案的失败掩盖仍在消耗预算的失联进程。

**`exit=0 且零产物` 为何算失败**：`_watch_loop` 只有在同时观察到
`start.marker` 的 `exit=0`、不存在 `error.log` 且有效产物落盘时才记为完成。
「opencode 正常退出但期望产物没落盘」
是 [`failure-modes.md` 的“越界写入 / 路径碰撞”](failure-modes.md#越界写入--路径碰撞)的典型指纹（子代理自选文件名写到了别处）。
若契约只覆盖「非零退出」，这条真实终结路径会继续表现为成功。
该情形的遥测 `outcome_detail` 为 `error:exit_0_no_artifact`，便于事后归因。

**未启用 `--watch` 时不适用**：不做产物回收与路径碰撞检测，仅记 launched 并返回 0。

**调用方注意（接口变更）**：退出码 `2` 是 2026-08 新增。
在此之前 `dispatch --watch` 在 worker 失败时返回 **0** 并打印「✅ 全部 worker 完成」，
调用方无法用退出码区分成功与失败。converge 侧适配层
（`ocsr_spawn_adapter.py`，位于 converge 仓库）需相应接线，
把 `2` 解读为「spawn 确定性失败」而非未知错误，并据此 settle。

## fresh 对抗评审

评审的布局隔离、`--forbid-paths` 注入、`reads:` 审计及作废/新会话重派，完整且唯一地定义在 [`failure-modes.md`](failure-modes.md#fresh-对抗评审完整闭环)。本文件不重复该规则。

## 失败看护与切换

### 静默停滞、阈值与终止

**静默停滞**仅在三条同时满足时成立：`opencode` 进程仍存活、输出日志为 0 字节（stdout `run.log` 与 stderr `stderr.log` 均无输出）、且没有派生子进程，并已超过看门狗阈值。三条缺一不可：层级指挥的 orchestrator 等待自身 worker 时日志静止是正常等待，不得误杀。进程已被终止则是通道 kill 指纹，不是静默停滞。

该名称表示运行观测指纹，不证明模型或服务端死锁。遥测 `stall` 为看门狗超时分类；实际策略终止/交回依据与最后观测阶段见 worker 的 `diagnostic.json`，根因没有证据时为 `unknown`。stdout JSONL 与 stderr 分开保存；完整坏行与未完成尾行均可见，不以解析后的安静间隔冒充服务端停止活动。只读 `diagnose` 和显式会话元数据查询的限制见 [`docs/deployment.md`](../docs/deployment.md#运行诊断)。

每个脱管或后台进程必须设硬阈值：有本机实测时为 `max(10 分钟, 1.5 × 该模型该角色实测单轮耗时)`；无样本时默认 30 分钟；单一大规模长任务可设 60 分钟。默认总期限为 90 分钟（30 × (2 + 1)）。至少积累 5 次同类遥测样本才可调整默认模型或阈值。阈值到期后按 `--timeout-policy` 的解析结果处理，并如实记录；不得以无限轮询代替看护。

手动终止前必须逐项记录：已达到该进程阈值、无派生子进程、日志尾部不显示正在执行、以及已评估中断副作用。只按目标 PID 终止，禁止按镜像名批量杀死兄弟 worker；中断后扫描残留并实跑项目验证。

### 检查期限、续期与总期限

看门狗阈值是**检查期限**而非击杀期限：到期后 watcher 先取快照（PID 与进程身份指纹、进程树、session 绑定、最近 JSON 事件自身时间、工具/子代理状态、产物状态），再按 `--timeout-policy` 三选一，不立即强杀：

- **有限续期**（`renewed`）：默认最多 2 次（`--max-renewals`），步长 `--renewal-minutes`；任何续期都不得延长总期限。
- **层级上报**（`reported`，默认）：`--timeout-policy auto` 对所有角色都解析为 `hierarchical_report`——到期输出进程存活状态、已耗时、`run.log` 字节数与最近事件/工具摘要，保留进程并继续跟踪到总期限；主控可继续用 `monitor` 观察或显式终止。只有显式 `--timeout-policy leaf_kill` 才自动 kill。
- **终止**（`stopped`/`timed_out`）：总期限到达后必须终止或交回上层。

总期限为 `timeout × (max_renewals + 1)`，写入 `worker-state.json` 后不可变；worker 状态单向推进 `launched → running → inspection_due → renewed | reported | terminating → stopped | timed_out | landed`。日志字节增长本身不构成有效进展；无法证明状态时进入 `reported`/`timed_out`，不得并发重派。

完成判定要求终止证据与产物验收同时成立：期望产物存在、非 0 字节（预存文件还须内容变化）且抽样验收通过。产物先出现而进程仍活跃时只记 `artifact_seen` 并继续看护；产物出现后进程非零退出仍按确定性失败处理。

**`exit=0` 未写报告的两层兜底**：第一层默认开启且零额外模型调用——`run.log` 中最后一条 assistant 文本回复（按 `messageID` 合并同一消息的 `text` part）会原子写入缺失/为空的期望产物，并以 `captured_from_reply=true` / `outcome_detail=success:captured_from_reply` 诚实标注；worker 已写好的非空产物永不覆盖，检测到命名错位候选时也不捕获。第二层需显式 `--nudge-missing-output`——在回复为空或关闭捕获时，用原 `session_id` 受控续接一次（上限 1 次），ledger/telemetry 记录 `nudge_missing_output`，续接完成后照常验收。`ocsr_org.py` 的单元对账复用同一第一层捕获逻辑并记 `WARN:captured_from_reply`。

### session 绑定与恢复材料

launcher 以 `opencode run --format json` 流式解析顶层 `sessionID`，仅当唯一时写 `<wd>/session-binding.json`（含 session ID、PID、进程创建时间、命令指纹）；缺失或歧义只禁用后续续接，不改变本次 `opencode` 的真实退出码。**禁止**查询同目录 SQLite 或按“最新 session”猜测用于自动恢复。

session 恢复由上层作为新的、显式授权的 invocation 发起：沿用同一任务的 attempt index 与三次总尝试上限，走新的 reserve/settle 记账。驱动器只生成 `<wd>/resume-material.json` 恢复材料，不自行执行；材料仅在 session 绑定可用、旧 PID 及其派生进程均确认消失（`old_process_stop_verified=true`）时可信。PID 复用、残留子进程或确认超时均为未知状态，禁止恢复。返工续接不使用本节的恢复材料，入口与条件见下节「接续原会话（返工）」。

### 失败切换阶梯

仅对无副作用或已证明幂等的 worker，且三次总尝试上限内执行：

1. 第 1 次失败：同模型重派一次，以排除偶发 API 抖动。
2. 第 2 次失败：第 3 次尝试切换到不同 `family`；先以 `opencode models --verbose` 和 `preflight --model <qualified-id>` 验证目标，再把前两次失败原因写进新 prompt 的“边界与禁区”。
3. 第 3 次失败：停止、保留失败日志和产物证据，交回用户选择换模型、缩小任务、提高预算或终止。

若失败明确归因于通道（例如日志 0 字节、无产物且进程已被终止），先修通道而不换模型；这次修复仍计入三次总尝试上限，但不计作“同模型重派一次”。不得借通道问题无限重试。

返工接续是 worker 正常完成后的修复轮，不占用本阶梯的 `attempt_index` 三次额度；它按独立的 `rework_index` 计数，上限 3 轮。返工期间若发生真正的失败，再按本阶梯的恢复模式增加 `attempt_index`。

## 脱管派发模式（前台超时不够用时）— 完整三步模板

> **入口条件**：当 `scripts/ocsr_dispatch.py` 可用时优先用驱动器 `dispatch --watch`；仅当驱动器不可用（非本机环境、脚本缺失）时回退本节手写模式。

当 harness 前台 shell 工具的超时上限 **小于** 预计单轮耗时（判断密集角色在 harness 规划阶段的估算单轮常 20–30 分钟——含 prompt 构建、排队长尾、完整收敛往返——而多数 harness 前台上限 ≤10 分钟；OpenCode 的 shell 工具默认只有 **120 秒**）时，前台运行不可用，后台通道又会被 kill。前台 `dispatch --watch`（以及在同一进程内阻塞到落盘的 `run --spec` dispatch 步骤）因此有一条硬要求：**shell 调用必须显式指定 timeout ≥ 对应的看护期限**——`--watch` 取本次派发的总期限（`--timeout × (max-renewals + 1)`，或显式 `--total-timeout`），spec 取全部 dispatch 步骤期限之和——并另留启动与验收余量。被宿主按默认时限切断后 watcher 失明，已脱管的 worker 继续消耗模型，极易被误判失败而重派。此时用**脱管派发**：让 `opencode run` 脱离 harness 任务生命周期独立运行，harness 侧只跑一个纯 shell 观察器等产物。

三步（实证可靠的 Windows 模板）：

1. 把命令写入 launcher 脚本（避免命令行转义 + 显式 UTF-8 读 prompt）：
   ```powershell
   # launcher.ps1
   $prompt = Get-Content "$PSScriptRoot\prompt.txt" -Raw -Encoding UTF8
    opencode run $prompt -m <qualified-id> --title reviewer-r1 *> "$PSScriptRoot\run.log"
    # 可用模型以 ~/.ocsr/allowed-models.json 为准（技能目录之外）
   ```
2. 用**无窗口**方式启动（`subprocess.Popen` + `CREATE_NO_WINDOW` + `stdio=DEVNULL`/`close_fds`）；**勿用** `Start-Process ... -WindowStyle Hidden`——它走 ShellExecute 会**先建 console 再隐藏**，仍会闪一下并抢键盘焦点：
   ```powershell
   Start-Process pwsh -ArgumentList "-NoProfile","-File","C:\path\launcher.ps1" -WindowStyle Hidden
   ```
3. harness 侧跑纯 shell 观察器，**双监视**（产物落盘 **且** opencode 进程存活）：
   ```bash
   until [ -f artifact.md ]; do
     if ! tasklist //FI "IMAGENAME eq opencode.exe" | grep -qi opencode; then
        echo "opencode exited WITHOUT artifact → 确定性失败"; exit 1
     fi
     sleep 15
   done
   echo "artifact landed"
   ```

要点：
- 观察器本身是纯 shell 循环，不是 opencode 进程，不受 harness 后台 kill 影响。
- 产物一律由子代理 Write 直写文件（本节既有纪律），不依赖 stdout 回收。
- 脱管进程不在 harness 任务生命周期内，因此不被 harness 的后台通道终止——这是它与"后台通道派发"的本质区别（后者把 opencode 进程交给 harness 后台机制管理，会被 kill）。
- 观察器必须双监视：只盯产物不盯进程，模型端静默停滞时会无限空等；只盯进程不盯产物，进程正常退出但 0 产物时会误判成功。
- 观察器自身不限时；超时由 orchestrator 按本文件“静默停滞、阈值与终止”处理底层 opencode 进程，观察器随后检测到进程退出即停止。

## 并行扇出 — 完整脚本模板

### 并行扇出

```powershell
# Start-Job 是 PowerShell 进程内后台作业，主控进程用 Wait-Job 存活等待——
# 与 harness 级后台通道不是一回事，可安全使用
# 硬超时秒数；先 1 个试点，再从 2 并发上探，遇 429/超时回退
$timeoutSec = 600
$jobs = foreach ($w in $workers) {   # $workers: 每项含 promptFile / log
  Start-Job -ScriptBlock {
    param($promptFile, $log)
    opencode run (Get-Content $promptFile -Raw -Encoding UTF8) -m <qualified-id> *> $log
  } -ArgumentList $w.promptFile, $w.log
}
# 有限超时等待——不再无限 Wait-Job
$deadline = (Get-Date).AddSeconds($timeoutSec)
while ((Get-Date) -lt $deadline) {
  $running = $jobs | Where-Object State -eq 'Running'
  if (-not $running) { break }
  Wait-Job -Job $running -Any -Timeout 30 | Out-Null
}
# 超时和失败作业回收：停止、记录警告、保留日志
$timedOut = $jobs | Where-Object State -eq 'Running' | Stop-Job -PassThru
$failed   = $jobs | Where-Object State -eq 'Failed'
if ($timedOut) { Write-Warning "$($timedOut.Count) 个 worker 超时" }
if ($failed)   { Write-Warning "$($failed.Count) 个 worker 失败" }
# 后续按主文件“回收并验收”逐文件验证，只以产物存在且非0字节为准；不因作业"完成"即判成功
$jobs | Remove-Job
```

```bash
for f in prompts/worker-*.txt; do
  opencode run "$(cat "$f")" -m <qualified-id> > "logs/$(basename "$f" .txt).log" 2>&1 &
done
wait
```

并发纪律：每个 worker 独立日志与独立产物路径，失败定位靠主文件“回收并验收”的文件验证而非解析 stdout；**先派 1 个试点 worker 走通链路，再逐步从 2 个并发上探**；遇 429/超时回退。

## 接续原会话（返工）

worker 已正常完成、上层按验收清单要求具体修复时，用 `dispatch --resume-from <原 worker 派发目录>` 接续原会话。原 worker 记得自己写过的代码与决策，返工只需给差异清单，通常比新开更省时省 token。默认仍是一次投递、文件回收；续接是显式入口，不是常规多轮对话机制。

### 两种模式与判定

`--resume-from` 按原目录状态自动选择模式：

- **返工（rework）**：`worker-state.json` 的 `state` 为 `landed`；或无 `worker-state.json`（或只有启动态 `launched`）且 `start.marker` 记有 `exit=0`。返工不增加 `attempt_index`（沿用原值；原目录没有则视为 1），而是增加独立的 `rework_index`（原目录没有记录视为 0，本次 = 原值 + 1），上限 3 轮；超过则拒绝并提示新开 worker。
- **故障恢复（recovery）**：原 worker 未正常完成——非 0 退出、无 exit 记录，或 `state` 为 `timed_out`/`stopped`/`failed`/`running` 等。保持同一任务的新一次尝试：`attempt_index` + 1，三次总上限；原目录无 `attempt_index` 时必须显式传 `--attempt-index`。`rework_index` 沿用原值。

`--rework-index` 仅返工模式可显式指定（用于原目录缺记录；必须大于原值且不超过 3）。返工模式传 `--attempt-index` 会拒绝，恢复模式传 `--rework-index` 也会拒绝。

### 何时用

- 原工作目录仍然存在（`session-binding.json` 的 `cwd`）。旧版派发没有 `cwd` 记录时驱动器只提示无法核对，不阻止。
- worker 已正常完成并落盘，本轮是按其产物与验收清单做具体修复。
- 上下文未被压缩，且原 session 绑定可用（`session-binding.json` 有唯一 `session_id`）。
- 旧 worker 进程及其身份已确认退出（PID 不存在，或 PID 已被复用），且进程表中没有仍以该 PID 为父的后代（避免 opencode 子进程残留）。后代检查带身份：PID 被复用时只保留创建时间早于当前占用者的进程（原 root 时代的孤儿），当前占用者的后代不算残留；拒绝信息列出可疑进程的启动时间与命令行并提醒先核对归属（可能是 PID 复用），避免误杀别的会话的进程。已知局限：中间节点退出后其孙代因父链断链而不可见（遍历仅从 root 出发，不回溯已消失的中间父节点）。
- 工作目录未被他人改动；若已改动，先说明现状，避免 worker 按旧上下文覆盖。

### 原工作目录

`session-binding.json` 的 `cwd` 记录派发时 worker 的工作目录（绝对路径）。续接前驱动器在任何启动副作用之前校验：

- `cwd` 已不存在 → 拒绝，并提示「opencode 会话绑定在原工作目录 `<路径>`，该目录已不存在；请在原路径重建（如 `git worktree add <路径>`）后再接续，或新开 worker」。
- 原目录没有 `cwd` 记录 → 不阻止，但 stderr 提示「无法核对原工作目录，若已删除接续会失败」。
- 当前工作目录与原 `cwd` 不同 → 允许（返工常在新 worktree 里改），但 stderr 提示「opencode 会在原工作目录 `<路径>` 打开会话；请在返工提示词里写明要改的目录」。

续接成功的新绑定沿用原 `cwd`（会话仍绑定在那里）；原目录无记录时记录当前 dispatch 的工作目录。

### 何时新开

- 问题源于误解需求或设计，而非局部缺陷。
- 上下文已压缩，原会话已丢失关键状态。
- 需要独立视角（例如原 worker 的判断本身要复核）。
- session 绑定缺失、歧义或身份不一致。
- 需要换模型：换模型就该新开，禁止在同一任务里用续接换档。

### 返工提示词要点

- 只写返工清单：每条给 `文件:行`、现象、期望结果与验收命令。
- 要求先重新读取当前文件再改，不凭记忆改旧版本。
- 要求跑相关测试，并把命令、退出码、产物写到新的绝对路径（不要覆盖上一轮报告）。
- 说明上一轮产物路径与本次允许改动的范围；其余约束沿用原 prompt。

### 命令

```powershell
python scripts/ocsr_dispatch.py dispatch `
  --worker "<返工 prompt>|provider/model|R1-fix" `
  --resume-from C:\path\to\ocsr_dispatch_...\R1 `
  --output-dir <dir> --output-pattern R1-fix.md --watch
```

驱动器会校验：只允许单个 worker；原派发模型与本次 `--worker` 模型一致（从原目录 `launcher.ps1` 核对，无法核对即拒绝）；`session-binding.json` 可用；原 `cwd` 仍存在（缺失时只警告、已删除时拒绝）；旧 PID 与创建时间确认已退出（PID 复用视为已退出，无法确认则拒绝），且进程表中没有仍以该 PID 为父的后代（有存活后代则拒绝；PID 复用时只保留创建时间早于当前占用者的后代，当前占用者的后代不算残留，拒绝信息列出启动时间与命令行并提醒先核对归属）。通过后 launcher 以 `opencode run <prompt> --format json --standalone --session <id> -m <model>` 启动，照常走看门狗、产物验收、ledger 与 telemetry；账本记录 `resumed_from`、`resume_session`、`resume_mode`、`attempt_index` 与 `rework_index`，`worker-state.json` 同样记录 `resume_mode`、`attempt_index` 与 `rework_index`。新会话仍写新的 `session-binding.json`（含 `cwd`）；返回的 sessionID 与原 id 不同时照实记录并提示——回读与提示只在 `--watch` 路径执行。非 `--watch` 派发也会在启动时写入 `worker-state.json`。

### 与故障恢复材料的区别

`resume-material.json`（见「session 绑定与恢复材料」）只在看门狗超时终止路径生成，服务的是故障恢复：由上层作为新的、显式授权的 invocation 发起，沿用同一 attempt 计数并走 reserve/settle。返工续接是 worker 正常完成后的主动返工入口，不依赖 `resume-material.json`，但同样不得绕过返工轮数上限与上层预算门。

`opencode run --fork` 仍是 CLI 会话 fork，不是 live 子代理句柄，也不是上下文继承机制；不要用它替代 `--session` 续接。

## 基本命令与长 prompt 文件处理

> 由主文件的默认派发闭环按需链接的可复制命令模板。

```powershell
# 基本：positional message
opencode run "你的 prompt 内容"

# 指定模型（须在 ~/.ocsr/allowed-models.json 中）
opencode run "你的 prompt" -m <qualified-id>

# 常用附加参数
opencode run "你的 prompt" -m <qualified-id> --format json --title reviewer-r1

# 设定子代理工作目录（仅提示性质，不构成安全沙箱）
opencode run "你的 prompt" -m <qualified-id> --dir C:\work\sandbox
```

长 prompt 别在命令行里拼（转义地狱）——写入临时文件再传。写入时也要显式 UTF-8（Windows PowerShell 5.1 的 `Set-Content` 默认 ANSI，会写坏中文）：

```powershell
Set-Content -Path .\prompts\worker-01.txt -Value $prompt -Encoding UTF8
```

```powershell
opencode run (Get-Content .\prompts\worker-01.txt -Raw -Encoding UTF8) -m <qualified-id>
```

```bash
opencode run "$(cat prompts/worker-01.txt)" -m <qualified-id>
```

## Windows 中文编码策略细节

> 由主文件的默认派发闭环按需链接；本节承载策略展开与失败诊断。

两种推荐策略：

1. 重定向到文件再读：`opencode run "..." -m <model> *> run.log`（注意 PS5.1 落盘为 UTF-16LE BOM，用 `Get-Content -Encoding UTF8` 读；PS7 落盘为 UTF-8 无 BOM）
2. **（推荐）让子代理用 Write 工具直接把报告写到指定路径**，完全不依赖 stdout 回传

输入侧：BOM-less UTF-8 的 prompt 文件在 PowerShell 5.1 下会被按 ANSI 误读成乱码，`Get-Content` 必须显式 `-Encoding UTF8`（pwsh 7 默认 UTF-8，但加上此参数两个版本通用）。编码行为随 opencode 版本变化，升级后需重新验证。

失败诊断不依赖 stdout：完成判定要求明确的进程终止证据与主文件“回收并验收”定义的有效产物同时成立；只有产物、没有终止证据时仍须继续看护。日志文件出现乱码时，先区分显示问题还是文件损坏——用 UTF-8 方式重读文件；若文件字节无误则仅为显示层乱码。

## 派发遥测记录片段（PowerShell）

> 由主文件按需链接的遥测追加行模板。

```powershell
[ordered]@{
  ts=(Get-Date -Format o)
  model='<model>'
  role='<role>'
  harness='<harness>'
  channel='<foreground|detached|background>'
  outcome='<success|stall|killed|error>'
  wall_min=<n>
  artifact_bytes=<n>
  task_id='<task_id>'
  plan_ref='<plan_ref>'
  scope='<scope>'
  prompt_size_bytes=<n>
  response_size_bytes=<n>
  model_cost_input=<n>
  model_cost_output=<n>
  cost_estimate=<n>
  blocking_chain=@('<blk1>','<blk2>')
  outcome_detail='<outcome_detail>'
  failure_retry_index=<n>
  label='<label>'
  note='<note>'
  timeout_policy_requested='<auto|leaf_kill|hierarchical_report>'
  timeout_policy_resolved='<leaf_kill|hierarchical_report>'
  forbid_paths=<n>
  read_audit='<read_audit>'
  worker_state='<launched|running|inspection_due|renewed|reported|landed|stopped|timed_out>'
  inspection_deadline=<epoch_seconds>
  total_deadline=<epoch_seconds>
  renewal_count=<n>
  session_status='<available|unbound|missing|ambiguous|identity_mismatch>'
  old_process_stop_verified=<$true|$false>
  resume_eligible=<$true|$false>
  resumed_from='<original worker dir|>'
  resume_session='<session id|>'
  resume_mode='<rework|recovery|>'
  rework_index=<n>
  captured_from_reply=<$true|$false>
  nudge_count=<n>
} | ConvertTo-Json -Compress | Add-Content "$HOME/.ocsr/dispatch-log.jsonl"
```

> 条件字段（`label`、`note`、`timeout_policy_*`、`forbid_paths`、`read_audit`、看门狗状态组、返工续接组、`captured_from_reply`、`nudge_count`）仅在非空或已触发时写入；`worker_state` 与期限在启动时先写 `launched`，随后由 `dispatch --watch` 的看护闭环推进；session 与恢复组由看护闭环产生，`resumed_from` / `resume_session` / `resume_mode` / `rework_index` 由 `--resume-from` 派发写入，含义见“失败看护与切换”与“接续原会话（返工）”。
