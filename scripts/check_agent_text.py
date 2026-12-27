"""check_agent_text.py — 面向 AI 的文字的机械检查 (read-only, stdlib only).

每一项检查替代 AGENTS.md / SKILL.md / docs 中的一条或一组 prose 规则。
规则文字因此可以删除或缩成指针；违反由本脚本在 pre-commit 与 pytest 中拦截。

退出码：0 全过；1 有失败。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, asdict
from pathlib import Path

ROOT = Path(os.environ.get("OCSR_REPO_ROOT", Path(__file__).resolve().parents[1]))

# 预算与常量（唯一事实源；测试引用这些名字而不是魔数）
AGENTS_MD_ALLOWED_DOC_LINKS = {
    "docs/STRUCTURE.md", "docs/CURRENT.md", "docs/plans/", "docs/overview.md", "docs/pitfalls.md",
}
CURRENT_MD_MAX_CHARS = 2500
HOST_SIBLING_ENTRY_FILES = [
    "CLAUDE.md", "GEMINI.md", ".cursorrules", ".github/copilot-instructions.md",
    "COPILOT.md", "WINDSURF.md",
]
PLAN_DONE_PATTERN = re.compile(r"\b(done|complete|completed|finished|archived)\b|已完成|已落地|已归档", re.I)
SCRIPT_FLAG_SOURCES = {
    "ocsr_dispatch.py": "scripts/ocsr_dispatch.py",
    "ocsr_org.py": "scripts/ocsr_org.py",
    "ocsr_board.py": "scripts/ocsr_board.py",
    "ocsr_run_spec.py": "scripts/ocsr_run_spec.py",
}
DOC_FILES_FOR_FLAGS = ["SKILL.md", "refs/dispatch-patterns.md", "refs/run-spec.md",
                       "refs/org-orchestration.md", "refs/hierarchical-command.md",
                       "docs/deployment.md"]
# converge-integration.md 记录的是 converge 仓库自己的 CLI（ocsr_spawn_adapter.py），不在此检查范围。
EXIT_CODE_DOC_TABLES = {
    "refs/dispatch-patterns.md": "scripts/ocsr_dispatch.py",
    "refs/run-spec.md": "scripts/ocsr_run_spec.py",
    "refs/org-orchestration.md": "scripts/ocsr_org.py",
}
LIB_MAX_CJK_PER_FILE = 200
LIB_MAX_LINES = 900
TEXT_SUFFIXES = {".md", ".py", ".js", ".mjs", ".json", ".yml", ".yaml", ".txt", ".cs", ".ps1", ".bat"}
# 同时覆盖反斜杠与正斜杠的盘符路径、/home/ 与 /Users/ 前缀（大小写不敏感）。
REAL_USER_PATH_RE = re.compile(
    r"(?i)(?:[A-Z]:[\\/][Uu]sers[\\/](?!<|Public|Default|All Users)[^\\/\s\"'<>]+"
    r"|/(?:home|Users)/(?!<)[A-Za-z0-9_.-]+/)"
)
# 「安全沙箱」启发式，两层：
#   STRONG：肯定性声称的动词结构（提供/实现/构成/是 + 沙箱/隔离），不因句中其他否定词放过。
#   WEAK  ：句中出现沙箱术语且整句无否定词。
SANDBOX_STRONG_RE = re.compile(
    r"(?<![不非])(?<!不能)(?<!不会)(?<!无法)(?<!并非)(?<!不是)(?:提供|实现|构成|相当于|即为)(?:了)?(?:安全)?(?:沙箱|沙盒|隔离)"
    r"|(?<!不)(?<!不宣称)(?<!非)(?:是|相当于)(?:一个)?(?:安全)?(?:沙箱|沙盒)"
    r"|\b(?:is|provides?|gives? you|acts as)\b(?!\s+(?:not|never|no)\b)[^.;]{0,30}\bsandbox\b", re.I)
SANDBOX_WEAK_RE = re.compile(
    r"安全沙箱|安全沙盒|安全隔离|沙箱|沙盒|\bsandbox\b|\bisolation\b"
    r"|工作流引擎|通用 runner|workflow engine|general-purpose runner", re.I)
SANDBOX_NEGATION_RE = re.compile(
    r"不是|不构成|不提供|并非|不得|不等于|不算|不宣称|不意味|不复制|不会|不能|不可|勿|禁止|没有|无(?!法)|非目标"
    r"|非[\w ]{0,6}(?:安全)?(?:沙箱|沙盒|隔离)|非安全|best-effort|\bnot\b|\bnever\b|\bnon-goal\b", re.I)
SANDBOX_ALLOW_RE = re.compile(r"--sandbox|sandbox\s+(?:read-only|workspace-write|danger-full-access)")
CODE_BLOCK_RE = re.compile(r"```.*?```", re.S)
INLINE_CODE_RE = re.compile(r"`[^`]*`")
MD_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")


@dataclass
class Result:
    check: str
    status: str  # ok | fail
    file: str = ""
    line: int = 0
    detail: str = ""


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _iter_files(rel_dir: str, suffix: str) -> list[Path]:
    d = ROOT / rel_dir
    return sorted(p for p in d.rglob(f"*{suffix}") if p.is_file()) if d.is_dir() else []


def _strip_code(text: str) -> str:
    text = CODE_BLOCK_RE.sub("", text)
    return INLINE_CODE_RE.sub("", text)


# ---------------------------------------------------------------------------
# 1. 禁止宿主命名的同级入口文件
# ---------------------------------------------------------------------------
def check_no_host_sibling_entries() -> list[Result]:
    out = []
    for name in HOST_SIBLING_ENTRY_FILES:
        if (ROOT / name).exists():
            out.append(Result("host_sibling_entry", "fail", name, 0, "AGENTS.md 是唯一 Agent 入口"))
    if not out:
        out.append(Result("host_sibling_entry", "ok", detail="no CLAUDE.md/GEMINI.md siblings"))
    return out


# ---------------------------------------------------------------------------
# 2. AGENTS.md 不得复制 docs/STRUCTURE.md 的索引
# ---------------------------------------------------------------------------
def check_agents_md_not_an_index() -> list[Result]:
    if not (ROOT / "AGENTS.md").is_file():
        return [Result("agents_md_index", "fail", "AGENTS.md", 0, "AGENTS.md missing")]
    out = []
    text = _read("AGENTS.md")
    for lineno, line in enumerate(text.splitlines(), 1):
        for m in MD_LINK_RE.finditer(line):
            target = m.group(2).strip().lstrip("./")
            # 归一化 .. 段，防止 docs/plans/../deployment.md 这类路径绕过前缀白名单
            parts = []
            for seg in target.split("/"):
                if seg == ".." and parts:
                    parts.pop()
                elif seg != "..":
                    parts.append(seg)
            target = "/".join(parts)
            if not target.startswith("docs/"):
                continue
            if any(target == a or target.startswith(a) for a in AGENTS_MD_ALLOWED_DOC_LINKS):
                continue
            out.append(Result("agents_md_index", "fail", "AGENTS.md", lineno,
                              f"直接链接 {target}；索引只在 docs/STRUCTURE.md 维护"))
    if not out:
        out.append(Result("agents_md_index", "ok", detail="AGENTS.md links only entry points"))
    return out


# ---------------------------------------------------------------------------
# 3. docs/CURRENT.md 只放当前状态，受字符预算约束（历史进 CHANGELOG）
# ---------------------------------------------------------------------------
def check_current_md_budget() -> list[Result]:
    p = ROOT / "docs" / "CURRENT.md"
    if not p.is_file():
        return [Result("current_md_budget", "fail", "docs/CURRENT.md", 0, "missing")]
    n = len(p.read_text(encoding="utf-8"))
    if n > CURRENT_MD_MAX_CHARS:
        return [Result("current_md_budget", "fail", "docs/CURRENT.md", 0,
                       f"{n} chars > budget {CURRENT_MD_MAX_CHARS}; 历史迁 CHANGELOG")]
    return [Result("current_md_budget", "ok", "docs/CURRENT.md", 0, f"{n}/{CURRENT_MD_MAX_CHARS} chars")]


# ---------------------------------------------------------------------------
# 4. docs/plans/active/ 只放未完成计划；必须有 status 字段
# ---------------------------------------------------------------------------
def check_active_plans() -> list[Result]:
    out = []
    for p in _iter_files("docs/plans/active", ".md"):
        rel = p.relative_to(ROOT).as_posix()
        text = p.read_text(encoding="utf-8")
        m = re.search(r"(?im)^\s*(?:\*\*)?(?:status|状态)(?:\*\*)?\s*[:：]\s*(.+?)\s*$", text)
        if not m:
            out.append(Result("active_plan_status", "fail", rel, 0, "缺少 `status:` 字段"))
            continue
        if PLAN_DONE_PATTERN.search(m.group(1)):
            out.append(Result("active_plan_status", "fail", rel, 0,
                              f"status={m.group(1)!r} 已完成；删除文件（历史在 git）"))
    if not out:
        out.append(Result("active_plan_status", "ok", detail="all active plans are open"))
    return out


# ---------------------------------------------------------------------------
# 5. 受 Git 管理的文本：UTF-8 无 BOM、LF
# ---------------------------------------------------------------------------
def _git_tracked_files() -> list[str] | None:
    try:
        r = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True)
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return None
    return [x for x in r.stdout.decode("utf-8", errors="replace").split("\0") if x]


def check_text_encoding() -> list[Result]:
    files = _git_tracked_files()
    if files is None:
        return [Result("text_encoding", "fail", "", 0, "git ls-files 失败，无法执行检查")]
    out = []
    for rel in files:
        p = ROOT / rel
        if not p.is_file() or p.suffix.lower() not in TEXT_SUFFIXES:
            continue
        raw = p.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            out.append(Result("text_encoding", "fail", rel, 0, "UTF-8 BOM"))
        if b"\r" in raw:
            out.append(Result("text_encoding", "fail", rel, 0, "contains CR (expect LF-only)"))
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            out.append(Result("text_encoding", "fail", rel, 0, f"not valid UTF-8: {exc}"))
    if not out:
        out.append(Result("text_encoding", "ok", detail="tracked text is UTF-8 no-BOM LF"))
    return out


# ---------------------------------------------------------------------------
# 6. 受 Git 管理的文件不含真实用户路径（用 <user-home> 占位）
# ---------------------------------------------------------------------------
def check_no_real_user_paths() -> list[Result]:
    files = _git_tracked_files()
    if files is None:
        return [Result("real_user_path", "fail", "", 0, "git ls-files 失败，无法执行检查")]
    out = []
    for rel in files:
        p = ROOT / rel
        if not p.is_file() or p.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for m in REAL_USER_PATH_RE.finditer(line):
                out.append(Result("real_user_path", "fail", rel, lineno,
                                  f"{m.group(0)!r} → 用 <user-home> 占位"))
    if not out:
        out.append(Result("real_user_path", "ok", detail="no real user paths"))
    return out


# ---------------------------------------------------------------------------
# 7. refs/*.md 必须从 SKILL.md 或其他 ref 可达
# ---------------------------------------------------------------------------
def check_refs_reachable() -> list[Result]:
    """refs 必须从 SKILL.md、其他 ref 或 docs/STRUCTURE.md 索引可达。"""
    skill = _read("SKILL.md") if (ROOT / "SKILL.md").is_file() else ""
    structure = _read("docs/STRUCTURE.md") if (ROOT / "docs/STRUCTURE.md").is_file() else ""
    refs = _iter_files("refs", ".md")
    bodies = {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8") for p in refs}
    out = []
    for p in refs:
        name = p.name
        if name in skill or name in structure:
            continue
        linked_from = [s for s, t in bodies.items() if not s.endswith("/" + name) and name in t]
        if not linked_from:
            out.append(Result("ref_reachable", "fail", p.relative_to(ROOT).as_posix(), 0,
                              "SKILL.md / STRUCTURE.md / 其他 refs 均未链接；删除或登记入口"))
    if not out:
        out.append(Result("ref_reachable", "ok", detail=f"{len(refs)} refs reachable"))
    return out


# ---------------------------------------------------------------------------
# 8. 文档中归于 OCSR 脚本的 --flag 必须存在于任一 OCSR 脚本的 argparse
#    （查的是拼写与重命名漂移，不要求归因到具体脚本；opencode 原生参数跳过）
# ---------------------------------------------------------------------------
_OWNERS_RE = re.compile(r"opencode|(" + "|".join(re.escape(s) for s in SCRIPT_FLAG_SOURCES) + ")")


def _script_flags_union() -> set[str]:
    flags: set[str] = set()
    for rel in SCRIPT_FLAG_SOURCES.values():
        try:
            flags |= set(re.findall(r'add_argument\(\s*["\'](--[\w-]+)', _read(rel)))
        except FileNotFoundError:
            continue
    return flags


def _doc_owned_flags() -> list[tuple[str, int, str]]:
    """返回 (doc, lineno, flag)。每个 flag 归于行内最近的命令主体；opencode 的参数跳过。"""
    out = []
    for doc in DOC_FILES_FOR_FLAGS:
        if not (ROOT / doc).is_file():
            continue
        for lineno, line in enumerate(_read(doc).splitlines(), 1):
            owners = [(m.start(), m.group(0)) for m in _OWNERS_RE.finditer(line)]
            if not owners:
                continue
            for fm in re.finditer(r"(?<![\w-])(--[a-z][a-z0-9-]*)", line):
                preceding = [o for o in owners if o[0] < fm.start()]
                if not preceding or preceding[-1][1] == "opencode":
                    continue
                out.append((doc, lineno, fm.group(1)))
    return out


def check_doc_flags_exist() -> list[Result]:
    known = _script_flags_union()
    out = []
    for doc, lineno, flag in _doc_owned_flags():
        if flag not in known:
            out.append(Result("doc_flag_exists", "fail", doc, lineno,
                              f"{flag} 不在任何 OCSR 脚本的 argparse 中"))
    if not out:
        out.append(Result("doc_flag_exists", "ok", detail="all attributed CLI flags exist"))
    return out


# ---------------------------------------------------------------------------
# 9. 文档退出码表与实现常量一致（双向）
# ---------------------------------------------------------------------------
def _impl_exit_codes(rel: str) -> set[int]:
    t = _read(rel)
    codes = {int(v) for v in re.findall(r"^(?:EXIT|RS_EXIT|ORG_EXIT)_\w+\s*=\s*(\d+)", t, re.M)}
    codes |= {0, 1}  # 0/1 为通用退出码，实现常以字面量返回
    return codes


def _doc_exit_codes(rel: str) -> set[int]:
    """接受两种版式：表格首列 `| \\`N\\` |`，或列表项 `- \\`N\\`：`。"""
    t = _read(rel)
    codes: set[int] = set()
    for line in t.splitlines():
        s = line.strip()
        cells = None
        if s.startswith("|") and "---" not in s.replace(" ", ""):
            cells = [c.strip() for c in s.strip("|").split("|")]
        elif re.match(r"^[-*]\s+`\d+`\s*[:：]", s):
            cells = [re.match(r"^[-*]\s+(`\d+`)", s).group(1)]
        if cells and re.fullmatch(r"`\d+`|\d+", cells[0]):
            codes.add(int(cells[0].strip("`")))
    return codes


def check_exit_code_sync() -> list[Result]:
    out = []
    for doc, impl in EXIT_CODE_DOC_TABLES.items():
        if not (ROOT / doc).is_file() or not (ROOT / impl).is_file():
            continue
        d, i = _doc_exit_codes(doc), _impl_exit_codes(impl)
        for c in sorted(d - i):
            out.append(Result("exit_code_sync", "fail", doc, 0, f"文档有 {c}，实现 {impl} 无"))
        for c in sorted(i - d):
            out.append(Result("exit_code_sync", "fail", doc, 0, f"实现 {impl} 有 {c}，文档表无"))
    if not out:
        out.append(Result("exit_code_sync", "ok", detail="doc tables match EXIT_* constants"))
    return out


# ---------------------------------------------------------------------------
# 10. lib/*.js 保持薄壳：不含 prompt 正文（中文字符），不复制 SKILL.md 短语
# ---------------------------------------------------------------------------
def check_lib_is_thin() -> list[Result]:
    out = []
    skill = _read("SKILL.md") if (ROOT / "SKILL.md").is_file() else ""
    skill_phrases = {s.strip() for s in re.split(r"[。；\n]", _strip_code(skill)) if len(s.strip()) >= 12}
    for p in _iter_files("lib", ".js"):
        rel = p.relative_to(ROOT).as_posix()
        t = p.read_text(encoding="utf-8")
        cjk = len(re.findall(r"[\u4e00-\u9fff]", t))
        if cjk > LIB_MAX_CJK_PER_FILE:
            out.append(Result("lib_thin", "fail", rel, 0, f"{cjk} CJK chars > {LIB_MAX_CJK_PER_FILE}（疑似 prompt 正文）"))
        if len(t.splitlines()) > LIB_MAX_LINES:
            out.append(Result("lib_thin", "fail", rel, 0, f">{LIB_MAX_LINES} lines"))
        for ph in skill_phrases:
            if ph in t:
                out.append(Result("lib_thin", "fail", rel, 0, f"复制 SKILL.md 短语: {ph[:40]!r}"))
    if not out:
        out.append(Result("lib_thin", "ok", detail="lib/*.js carry no prose"))
    return out


# ---------------------------------------------------------------------------
# 11. 启发式：没有把 OCSR/--dir 说成安全沙箱/隔离的肯定句
#     （扫描 refs/ 与 docs/ 全部 md：新增文件自动纳入，无固定名单）
# ---------------------------------------------------------------------------


def check_no_sandbox_claim() -> list[Result]:
    out = []
    files = ["AGENTS.md", "SKILL.md", "README.md"]
    files += [p.relative_to(ROOT).as_posix() for p in _iter_files("refs", ".md")]
    files += [p.relative_to(ROOT).as_posix() for p in _iter_files("docs", ".md")
              if "plans" not in p.relative_to(ROOT).parts]
    # CHANGELOG 是历史档案：旧条目可能复述过去的措辞或参数名（如 codex 的 sandbox），
    # 不是对当前系统的主张；排除出扫描（当前状态文件 CURRENT.md 仍扫描）。
    files = [f for f in files if f != "docs/CHANGELOG.md"]
    for rel in sorted(set(files)):
        if not (ROOT / rel).is_file():
            continue
        text = CODE_BLOCK_RE.sub("", _read(rel))  # 保留行内代码：`--sandbox` 是放行信号
        for sent in re.split(r"(?<=[。！？；])|\n", text):
            if SANDBOX_ALLOW_RE.search(sent):
                continue
            strong = SANDBOX_STRONG_RE.search(sent)
            weak = SANDBOX_WEAK_RE.search(sent) and not SANDBOX_NEGATION_RE.search(sent)
            if not (strong or weak):
                continue
            kind = "肯定性声称" if strong else "无否定词的沙箱术语"
            needle = sent.strip()[:30]
            lineno = next((i for i, l in enumerate(_read(rel).splitlines(), 1) if needle and needle in l), 0)
            out.append(Result("sandbox_claim", "fail", rel, lineno, f"疑似{kind}: {sent.strip()[:80]!r}"))
    if not out:
        out.append(Result("sandbox_claim", "ok", detail="no positive sandbox claims"))
    return out


# ---------------------------------------------------------------------------
# aggregate
# ---------------------------------------------------------------------------
ALL_CHECKS = [
    check_no_host_sibling_entries,
    check_agents_md_not_an_index,
    check_current_md_budget,
    check_active_plans,
    check_text_encoding,
    check_no_real_user_paths,
    check_refs_reachable,
    check_doc_flags_exist,
    check_exit_code_sync,
    check_lib_is_thin,
    check_no_sandbox_claim,
]


def run_all() -> list[Result]:
    results: list[Result] = []
    for fn in ALL_CHECKS:
        results.extend(fn())
    return results


def _format(results: list[Result], verbose: bool) -> str:
    lines = []
    for r in results:
        if r.status == "ok" and not verbose:
            continue
        glyph = "PASS" if r.status == "ok" else "FAIL"
        loc = f"{r.file}:{r.line}" if r.file else ""
        lines.append(f"[{glyph}] {r.check:<20} {loc} {r.detail}".rstrip())
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Mechanical checks replacing AI-facing prose rules")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--root", default=None, help="repo root (default: script's parent)")
    args = ap.parse_args(argv)
    global ROOT
    if args.root:
        ROOT = Path(args.root).resolve()
    results = run_all()
    if args.json:
        print(json.dumps([asdict(r) for r in results], ensure_ascii=False, indent=2))
        sys.exit(1 if [r for r in results if r.status == "fail"] else 0)
    print(_format(results, args.verbose))
    failed = [r for r in results if r.status == "fail"]
    print(f"\n{len(results) - len(failed)} ok, {len(failed)} failed ({len(ALL_CHECKS)} checks)")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    main()
