# 当前状态与交接

更新时间：2026-12-28

## 进行中

- 无进行中任务。面向 AI 文字的机械化与实证删减已完成（含 8 组对照实验），见 `CHANGELOG.md` 2026-12-28 两条；实验证据在 `.review/ai-text-ab-20261228/`。

## 环境事实

- `core.hooksPath` 已指向 `.githooks`（2026-12-28 设置；此前未设置，钩子从未自动运行）。
- 桌面 dsh 运行 0.3.0-rc.2，PATH 全局 CLI 仍为 0.2.2-rc.5；复核桌面版须用 `DSH_RUNTIME_ROOT` 固定运行时，见 `refs/dsh-integration.md`「版本锁定」。

## 接手顺序

1. `git status --short`，保护未提交内容。
2. 读 `AGENTS.md` 与本文件；改 SKILL.md 前先读 `docs/overview.md` 与 `docs/pitfalls.md`。
3. 历史与复验记录：`python scripts/changelog.py recent`；早期私有开发史见根目录 `DEVELOPMENT.md`。
