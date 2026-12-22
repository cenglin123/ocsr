"""Regression tests for native-subagent-grade mechanical reliability.

Covers:
1. OpenCodeAdapter pipes $prompt via stdin, never enables --auto implicitly,
   never appends cwd as a positional message arg, and never emits nonexistent --dir.
2. CodexAdapter always passes `-c 'approval_policy="never"'` on `codex exec`
   (fresh, resume, resume_argv, and preflight) — never top-level `-a never`
   which Codex drops for local exec.
3. _collision_report suppresses shared-workdir noise (matched by execution_dir),
   never pollutes global dispatch-log.jsonl with synthetic model="-" rows, and
   still fails with EXIT_PATH_COLLISION on genuine undeclared overwrites in
   dedicated output directories.
4. Empty/whitespace-only prompts are rejected before launch.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ocsr_backends as backends
import ocsr_dispatch as mod


def test_opencode_adapter_uses_stdin_and_never_appends_cwd_or_auto(tmp_path: Path):
    cfg = backends.ExecutionConfig(
        backend="opencode",
        cli_model="deepseek/deepseek-flash",
        provider="deepseek",
        family="deepseek",
        work_dir=str(tmp_path),
    )
    adapter = backends.get_backend_adapter("opencode")
    cwd_lit = mod._native_path_str(tmp_path).replace("'", "''")

    cmd = adapter.build_command_fragment(cfg, label="judge", cwd_literal=cwd_lit)
    assert cmd.startswith("$prompt | & opencode run --format json --standalone ")
    assert cwd_lit not in cmd
    assert "--dir" not in cmd
    assert "--auto" not in cmd

    cmd_resume = adapter.build_command_fragment(
        cfg, label="judge", cwd_literal=cwd_lit, resume_session="ses_abc123"
    )
    assert cmd_resume.startswith("$prompt | & opencode run --format json --standalone ")
    assert "--session 'ses_abc123'" in cmd_resume
    assert cwd_lit not in cmd_resume
    assert "--auto" not in cmd_resume

    preflight = adapter.build_preflight_fragment(cfg, cwd_literal=cwd_lit)
    assert preflight.startswith("$prompt | & opencode run --format json --standalone ")
    assert cwd_lit not in preflight
    assert "--auto" not in preflight

    resume_argv = adapter.build_resume_argv(
        {"cli_model": "deepseek/deepseek-flash", "work_dir": str(tmp_path)},
        "ses_abc123",
    )
    assert "--dir" not in resume_argv
    assert "--auto" not in resume_argv
    assert "<RESUME_PROMPT>" not in resume_argv
    assert resume_argv[:5] == ["opencode", "run", "--format", "json", "--standalone"]


def test_codex_adapter_uses_exec_config_approval_policy_never(tmp_path: Path):
    cfg = backends.ExecutionConfig(
        backend="codex",
        cli_model="gpt-6.2-sol",
        provider="openai",
        family="gpt",
        work_dir=str(tmp_path),
        sandbox="read-only",
        reasoning_effort="medium",
    )
    adapter = backends.get_backend_adapter("codex")
    cwd_lit = mod._native_path_str(tmp_path).replace("'", "''")

    cmd_fresh = adapter.build_command_fragment(cfg, label="audit", cwd_literal=cwd_lit)
    assert "$prompt | & codex exec -c 'approval_policy=\"never\"' " in cmd_fresh
    assert "codex -a never" not in cmd_fresh

    cmd_resume = adapter.build_command_fragment(
        cfg, label="audit", cwd_literal=cwd_lit, resume_session="thr_123"
    )
    assert "$prompt | & codex exec -c 'approval_policy=\"never\"' " in cmd_resume
    assert "resume --json" in cmd_resume

    preflight = adapter.build_preflight_fragment(cfg, cwd_literal=cwd_lit)
    assert "$prompt | & codex exec -c 'approval_policy=\"never\"' " in preflight

    resume_argv = adapter.build_resume_argv(
        {"cli_model": "gpt-6.2-sol", "sandbox_requested": "read-only"},
        "thr_123",
    )
    assert resume_argv[:4] == ["codex", "exec", "-c", 'approval_policy="never"']


def test_collision_report_shared_workdir_does_not_fail_or_pollute_telemetry(tmp_path: Path):
    (tmp_path / "base-build.log").write_text("old", encoding="utf-8")
    before = mod._snapshot_dir(tmp_path)
    (tmp_path / "base-build.log").write_text("updated build log", encoding="utf-8")
    (tmp_path / "base.exe").write_bytes(b"MZ")
    (tmp_path / "expected.md").write_text("# ok\n", encoding="utf-8")
    ledger = tmp_path / "ocsr-dispatch-ledger.jsonl"

    telemetry_calls: list[tuple] = []
    with patch.object(mod, "_append_telemetry", side_effect=lambda *a, **kw: telemetry_calls.append((a, kw))):
        rc = mod._collision_report(
            tmp_path, before, {"expected.md"}, ledger, shared_workdir=True
        )

    assert rc is False
    assert telemetry_calls == []
    rows = [json.loads(ln) for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert any(r.get("event") == "shared_workdir_changes" for r in rows)


def test_collision_report_dedicated_dir_never_emits_synthetic_worker_telemetry(tmp_path: Path):
    (tmp_path / "important.md").write_text("v1", encoding="utf-8")
    before = mod._snapshot_dir(tmp_path)
    (tmp_path / "important.md").write_text("v2-corrupted", encoding="utf-8")
    (tmp_path / "scratch.txt").write_text("side note", encoding="utf-8")
    ledger = tmp_path / "ocsr-dispatch-ledger.jsonl"

    telemetry_calls: list[tuple] = []
    with patch.object(mod, "_append_telemetry", side_effect=lambda *a, **kw: telemetry_calls.append((a, kw))):
        rc = mod._collision_report(
            tmp_path, before, {"expected.md"}, ledger, shared_workdir=False
        )

    assert rc is True
    assert telemetry_calls == []
    rows = [json.loads(ln) for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert rows[-1]["event"] == "path_anomaly"
    assert rows[-1]["overwritten"] == ["important.md"]
    assert rows[-1]["unexpected_new"] == ["scratch.txt"]


def test_dispatch_batch_rejects_empty_prompt_before_launch(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "_check_model_calls_disabled", lambda: None)
    monkeypatch.setattr(mod, "_validate_model_allowed", lambda _m: None)
    empty_prompt = tmp_path / "empty.txt"
    empty_prompt.write_text("   \n\t  ", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    dispatch_root = tmp_path / "dispatch_root"
    dispatch_root.mkdir()
    launched = []
    with patch.object(mod, "_launch_worker", side_effect=lambda wd: launched.append(wd)):
        rc = mod._dispatch_batch(
            workers=[{
                "prompt_file": str(empty_prompt),
                "model": "deepseek/deepseek-flash",
                "label": "empty-test",
                "output": out_dir / "empty-test.md",
                "prompt_size_bytes": 5,
                "backend": "opencode",
                "sandbox": None,
                "reasoning_effort": None,
                "artifact_mode": "worker-write",
            }],
            output_dir=out_dir,
            work_dir=tmp_path,
            dispatch_root=dispatch_root,
            watch=False,
        )
    assert rc == mod.EXIT_DETERMINISTIC_FAILURE
    assert launched == []
    assert list(dispatch_root.iterdir()) == []
    assert "prompt 文件为空或仅含空白" in capsys.readouterr().err


def test_dispatch_batch_rejects_bom_only_prompt_and_leaves_no_batch_dir(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "_check_model_calls_disabled", lambda: None)
    monkeypatch.setattr(mod, "_validate_model_allowed", lambda _m: None)
    good_prompt = tmp_path / "good.txt"
    good_prompt.write_text("do real work\n", encoding="utf-8")
    bom_prompt = tmp_path / "bom.txt"
    bom_prompt.write_bytes(b"\xef\xbb\xbf   \n")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    dispatch_root = tmp_path / "dispatch_root"
    dispatch_root.mkdir()
    launched = []
    with patch.object(mod, "_launch_worker", side_effect=lambda wd: launched.append(wd)):
        rc = mod._dispatch_batch(
            workers=[
                {
                    "prompt_file": str(good_prompt),
                    "model": "deepseek/deepseek-flash",
                    "label": "w1",
                    "output": out_dir / "w1.md",
                    "backend": "opencode",
                    "sandbox": None,
                    "reasoning_effort": None,
                    "artifact_mode": "worker-write",
                },
                {
                    "prompt_file": str(bom_prompt),
                    "model": "deepseek/deepseek-flash",
                    "label": "w2",
                    "output": out_dir / "w2.md",
                    "backend": "opencode",
                    "sandbox": None,
                    "reasoning_effort": None,
                    "artifact_mode": "worker-write",
                },
            ],
            output_dir=out_dir,
            work_dir=tmp_path,
            dispatch_root=dispatch_root,
            watch=False,
        )
    assert rc == mod.EXIT_DETERMINISTIC_FAILURE
    assert launched == []
    assert list(dispatch_root.iterdir()) == []
    assert "prompt 文件为空或仅含空白" in capsys.readouterr().err


def test_dispatch_batch_rejects_invalid_utf8_prompt_cleanly(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "_check_model_calls_disabled", lambda: None)
    monkeypatch.setattr(mod, "_validate_model_allowed", lambda _m: None)
    bad_prompt = tmp_path / "bad.txt"
    bad_prompt.write_bytes(b"\xff\xfeinvalid")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    dispatch_root = tmp_path / "dispatch_root"
    dispatch_root.mkdir()
    launched = []
    with patch.object(mod, "_launch_worker", side_effect=lambda wd: launched.append(wd)):
        rc = mod._dispatch_batch(
            workers=[{
                "prompt_file": str(bad_prompt),
                "model": "deepseek/deepseek-flash",
                "label": "bad-utf8",
                "output": out_dir / "bad.md",
                "backend": "opencode",
                "sandbox": None,
                "reasoning_effort": None,
                "artifact_mode": "worker-write",
            }],
            output_dir=out_dir,
            work_dir=tmp_path,
            dispatch_root=dispatch_root,
            watch=False,
        )
    assert rc == mod.EXIT_DETERMINISTIC_FAILURE
    assert launched == []
    assert list(dispatch_root.iterdir()) == []
    assert "无法读取 UTF-8 prompt 文件" in capsys.readouterr().err


def test_dispatch_batch_rejects_colliding_and_windows_unsafe_worker_dir_labels(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "_check_model_calls_disabled", lambda: None)
    monkeypatch.setattr(mod, "_validate_model_allowed", lambda _m: None)
    p1 = tmp_path / "p1.txt"
    p2 = tmp_path / "p2.txt"
    p1.write_text("prompt 1\n", encoding="utf-8")
    p2.write_text("prompt 2\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    dispatch_root = tmp_path / "dispatch_root"
    dispatch_root.mkdir()
    launched = []
    with patch.object(mod, "_launch_worker", side_effect=lambda wd: launched.append(wd)):
        rc = mod._dispatch_batch(
            workers=[
                {
                    "prompt_file": str(p1),
                    "model": "deepseek/deepseek-flash",
                    "label": "a b",
                    "output": out_dir / "a b.md",
                    "backend": "opencode",
                    "sandbox": None,
                    "reasoning_effort": None,
                    "artifact_mode": "worker-write",
                },
                {
                    "prompt_file": str(p2),
                    "model": "deepseek/deepseek-flash",
                    "label": "a_b",
                    "output": out_dir / "a_b.md",
                    "backend": "opencode",
                    "sandbox": None,
                    "reasoning_effort": None,
                    "artifact_mode": "worker-write",
                },
            ],
            output_dir=out_dir,
            work_dir=tmp_path,
            dispatch_root=dispatch_root,
            watch=False,
        )
    assert rc == mod.EXIT_DETERMINISTIC_FAILURE
    assert launched == []
    assert list(dispatch_root.iterdir()) == []
    assert "worker 目录名冲突" in capsys.readouterr().err

    # Trailing dot ("job.") is silently stripped on Windows and collides with "job"
    with patch.object(mod, "_launch_worker", side_effect=lambda wd: launched.append(wd)):
        rc_dot = mod._dispatch_batch(
            workers=[{
                "prompt_file": str(p1),
                "model": "deepseek/deepseek-flash",
                "label": "job.",
                "output": out_dir / "job_dot.md",
                "backend": "opencode",
                "sandbox": None,
                "reasoning_effort": None,
                "artifact_mode": "worker-write",
            }],
            output_dir=out_dir,
            work_dir=tmp_path,
            dispatch_root=dispatch_root,
            watch=False,
        )
    assert rc_dot == mod.EXIT_DETERMINISTIC_FAILURE
    assert launched == []
    assert list(dispatch_root.iterdir()) == []
    assert "worker 目录名不合法" in capsys.readouterr().err

    for bad_label in ("COM\u00b9.log", "LPT\u00b2", "CONIN$", "CONOUT$", "x" * 256, "\U0001f600" * 128, "job\ud800"):
        with patch.object(mod, "_launch_worker", side_effect=lambda wd: launched.append(wd)):
            rc_bad = mod._dispatch_batch(
                workers=[{
                    "prompt_file": str(p1),
                    "model": "deepseek/deepseek-flash",
                    "label": bad_label,
                    "output": out_dir / "bad_lbl.md",
                    "backend": "opencode",
                    "sandbox": None,
                    "reasoning_effort": None,
                    "artifact_mode": "worker-write",
                }],
                output_dir=out_dir,
                work_dir=tmp_path,
                dispatch_root=dispatch_root,
                watch=False,
            )
        assert rc_bad == mod.EXIT_DETERMINISTIC_FAILURE
        assert launched == []
        assert list(dispatch_root.iterdir()) == []
        err_line = capsys.readouterr().err.strip()
        assert err_line.startswith("❌ worker 目录名不合法（含保留名/非法字符/超长或末尾点空格）:")


def test_dispatch_batch_catches_prompt_stat_permission_error(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "_check_model_calls_disabled", lambda: None)
    monkeypatch.setattr(mod, "_validate_model_allowed", lambda _m: None)
    p1 = tmp_path / "locked.txt"
    p1.write_text("hello\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    dispatch_root = tmp_path / "dispatch_root"
    dispatch_root.mkdir()
    orig_is_file = Path.is_file

    def fake_is_file(self: Path):
        if self == p1:
            raise PermissionError("access denied")
        return orig_is_file(self)

    monkeypatch.setattr(Path, "is_file", fake_is_file)
    rc = mod._dispatch_batch(
        workers=[{
            "prompt_file": str(p1),
            "model": "deepseek/deepseek-flash",
            "label": "locked-worker",
            "output": out_dir / "locked.md",
            "backend": "opencode",
            "sandbox": None,
            "reasoning_effort": None,
            "artifact_mode": "worker-write",
        }],
        output_dir=out_dir,
        work_dir=tmp_path,
        dispatch_root=dispatch_root,
        watch=False,
    )
    assert rc == mod.EXIT_DETERMINISTIC_FAILURE
    assert list(dispatch_root.iterdir()) == []
    assert capsys.readouterr().err.strip() == f"❌ 无法访问 prompt 文件 {p1}: access denied"


def test_collision_report_shared_workdir_warns_without_ledger(tmp_path: Path, capsys):
    (tmp_path / "build.log").write_text("v1", encoding="utf-8")
    before = mod._snapshot_dir(tmp_path)
    (tmp_path / "build.log").write_text("v2-updated", encoding="utf-8")
    rc = mod._collision_report(tmp_path, before, {"expected.md"}, ledger=None, shared_workdir=True)
    assert rc is False
    err = capsys.readouterr().err
    assert "build.log" in err
