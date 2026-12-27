# 文档一致性审计清单

## 机械检查

由 pre-commit 钩子自动执行、失败即阻断提交：

- `python scripts/verify_ocsr_skill.py`
- `python scripts/check_agent_text.py`
- `git diff --cached --check` 与暂存文件 CRLF/mixed 检查
- 治理变更的 `Reviewed-By:` trailer（commit-msg）

需手动运行（不设钩子，改动相应面时执行）：

- [ ] `python scripts/audit.py check`：死链、STRUCTURE 索引完整性、AGENTS.md 行预算。
- [ ] `node --test tests/adapter/*.test.mjs`：dsh 适配层契约回归（本机缺支持线运行时或 Node 时 pytest 桥 skip）。
- [ ] `git ls-files --eol` 无意外 CRLF。

## 语义检查（无机械等价物）

- 当前模型、CLI 参数和编码说明有本机证据支持。
- completed plan 与 `.converge/done` 的说法符合实际证据，不把失败归档包装成成功。
- 过时信息已更新或删除，没有「仅供历史追溯」的文档考古副本。

## 独立视角

治理文档变更完成后，让 fresh reviewer 只读指定语料回答：项目是什么、硬约束是什么、复杂任务从哪里开始、完成前必须验证什么。reviewer 的实际产物和调用证据由 commit trailer 指向，不由作者代写。
