# OCSR

OCSR（OpenCode Subagents Run）把 headless `opencode run` 用作独立于宿主框架的子代理执行后端，适合可配置模型的批处理 worker 和 fresh-context 对抗评审；亦提供层级指挥模式（planner / orchestrator / worker 分层编排，见 [层级指挥专题](refs/hierarchical-command.md)）。

## 快速开始

前置条件：Windows PowerShell、Python 3，以及已配置模型 provider 的 OpenCode CLI。

```powershell
opencode models
# <qualified-id> 必须存在于 ~/.ocsr/allowed-models.json（可用 OCSR_HOME 覆盖）
opencode run "请完成一个自包含任务" -m <qualified-id>
python scripts/verify_ocsr_skill.py
```

运行规则、prompt 六要素、产物回收和模型分工以 [SKILL.md](SKILL.md) 为准。

## 升级自旧包（`@ocsr/dsh-ocsr` 0.1.x）

0.2.0 之前的包 `@ocsr/dsh-ocsr@0.1.x` 与 dsh 0.2.2+ 及 0.3.x 不兼容，宿主启动时会被跳过：

```text
skipping profile bundle "@ocsr/dsh-ocsr": Plugin @ocsr/dsh-ocsr@0.1.0 is incompatible with dsh 0.2.2-rc.3 ...
```

0.2.0 起包名改为 `dsh-ocsr`；当前 `dsh-ocsr@0.3.0` 适配 dsh 0.2.2-rc.1+（0.2.2 线）与 dsh 0.3.0-rc.2+（0.3 线）。两个名字不同，**直接安装不会替换旧条目**，必须先移除旧包：

```powershell
# 普通 profile（web / headless / 自建 profile）
dsh plugin --profile <p> remove @ocsr/dsh-ocsr
dsh plugin --profile <p> add github:cenglin123/ocsr
```

`desktop` profile 由 Electron 应用独占，CLI 会拒绝改写（`profile "desktop" is managed exclusively by the Electron application`）：请在桌面应用的插件管理/市场里移除旧插件，再安装 OCSR（市场条目已收录），然后重启应用。重启后不应再出现 skip；普通 profile 可用 `dsh --profile <p> --dump-config` 确认只剩 `dsh-ocsr` 的两个 entry。

## 文档

- Agent 协作入口：[AGENTS.md](AGENTS.md)
- 文档导航：[docs/STRUCTURE.md](docs/STRUCTURE.md)
- 详细参考（渐进式披露，按需加载）：[refs/](refs/) — 层级指挥、派发模式、run-spec 步骤运行器、组织树调度、converge 对接、模型默认池、失败模式、release executor、dsh 集成
- 当前状态与交接：[docs/CURRENT.md](docs/CURRENT.md)
- 设计边界：[docs/overview.md](docs/overview.md)
- 本地运行：[docs/deployment.md](docs/deployment.md)
- 已知陷阱：[docs/pitfalls.md](docs/pitfalls.md)

## 只读面板

```powershell
python scripts/ocsr_board.py   # 127.0.0.1:8787，自动开浏览器
```

也可双击仓库根 `启动面板.bat`（关闭控制台窗口即退出）。按需启动、无需常驻：无浏览器打开时零 CPU；工具栏「⏻ 退出」按钮优雅关闭进程；重复启动会自动 KILL 旧实例同端口重启，不会堆积；`--idle-timeout` 分钟无请求自动退出（默认 30）。

面板纯只读：扫描派发目录下的 worker-state、session-binding、start.marker 与 `~/.ocsr/dispatch-log.jsonl`，不改派发、看门狗或遥测链路；自身可写文件仅 `~/.ocsr/board-groups.json`（手动分组 + 自定义扫描根）与 `~/.ocsr/board.lock`。

- **筛选**：状态 chips 点击直筛；状态下拉、模型、关键字、时间窗（近 1h / 今天 / 近 3 天 / 近 7 天 / 全部，按最近活动时间）；chip 计数跟随其余筛选条件。
- **排序与视图**：组内按启动时间倒序 / 正序 / 状态优先；卡片 / 列表视图切换，列表含启动时间、模型、状态、时长、session，行内可展开详情。失败卡片直接显示人性化原因（如「进程正常退出，但产物未落盘」）。卡片蓝色进度条：进行中为看门狗时间进度，已结束为实际用时参考（30 分钟封顶）。
- **分组**：默认按 cwd 分组，卡片可拖到其他组标题手动分组并持久化；组支持折叠 / 展开、聚焦、整组归档、组内默认 6 张。整组归档按工作目录持续生效（该目录后续新派发也会被归档），恢复入口在「已归档」视图。
- **扫描根**：默认 TEMP 恒被扫描，`--work-dir` 追加而非替换；「⚙ 扫描目录」可在线增删。驱动器每次派发把派发目录父目录登记到 `~/.ocsr/dispatch-roots.json`，面板自动并入——任意 `--dispatch-root` 的派发无需手工加根即可见。勿把超大目录（如 `C:\`）加为扫描根。
- **轮询与缓存**：前端自适应轮询（有进行中 worker 时 5s，否则 15s）；服务端 `/api/state` 有 10s 扫描缓存，「⟳ 刷新」强制绕过。
- **状态口径**：以 watcher 落盘证据为准。越过 `total_deadline` 或进程已退出但未验收的条目显示灰色「滞留」；非 `--watch` 派发的正常完成落在「◌ 已退出·未验收」。遥测 `error` 校正为失败，`stall:` / `killed:` 校正为超时。超时收口时遥测 `artifact_bytes` 实为日志大小。
- **维护**：复制 session ID 与返工命令模板（补全 prompt 文件与输出目录后执行）；归档只写浏览器 localStorage，不删任何证据文件；遥测历史展示最近 200 条。

操作要点与 `--work-dir` 语义见 [docs/deployment.md](docs/deployment.md)。

## 验证

```powershell
python scripts/verify_ocsr_skill.py
python scripts/check_agent_text.py
python scripts/audit.py check
node --test tests/adapter/*.test.mjs   # dsh 适配层契约回归（需本机 dsh 0.2.2-rc.1+ 或 0.3.0-rc.2+ 运行时）
```

本仓库的核心产物是 skill 文档和机械验证脚本，不提供安全沙箱、常驻服务或通用运行时 wrapper。
