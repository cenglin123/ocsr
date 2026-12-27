"""tests for scripts/check_agent_text.py — 每项检查至少一正一反。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_agent_text.py"
_spec = importlib.util.spec_from_file_location("check_agent_text", _SCRIPT)
cat = importlib.util.module_from_spec(_spec)
sys.modules["check_agent_text"] = cat
_spec.loader.exec_module(cat)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    """最小仓库骨架：git init + AGENTS.md + SKILL.md + docs/STRUCTURE.md + docs/CURRENT.md。"""
    def w(rel: str, text: str) -> None:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))  # 显式 LF；write_text 在 Windows 会写 CRLF
    w("AGENTS.md", "# entry\n\n读 [docs/STRUCTURE.md](docs/STRUCTURE.md) 与 [docs/CURRENT.md](docs/CURRENT.md)。\n")
    w("SKILL.md", "---\nname: ocsr\n---\n\n# skill\n\n入口见 [refs/a.md](refs/a.md)。\n")
    w("refs/a.md", "# a\n")
    w("docs/STRUCTURE.md", "# index\n\n| x | [a](../refs/a.md) |\n")
    w("docs/CURRENT.md", "# current\n\n无进行中任务。\n")
    w("scripts/ocsr_dispatch.py",
      'import argparse\nEXIT_DETERMINISTIC_FAILURE = 2\n'
      'p = argparse.ArgumentParser()\np.add_argument("--worker")\np.add_argument("--watch")\n')
    monkeypatch.setattr(cat, "ROOT", tmp_path)
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    return tmp_path


def _put(repo: Path, rel: str, text: str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode("utf-8"))


def _git_add(repo: Path, *rels: str) -> None:
    import subprocess
    for r in rels:
        subprocess.run(["git", "add", "-f", r], cwd=repo, check=True)


def _fails(results, check: str) -> list:
    return [r for r in results if r.check == check and r.status == "fail"]


# 1 host sibling entries
def test_host_sibling_clean(repo):
    assert not _fails(cat.check_no_host_sibling_entries(), "host_sibling_entry")


def test_host_sibling_detects_claude_md(repo):
    (repo / "CLAUDE.md").write_text("x", encoding="utf-8")
    assert _fails(cat.check_no_host_sibling_entries(), "host_sibling_entry")


# 2 AGENTS.md not an index
def test_agents_index_clean(repo):
    assert not _fails(cat.check_agents_md_not_an_index(), "agents_md_index")


def test_agents_index_rejects_direct_doc_link(repo):
    (repo / "AGENTS.md").write_text((repo / "AGENTS.md").read_text(encoding="utf-8") + "\n见 [deployment](docs/deployment.md)。\n", encoding="utf-8")
    fails = _fails(cat.check_agents_md_not_an_index(), "agents_md_index")
    assert len(fails) == 1 and "docs/deployment.md" in fails[0].detail


def test_agents_index_allows_pitfalls_and_overview(repo):
    (repo / "AGENTS.md").write_text((repo / "AGENTS.md").read_text(encoding="utf-8") + "\n改前读 [o](docs/overview.md) [p](docs/pitfalls.md) [plans](docs/plans/)。\n", encoding="utf-8")
    assert not _fails(cat.check_agents_md_not_an_index(), "agents_md_index")


# 3 CURRENT.md budget
def test_current_budget_ok(repo):
    assert not _fails(cat.check_current_md_budget(), "current_md_budget")


def test_current_budget_exceeded(repo):
    (repo / "docs" / "CURRENT.md").write_text("# c\n" + "历史。" * 2000, encoding="utf-8")
    fails = _fails(cat.check_current_md_budget(), "current_md_budget")
    assert fails and "CHANGELOG" in fails[0].detail


# 4 active plans
def test_active_plans_dir_absent_ok(repo):
    assert not _fails(cat.check_active_plans(), "active_plan_status")


def test_active_plan_open_ok(repo):
    (repo / "docs" / "plans" / "active").mkdir(parents=True)
    (repo / "docs" / "plans" / "active" / "p.md").write_text("# p\n\nstatus: active\n", encoding="utf-8")
    assert not _fails(cat.check_active_plans(), "active_plan_status")


@pytest.mark.parametrize("body,needle", [
    ("# p\n\nno status here\n", "status"),
    ("# p\n\nstatus: completed\n", "completed"),
    ("# p\n\n状态：done（验收完成）\n", "done"),
])
def test_active_plan_rejects(repo, body, needle):
    (repo / "docs" / "plans" / "active").mkdir(parents=True)
    (repo / "docs" / "plans" / "active" / "p.md").write_text(body, encoding="utf-8")
    fails = _fails(cat.check_active_plans(), "active_plan_status")
    assert fails and needle in fails[0].detail


# 5 encoding
def test_encoding_clean_tracked(repo):
    _git_add(repo, "AGENTS.md", "SKILL.md")
    assert not _fails(cat.check_text_encoding(), "text_encoding")


def test_encoding_detects_bom_and_crlf(repo):
    p = repo / "docs" / "bom.md"
    p.write_bytes(b"\xef\xbb\xbf# bom\r\n")
    _git_add(repo, "docs/bom.md")
    fails = _fails(cat.check_text_encoding(), "text_encoding")
    assert {f.detail for f in fails} == {"UTF-8 BOM", "contains CR (expect LF-only)"}


# 6 real user paths
def test_user_path_placeholder_ok(repo):
    _put(repo, "docs/x.md", "路径 <user-home>/.ocsr 与 C:/Users/Public ok。\n")
    _git_add(repo, "docs/x.md")
    assert not _fails(cat.check_no_real_user_paths(), "real_user_path")


@pytest.mark.parametrize("leak", [
    "C:" + "\\" + "Users" + "\\" + "alice" + "\\" + ".ocsr" + "\\" + "x.json",
    "/" + "home" + "/bob/.ocsr",
    "/" + "Users" + "/carol/x",
])
def test_user_path_detected(repo, leak):
    """夹具用运行时拼接：文件本身不能含连续的可匹配路径字面量，
    否则 real_user_path 检查会在本仓自己的暂存树上变红（阻断提交）。"""
    _put(repo, "docs/x.md", f"配置在 {leak}\n")
    _git_add(repo, "docs/x.md")
    fails = _fails(cat.check_no_real_user_paths(), "real_user_path")
    assert len(fails) == 1 and "<user-home>" in fails[0].detail


# 7 refs reachable
def test_refs_reachable_ok(repo):
    assert not _fails(cat.check_refs_reachable(), "ref_reachable")


def test_refs_orphan_detected(repo):
    (repo / "refs" / "orphan.md").write_text("# nobody links me\n", encoding="utf-8")
    fails = _fails(cat.check_refs_reachable(), "ref_reachable")
    assert len(fails) == 1 and fails[0].file == "refs/orphan.md"


def test_refs_reachable_via_structure_index(repo):
    (repo / "refs" / "viaidx.md").write_text("# via index\n", encoding="utf-8")
    (repo / "docs" / "STRUCTURE.md").write_text("| x | [v](../refs/viaidx.md) |\n", encoding="utf-8")
    assert not _fails(cat.check_refs_reachable(), "ref_reachable")


# 8 doc flags exist
def test_doc_flags_ok_and_opencode_flags_skipped(repo):
    (repo / "SKILL.md").write_text(
        (repo / "SKILL.md").read_text(encoding="utf-8")
        + "\n先 `opencode models --verbose`，再 `python scripts/ocsr_dispatch.py dispatch --worker x --watch`。\n", encoding="utf-8")
    assert not _fails(cat.check_doc_flags_exist(), "doc_flag_exists")


def test_doc_flags_unknown_detected(repo):
    (repo / "SKILL.md").write_text(
        (repo / "SKILL.md").read_text(encoding="utf-8")
        + "\n`python scripts/ocsr_dispatch.py dispatch --worker x --dry-run`\n", encoding="utf-8")
    fails = _fails(cat.check_doc_flags_exist(), "doc_flag_exists")
    assert len(fails) == 1 and "--dry-run" in fails[0].detail


def test_doc_flags_unattributed_line_skipped(repo):
    """没有命令主体的行不归因（避免把 opencode 参数误判）。"""
    (repo / "SKILL.md").write_text((repo / "SKILL.md").read_text(encoding="utf-8") + "\n可用 --whatever-flag\n", encoding="utf-8")
    assert not _fails(cat.check_doc_flags_exist(), "doc_flag_exists")


# 9 exit code sync
def _write_exit_fixture(repo: Path, doc_body: str, impl_body: str):
    (repo / "refs" / "dispatch-patterns.md").write_text(doc_body, encoding="utf-8")
    (repo / "scripts" / "ocsr_dispatch.py").write_text(impl_body, encoding="utf-8")


def test_exit_sync_ok_table(repo):
    _write_exit_fixture(repo, "| 码 |\n|---|\n| `0` |\n| `1` |\n| `2` |\n| `3` |\n",
                        "EXIT_DETERMINISTIC_FAILURE = 2\nEXIT_PATH_COLLISION = 3\n")
    assert not _fails(cat.check_exit_code_sync(), "exit_code_sync")


def test_exit_sync_ok_bullet_list(repo):
    (repo / "refs" / "org-orchestration.md").write_text("- `0`：成功\n- `1`：异常\n- `2`：拒绝\n", encoding="utf-8")
    (repo / "scripts" / "ocsr_org.py").write_text("EXIT_OK = 0\nEXIT_INFRA_ERROR = 1\nEXIT_CONTRACT_ERROR = 2\n", encoding="utf-8")
    assert not _fails(cat.check_exit_code_sync(), "exit_code_sync")


def test_exit_sync_doc_has_impl_missing(repo):
    _write_exit_fixture(repo, "| 码 |\n|---|\n| `0` |\n| `7` |\n", "")
    fails = _fails(cat.check_exit_code_sync(), "exit_code_sync")
    assert any("文档有 7" in f.detail for f in fails)


def test_exit_sync_impl_has_doc_missing(repo):
    _write_exit_fixture(repo, "| 码 |\n|---|\n| `0` |\n| `1` |\n", "EXIT_PATH_COLLISION = 3\n")
    fails = _fails(cat.check_exit_code_sync(), "exit_code_sync")
    assert any("实现" in f.detail and "3" in f.detail for f in fails)


# 10 lib thin
def test_lib_thin_ok(repo):
    (repo / "lib").mkdir()
    (repo / "lib" / "index.js").write_text("module.exports = {};\n", encoding="utf-8")
    assert not _fails(cat.check_lib_is_thin(), "lib_thin")


def test_lib_thin_rejects_prose(repo):
    (repo / "lib").mkdir()
    (repo / "lib" / "tool.js").write_text("// " + "禁止读取以下路径。" * 30 + "\n", encoding="utf-8")
    assert _fails(cat.check_lib_is_thin(), "lib_thin")


def test_lib_thin_rejects_copied_skill_phrase(repo):
    (repo / "lib").mkdir()
    (repo / "SKILL.md").write_text("---\nname: ocsr\n---\n\n不要相信其完成自述，只相信指定文件的验收证据。\n", encoding="utf-8")
    (repo / "lib" / "tool.js").write_text('const s = "不要相信其完成自述，只相信指定文件的验收证据";\n', encoding="utf-8")
    fails = _fails(cat.check_lib_is_thin(), "lib_thin")
    assert any("SKILL.md" in f.detail for f in fails)


# 11 sandbox claim
@pytest.mark.parametrize("sentence,should_flag", [
    ("`--dir` 不是安全沙箱。", False),
    ("OCSR 不提供安全隔离。", False),
    ("codex 后端强制 --sandbox read-only。", False),
    ("fresh reviewer 与作者上下文隔离。", False),
    ("布局隔离与禁读清单降低锚定污染。", False),
    ("同用户进程非 OS 安全沙箱。", False),
    ("它不宣称是沙箱。", False),
    ("OCSR 提供安全沙箱，worker 无法越界。", True),
    ("--dir 是沙箱。", True),
    ("该机制实现了安全隔离。", True),
    ("The workdir flag gives you a sandbox for untrusted code.", True),
    ("OCSR 是执行后端，不是工作流引擎。", False),
    ("OCSR 是一个通用工作流引擎。", True),
])
def test_sandbox_claim_heuristic(repo, sentence, should_flag):
    _put(repo, "docs/pitfalls.md", sentence + "\n")
    assert bool(_fails(cat.check_no_sandbox_claim(), "sandbox_claim")) is should_flag


# aggregate
def test_run_all_covers_every_check_and_has_ok_when_clean(repo):
    results = cat.run_all()
    names = {r.check for r in results}
    assert names == {
        "host_sibling_entry", "agents_md_index", "current_md_budget", "active_plan_status",
        "text_encoding", "real_user_path", "ref_reachable", "doc_flag_exists", "exit_code_sync",
        "lib_thin", "sandbox_claim",
    }
    assert not [r for r in results if r.status == "fail"]
