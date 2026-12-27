# OCSR 项目协作指南

## 项目定位

OCSR（OpenCode Subagents Run）是以 headless `opencode run` 驱动异构、廉价或 fresh-context 子代理的治理型 skill。`SKILL.md` 是运行规则的唯一事实源；`scripts/verify_ocsr_skill.py` 与 `scripts/check_agent_text.py` 提供离线机械检查。

## 开始工作

1. 先读 [docs/CURRENT.md](docs/CURRENT.md)，确认当前任务与未决事项。
2. 再按 [docs/STRUCTURE.md](docs/STRUCTURE.md) 选择需要加载的专题文档。
3. 修改 `SKILL.md` 前，必须先读 [docs/overview.md](docs/overview.md) 与 [docs/pitfalls.md](docs/pitfalls.md)。
4. 复杂任务必须在 `docs/plans/active/` 建立计划；计划本身是跨会话交接协议。

## 硬约束

- OCSR 调用若属于 converge 流程，调用次数、角色和证据必须与 converge 预算门及 ledger 对齐，不维护旁路计数。
- 不得手工伪造 reviewer、receipt、manifest 或归档成功状态。
- 不得覆盖或删除 `.converge/` 证据；归档失败必须保留 active/staging 现场并记录真实错误。
- 终端乱码不等于文件损坏：先按 UTF-8 显式重读再判断。编码、行尾、入口唯一性、索引不重复等由 `scripts/check_agent_text.py` 与 pre-commit 钩子强制。
- dsh 适配层只做映射/包装：不得复制 OCSR 核心语义或技能正文。

## 修改与验证

- `AGENTS.md` 是唯一 Agent 入口。
- 治理规则变更需要独立视角复查：`AGENTS.md` / `SKILL.md` / `refs/` 变更需 ≥3 位跨 family fresh reviewer，其他治理面 ≥1 位；commit message 以 `Reviewed-By: fresh-context/<provider/model>` 记录，`commit-msg` 钩子按此拦截。

## Git 工作流（统一走 PR squash）

**不直接向 `main` 提交或推送**（pre-commit 拒绝）。特性分支 → 推分支 → GitHub 开 PR → **squash 合并**；合并后让本地 main 跟随远端（不要 merge）：

```
git fetch origin && git checkout -b agent/<主题> origin/main
git push -u origin agent/<主题>
# PR Squash and merge 后：
git checkout main && git fetch origin && git reset --hard origin/main
git branch -d agent/<主题> && git push origin --delete agent/<主题>
```

## 文档维护原则

- 只记录从代码和 Git 历史中无法直接读出的约束、原因、环境陷阱与当前状态。
- 同一事实只保留一个事实源；索引只在 `docs/STRUCTURE.md`，其他文档用链接指向。
- 新建文档前先判断能否归入现有文档；过时文档删除，历史交给 Git 与 CHANGELOG，不留考古副本。
- 如无必要，勿增实体；优先采用可机械验证、可随项目演进的通用机制。
- docs/ 文件必须承载稳定且独立的长期职责，创建前先在 STRUCTURE.md 登记；轻量状态写入 `docs/CURRENT.md`（受字符预算约束，历史进 CHANGELOG）。

## 项目记忆

- 偏好中文沟通和证据驱动的工程交付。
- 项目上下文：OCSR 用于通过廉价异构模型节省主模型 token；不要用宿主高成本子代理替代本应由 OCSR 执行的工作。
- 协作约束：OCSR 作为 converge 的 Spawn 后端时，调用必须经过同一预算门并进入同一证据链。
- 最近教训：不能把 inline 自审包装成 fresh reviewer，也不能以手工复制替代归档契约成功。

## 完工检查

- 目标行为与文档事实源一致。
- 必要测试和文档审计通过。
- `CURRENT.md` 已更新；复杂任务计划状态准确。
- 治理文档已取得符合风险等级的独立复查证据。
- CHANGELOG 仅记录已完成、对后续维护有价值的变更。
- 未把用户现有改动、失败现场或 converge 证据误删。
