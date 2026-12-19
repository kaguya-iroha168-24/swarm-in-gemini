#!/usr/bin/env python3
"""Comprehensive end-to-end test suite for SwarminG (swarm.py v2.0)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SWARM_PY = Path(__file__).resolve().parent.parent / "swarm.py"


def run(args: list[str], cwd: Path, expect_ok: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        [sys.executable, str(SWARM_PY), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if expect_ok and res.returncode != 0:
        raise AssertionError(f"Command failed: {args}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
    if not expect_ok and res.returncode == 0:
        raise AssertionError(f"Command unexpectedly succeeded: {args}\nSTDOUT:\n{res.stdout}")
    return res


def run_git(args: list[str], cwd: Path) -> None:
    res = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise AssertionError(f"git {args} failed: {res.stderr}")


def load_state(cwd: Path) -> dict:
    rid = (cwd / ".swarm" / "LATEST").read_text(encoding="utf-8").strip()
    return json.loads((cwd / ".swarm" / rid / "swarm.json").read_text(encoding="utf-8"))


def test_all() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="swarming_test_"))
    try:
        # 0. Initialize a real git repo for workspace tests
        run_git(["init"], tmp)
        run_git(["config", "user.email", "test@example.com"], tmp)
        run_git(["config", "user.name", "SwarminG Test"], tmp)
        (tmp / "app.py").write_text("print('v1')\n", encoding="utf-8")
        run_git(["add", "app.py"], tmp)
        run_git(["commit", "-m", "initial"], tmp)

        # 1. Init, title, and models
        r = run(["init", "--title", "SwarminG Core", "--wave", "2", "--default-model", "default"], tmp)
        assert "wave=2" in r.stdout
        run(["title", "--title", "SwarminG Core v2"], tmp)
        r = run(["models", "--all"], tmp)
        assert "flash-lite" in r.stdout

        # 2. Batch-add with channels, priority, worktree, clone, and DAG dependency
        batch = {
            "channels": [{"name": "core", "topic": "core implementation"}],
            "workers": [
                {"name": "builder", "channels": ["core"], "workspace": "share", "priority": "high", "model": "pro", "brief": "Edit app.py to v2"},
                {"name": "cloner", "channels": ["core"], "workspace": "branch", "priority": "normal", "brief": "Add clone.txt"},
                {"name": "example", "channels": ["core"], "priority": "low", "brief": "Idle test for email regex"},
                {"name": "verifier", "channels": ["core"], "depends_on": ["builder"], "model": "flash", "brief": "Verify builder"},
            ],
        }
        r = run(["batch-add", "--json", json.dumps(batch)], tmp)
        assert "Batch-added 4 worker(s)" in r.stdout

        # 3. Model and reasoning hot-switch
        r = run(["model", "--name", "cloner", "--model", "flash", "--reasoning", "low", "--reason", "fast task"], tmp)
        assert "cloner (default->flash)" in r.stdout
        r = run(["reasoning", "--name", "builder", "--level", "xhigh", "--reason", "critical parser"], tmp)
        assert "builder (auto->xhigh)" in r.stdout

        # 4. Pin and KV blackboard
        run(["pin", "add", "--title", "No Breaking API", "--text", "Keep CLI flags backward compatible"], tmp)
        run(["kv", "set", "--key", "spec_v", "--value", "2.0"], tmp)
        assert run(["kv", "get", "--key", "spec_v"], tmp).stdout.strip() == "2.0"

        # 5. Wave-capped prompts (wave=2 -> builder[high] and cloner[normal]; example stays waiting; verifier blocked)
        r = run(["prompts"], tmp)
        assert "Dispatching 2 worker(s)" in r.stdout
        assert "Deferred to next wave: 1" in r.stdout
        st = load_state(tmp)
        assert st["roster"]["builder"]["state"] == "working"
        assert st["roster"]["cloner"]["state"] == "working"
        assert st["roster"]["example"]["state"] == "waiting"
        assert st["roster"]["verifier"]["state"] == "waiting"

        # Verify shared_context, model_name, and reasoning protocol rendered in builder prompt
        b_prompt = Path(st["jobs"]["builder:t1"]["prompt_path"]).read_text(encoding="utf-8")
        assert "Pinned Model: pro" in b_prompt
        assert "Reasoning Level: xhigh" in b_prompt
        assert "XHIGH (Maximum Rigor / Adversarial)" in b_prompt
        assert "No Breaking API" in b_prompt
        assert "spec_v: 2.0" in b_prompt

        # 6. Lenient JSON collection, KV write, helper spawn, screenshot extraction, and [done] DAG unlock
        b_wd = Path(st["roster"]["builder"]["working_dir"])
        (b_wd / "app.py").write_text("print('v2 from builder')\n", encoding="utf-8")
        b_out = Path(st["jobs"]["builder:t1"]["post_out"])
        b_payload = {
            "from": "builder",
            "channel": "core",
            "text": "@coordinator [done] Updated app.py for user@example.com.\nScreenshot: /tmp/ui.png | Updated parser UI",
            "set_kv": {"builder_status": "ready"},
            "add_helpers": [{"name": "helper-a", "brief": "Check edge case", "model": "flash"}],
        }
        b_out.write_text("Here is my JSON output:\n```json\n" + json.dumps(b_payload) + "\n```\nThanks!", encoding="utf-8")

        c_wd = Path(st["roster"]["cloner"]["working_dir"])
        (c_wd / "clone.txt").write_text("from clone\n", encoding="utf-8")
        c_out = Path(st["jobs"]["cloner:t1"]["post_out"])
        c_out.write_text("BROKEN NOT JSON {{{", encoding="utf-8")

        r = run(["check"], tmp)
        assert "READY" in r.stdout and "INVALID_JSON" in r.stdout

        r = run(["collect"], tmp)
        assert "Collected: 1" in r.stdout and "Invalid JSON: 1" in r.stdout

        r = run(["recover", "--all-missing"], tmp)
        assert "Recovered 1 job(s)" in r.stdout
        st = load_state(tmp)
        assert st["roster"]["cloner"]["state"] == "waiting"
        assert st["roster"]["cloner"]["turns_run"] == 0
        assert st["roster"]["builder"]["done"] is True
        assert st["kv"]["builder_status"]["value"] == "ready"
        assert "helper-a" in st["roster"]
        assert len(st["screenshots"]) == 1

        # Email-safe mentions and @coordinator recognition
        b_post = [p for p in st["board"] if p["from"] == "builder"][-1]
        assert "example" not in b_post["direct_mentions"]
        assert b_post["mentions_coordinator"] is True

        # 7. Git diff, kill guard, land, and clean kill
        r = run(["diff", "--name", "builder", "--stat"], tmp)
        assert "app.py" in r.stdout

        r = run(["kill", "--name", "builder"], tmp, expect_ok=False)
        assert "Refusing to kill 'builder'" in r.stderr

        run(["land", "--name", "builder", "--strategy", "merge"], tmp)
        assert "v2 from builder" in (tmp / "app.py").read_text(encoding="utf-8")

        run(["land", "--name", "cloner", "--strategy", "merge"], tmp)
        assert (tmp / "clone.txt").read_text(encoding="utf-8").strip() == "from clone"

        r = run(["kill", "--name", "builder", "--reason", "landed"], tmp)
        assert "WARNING: Surviving helper(s)" in r.stdout and "helper-a" in r.stdout

        # 8. Rich fork from coordinator
        run(["add", "--name", "forked", "--fork", "coordinator", "--brief", "Continue review"], tmp)
        st = load_state(tmp)
        fork_snap = Path(st["roster"]["forked"]["fork_context_file"]).read_text(encoding="utf-8")
        assert "No Breaking API" in fork_snap and "builder_status" in fork_snap

        # 9. Plan, dashboard, and summary
        run([
            "plan",
            "--goal-title", "Ship SwarminG Core",
            "--goal-line", "Build, verify, and land cleanly.",
            "--tasks-json", '{"builder":"Build v2","verifier":"Verify build"}',
            "--threads-json", '[{"id":"t1","title":"Core Build","goal":"Land v2","tasks":["builder","verifier"]}]',
        ], tmp)
        r = run(["dashboard"], tmp)
        assert "Screenshot Timeline" in r.stdout
        assert "Ship SwarminG Core" in r.stdout
        r = run(["summary"], tmp)
        assert "Swarm Summary" in r.stdout

        # 10. Monitor escalation and DORMANT
        run(["read", "--since", "0"], tmp)
        run(["post", "--to", "@verifier", "--text", "please confirm"], tmp)
        for n in ("cloner", "example", "helper-a", "forked"):
            run(["kill", "--name", n, "--force"], tmp)
        run(["prompts"], tmp)
        st = load_state(tmp)
        Path(st["jobs"]["verifier:t1"]["post_out"]).write_text("NO OUTPUT", encoding="utf-8")
        run(["collect"], tmp)
        m1 = run(["monitor"], tmp)
        assert "@verifier [stall]" in m1.stdout
        m2 = run(["monitor"], tmp)
        assert "@coordinator [stall] @verifier has not answered" in m2.stdout

        run(["post", "--from", "coordinator", "--text", "[done] Shipped to ops@example.com"], tmp)
        m3 = run(["monitor"], tmp)
        assert "MONITOR DORMANT" in m3.stdout

        print("ALL 10 SWARMING END-TO-END TEST SUITES PASSED!")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_all()
