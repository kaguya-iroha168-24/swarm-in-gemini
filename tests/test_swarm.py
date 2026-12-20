#!/usr/bin/env python3
"""Comprehensive end-to-end test suite for swarm-in-gemini (swarm.py v1.0.1) covering core + P0 + P1 + P2."""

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
        errors="replace",
    )
    if expect_ok and res.returncode != 0:
        raise AssertionError(f"Command failed: {args}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
    if not expect_ok and res.returncode == 0:
        raise AssertionError(f"Command unexpectedly succeeded: {args}\nSTDOUT:\n{res.stdout}")
    return res


def run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode != 0:
        raise AssertionError(f"git {args} failed: {res.stderr}")
    return res


def init_git_repo(path: Path) -> None:
    run_git(["init"], path)
    run_git(["config", "user.email", "test@example.com"], path)
    run_git(["config", "user.name", "swarm-in-gemini Test"], path)
    (path / "app.py").write_text("print('v1')\n", encoding="utf-8")
    run_git(["add", "app.py"], path)
    run_git(["commit", "-m", "initial"], path)


def load_state(cwd: Path) -> dict:
    rid = (cwd / ".swarm" / "LATEST").read_text(encoding="utf-8").strip()
    return json.loads((cwd / ".swarm" / rid / "swarm.json").read_text(encoding="utf-8"))


def run_dir_of(cwd: Path) -> Path:
    rid = (cwd / ".swarm" / "LATEST").read_text(encoding="utf-8").strip()
    return cwd / ".swarm" / rid


# ---------------- Suite 1: Core + P0.3 Fenced Leases + P0.4 Guards + Dashboard + Monitor ----------------


def test_core_leases_and_guards() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="sig_core_"))
    try:
        init_git_repo(tmp)
        r = run(["init", "--title", "Core Suite", "--wave", "2", "--default-model", "default"], tmp)
        assert "wave=2" in r.stdout
        assert load_state(tmp)["version"] == "1.1.0"
        assert load_state(tmp)["repo_root"]

        run(["title", "--title", "Core Suite v1.0.1"], tmp)
        assert "flash-lite" in run(["models", "--all"], tmp).stdout
        run(["models", "--discover"], tmp)  # P2.3 graceful headless probe

        batch = {
            "channels": [{"name": "core", "topic": "core implementation"}],
            "workers": [
                {"name": "builder", "channels": ["core"], "workspace": "share", "priority": "high", "model": "pro", "brief": "Edit app.py to v2"},
                {"name": "cloner", "channels": ["core"], "workspace": "branch", "priority": "normal", "brief": "Add clone.txt"},
                {"name": "example", "channels": ["core"], "priority": "low", "brief": "Idle test for email regex"},
                {"name": "verifier", "channels": ["core"], "depends_on": ["builder"], "model": "flash", "brief": "Verify builder"},
            ],
        }
        assert "Batch-added 4 worker(s)" in run(["batch-add", "--json", json.dumps(batch)], tmp).stdout

        assert "cloner (default->flash)" in run(["model", "--name", "cloner", "--model", "flash", "--reasoning", "low"], tmp).stdout
        assert "builder (auto->xhigh)" in run(["reasoning", "--name", "builder", "--level", "xhigh"], tmp).stdout

        run(["pin", "add", "--title", "No Breaking API", "--text", "Keep CLI flags backward compatible"], tmp)
        run(["kv", "set", "--key", "spec_v", "--value", "1.0.1"], tmp)
        assert run(["kv", "get", "--key", "spec_v"], tmp).stdout.strip() == "1.0.1"

        # Wave-capped dispatch (wave=2)
        r = run(["prompts"], tmp)
        assert "Dispatching 2 worker(s)" in r.stdout
        assert "Deferred to next wave: 1" in r.stdout
        st = load_state(tmp)
        b_job = st["jobs"]["builder:t1_a1"]
        c_job = st["jobs"]["cloner:t1_a1"]
        assert b_job["attempt"] == 1 and len(b_job["lease_id"]) == 12
        b_prompt = Path(b_job["prompt_path"]).read_text(encoding="utf-8")
        assert "XHIGH (Maximum Rigor / Adversarial)" in b_prompt
        assert b_job["lease_id"] in b_prompt

        # Builder writes valid prose-wrapped JSON + spawns a share-workspace helper
        b_wd = Path(st["roster"]["builder"]["working_dir"])
        (b_wd / "app.py").write_text("print('v2 from builder')\n", encoding="utf-8")
        b_payload = {
            "from": "builder",
            "lease_id": b_job["lease_id"],
            "channel": "core",
            "text": "@coordinator [done] Updated app.py for user@example.com.\nScreenshot: /tmp/ui.png | Updated parser UI",
            "set_kv": {"builder_status": "ready"},
            "add_helpers": [{"name": "helper-a", "brief": "Helper with worktree", "workspace": "share", "model": "flash"}],
        }
        Path(b_job["post_out"]).write_text("Output:\n```json\n" + json.dumps(b_payload) + "\n```\n", encoding="utf-8")

        # Cloner writes broken JSON -> test fenced recovery (P0.3)
        c_wd = Path(st["roster"]["cloner"]["working_dir"])
        (c_wd / "clone.txt").write_text("from clone\n", encoding="utf-8")
        Path(c_job["post_out"]).write_text("BROKEN NOT JSON {{{", encoding="utf-8")

        r = run(["check"], tmp)
        assert "READY" in r.stdout and "INVALID_JSON" in r.stdout

        r = run(["collect"], tmp)
        assert "Collected: 1" in r.stdout and "Invalid JSON: 1" in r.stdout

        # P0.3 Recover MUST NOT decrement turns_run and MUST mint attempt a2 with new lease_id
        run(["recover", "--all-missing"], tmp)
        st = load_state(tmp)
        assert st["roster"]["cloner"]["turns_run"] == 1
        assert st["roster"]["cloner"]["pending_retry"] == {"turn": 1, "attempt": 2}
        assert st["jobs"]["cloner:t1_a1"]["status"] == "recovered"

        # Re-dispatch cloner -> creates cloner:t1_a2 with new lease_id
        run(["prompts", "--agents", "cloner"], tmp)
        st = load_state(tmp)
        c_job2 = st["jobs"]["cloner:t1_a2"]
        assert c_job2["attempt"] == 2 and c_job2["lease_id"] != c_job["lease_id"]

        # Simulate stale lease_id written to a2 -> MUST be stale_ignored without mutating board/KV!
        stale_payload = {
            "from": "cloner",
            "lease_id": c_job["lease_id"],  # OLD lease_id!
            "channel": "core",
            "text": "@coordinator [done] stale attempt",
            "set_kv": {"should_not_exist": "bad"},
        }
        Path(c_job2["post_out"]).write_text(json.dumps(stale_payload), encoding="utf-8")
        r = run(["collect"], tmp)
        assert "Stale ignored: 1" in r.stdout
        st = load_state(tmp)
        assert "should_not_exist" not in st["kv"]
        assert st["jobs"]["cloner:t1_a2"]["status"] == "stale_ignored"

        # Email-safe mentions & @coordinator recognition
        b_post = [p for p in st["board"] if p["from"] == "builder"][-1]
        assert "example" not in b_post["direct_mentions"]
        assert b_post["mentions_coordinator"] is True

        # P0.4: Helper-kill guard inside collect (helper-a makes an unlanded edit -> parent kill_helpers must be BLOCKED!)
        h_wd = Path(st["roster"]["helper-a"]["working_dir"])
        (h_wd / "helper_file.py").write_text("x = 1\n", encoding="utf-8")
        run(["post", "--to", "@builder", "--text", "try killing helper-a"], tmp)
        run(["prompts", "--agents", "builder"], tmp)
        st = load_state(tmp)
        b_job2 = st["jobs"]["builder:t2_a1"]
        Path(b_job2["post_out"]).write_text(
            json.dumps({
                "from": "builder",
                "lease_id": b_job2["lease_id"],
                "text": "@coordinator tried killing helper-a",
                "kill_helpers": [{"name": "helper-a", "reason": "cleanup"}],
            }),
            encoding="utf-8",
        )
        r = run(["collect"], tmp)
        assert "BLOCKED builder kill_helper `helper-a`" in r.stdout
        assert load_state(tmp)["roster"]["helper-a"]["state"] != "killed"

        # P0.2 + P0.4: Land builder, then make a post-land commit -> kill MUST refuse without --force!
        run(["land", "--name", "builder", "--strategy", "merge", "--check-ast"], tmp)
        assert "v2 from builder" in (tmp / "app.py").read_text(encoding="utf-8")
        assert load_state(tmp)["roster"]["builder"]["landed_commit"]

        # Post-land edit in builder worktree -> kill guard MUST catch it!
        (b_wd / "app.py").write_text("print('v3 post-land')\n", encoding="utf-8")
        run_git(["add", "app.py"], b_wd)
        run_git(["commit", "-m", "post-land edit"], b_wd)
        r = run(["kill", "--name", "builder"], tmp, expect_ok=False)
        assert "Refusing to kill 'builder'" in r.stderr

        # Re-land v3 and now kill succeeds cleanly
        run(["land", "--name", "builder", "--strategy", "merge", "--check-ast"], tmp)
        assert "v3 post-land" in (tmp / "app.py").read_text(encoding="utf-8")
        r = run(["kill", "--name", "builder", "--reason", "landed"], tmp)
        assert "WARNING: Surviving helper(s)" in r.stdout and "helper-a" in r.stdout

        # Land cloner (git-clone) via merge
        run(["land", "--name", "cloner", "--strategy", "merge"], tmp)
        assert (tmp / "clone.txt").read_text(encoding="utf-8").strip() == "from clone"

        # Fork, plan, dashboard, summary, monitor escalation, DORMANT
        run(["add", "--name", "forked", "--fork", "coordinator", "--brief", "Review"], tmp)
        fork_snap = Path(load_state(tmp)["roster"]["forked"]["fork_context_file"]).read_text(encoding="utf-8")
        assert "No Breaking API" in fork_snap and "builder_status" in fork_snap

        run([
            "plan",
            "--goal-title", "Ship swarm-in-gemini",
            "--goal-line", "Build, verify, and land cleanly.",
            "--tasks-json", '{"builder":"Build","verifier":"Verify"}',
            "--threads-json", '[{"id":"t1","title":"Core","goal":"Land cleanly","tasks":["builder","verifier"]}]',
        ], tmp)
        assert "Screenshot Timeline" in run(["dashboard"], tmp).stdout
        assert "Swarm Summary" in run(["summary"], tmp).stdout

        run(["read", "--since", "0"], tmp)
        run(["post", "--to", "@verifier", "--text", "please confirm"], tmp)
        for n in ("cloner", "example", "helper-a", "forked"):
            run(["kill", "--name", n, "--force"], tmp)
        run(["prompts"], tmp)
        st = load_state(tmp)
        Path(st["jobs"]["verifier:t1_a1"]["post_out"]).write_text("NO OUTPUT", encoding="utf-8")
        run(["collect"], tmp)
        assert "@verifier [stall]" in run(["monitor"], tmp).stdout
        assert "@coordinator [stall] @verifier has not answered" in run(["monitor"], tmp).stdout

        run(["post", "--from", "coordinator", "--text", "[done] Shipped to ops@example.com"], tmp)
        assert "MONITOR DORMANT" in run(["monitor"], tmp).stdout
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Suite 2: P0.1 Parallel state_lock() ----------------


def test_p0_parallel_state_lock() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="sig_lock_"))
    try:
        run(["init", "--title", "Lock Test"], tmp)
        procs = [
            subprocess.Popen(
                [sys.executable, str(SWARM_PY), "post", "--text", f"parallel msg {i}"],
                cwd=str(tmp),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            for i in range(10)
        ]
        for p in procs:
            out, err = p.communicate(timeout=30)
            assert p.returncode == 0, f"Parallel post failed: {err}\n{out}"

        st = load_state(tmp)
        seqs = [entry["seq"] for entry in st["board"]]
        assert seqs == list(range(1, 11)), f"Expected 1..10, got {seqs}"
        board_md = (run_dir_of(tmp) / "board.md").read_text(encoding="utf-8")
        for i in range(1, 11):
            assert f"### #{i} |" in board_md
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Suite 3: P0.2 Virtual merge-tree dry-run & Pre-Land Gates ----------------


def test_p0_preland_gates_and_virtual_merge() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="sig_gates_"))
    try:
        init_git_repo(tmp)
        run(["init", "--title", "Gates Test"], tmp)

        # 1. Empty diff guard
        run(["add", "--name", "empty-w", "--workspace", "share", "--brief", "no edits"], tmp)
        r = run(["land", "--name", "empty-w"], tmp, expect_ok=False)
        assert "unverified/empty" in r.stderr
        assert load_state(tmp)["roster"]["empty-w"]["landed"] is False

        # 2. Sensitive-path deny-list (.env)
        run(["add", "--name", "env-w", "--workspace", "share", "--brief", "writes .env"], tmp)
        env_wd = Path(load_state(tmp)["roster"]["env-w"]["working_dir"])
        (env_wd / ".env").write_text("SECRET=123\n", encoding="utf-8")
        r = run(["land", "--name", "env-w"], tmp, expect_ok=False)
        assert "Sensitive-path deny-list" in r.stderr

        # 3. Conflict marker scan
        run(["add", "--name", "mark-w", "--workspace", "share", "--brief", "conflict markers"], tmp)
        mark_wd = Path(load_state(tmp)["roster"]["mark-w"]["working_dir"])
        (mark_wd / "app.py").write_text("<<<<<<< HEAD\nx=1\n=======\nx=2\n>>>>>>> other\n", encoding="utf-8")
        r = run(["land", "--name", "mark-w"], tmp, expect_ok=False)
        assert "conflict markers" in r.stderr.lower()

        # 4. --check-ast catches syntax error
        run(["add", "--name", "ast-w", "--workspace", "share", "--brief", "bad python"], tmp)
        ast_wd = Path(load_state(tmp)["roster"]["ast-w"]["working_dir"])
        (ast_wd / "bad.py").write_text("def broken(:\n  pass\n", encoding="utf-8")
        r = run(["land", "--name", "ast-w", "--check-ast"], tmp, expect_ok=False)
        assert "AST syntax check failed" in r.stderr

        # 5. --verify-cmd failing aborts land and keeps landed == False
        run(["add", "--name", "ver-w", "--workspace", "share", "--brief", "valid file"], tmp)
        ver_wd = Path(load_state(tmp)["roster"]["ver-w"]["working_dir"])
        (ver_wd / "ok.py").write_text("x = 42\n", encoding="utf-8")
        r = run(["land", "--name", "ver-w", "--verify-cmd", f'"{sys.executable}" -c "import sys; sys.exit(1)"'], tmp, expect_ok=False)
        assert "--verify-cmd failed" in r.stderr
        assert load_state(tmp)["roster"]["ver-w"]["landed"] is False

        # 6. Virtual conflict check on --dry-run (ZERO working-tree mutation!)
        run(["add", "--name", "conf-w", "--workspace", "share", "--brief", "conflicting edit"], tmp)
        conf_wd = Path(load_state(tmp)["roster"]["conf-w"]["working_dir"])
        (conf_wd / "app.py").write_text("print('worker conflict')\n", encoding="utf-8")
        run_git(["add", "app.py"], conf_wd)
        run_git(["commit", "-m", "worker change"], conf_wd)
        # Main also modifies app.py differently
        (tmp / "app.py").write_text("print('main conflict')\n", encoding="utf-8")
        run_git(["add", "app.py"], tmp)
        run_git(["commit", "-m", "main change"], tmp)
        head_before = run_git(["rev-parse", "HEAD"], tmp).stdout.strip()
        r = run(["land", "--name", "conf-w", "--strategy", "merge", "--dry-run"], tmp, expect_ok=False)
        assert "conflict" in r.stderr.lower()
        assert run_git(["rev-parse", "HEAD"], tmp).stdout.strip() == head_before
        assert run_git(["status", "--porcelain", "--untracked-files=no"], tmp).stdout.strip() == ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Suite 4: P1.1 DFS Cycle Detection + P1.2 Loop-Breaker & Budget ----------------


def test_p1_dag_cycles_and_loop_breaker() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="sig_p1_"))
    try:
        run(["init", "--title", "DAG & Loop", "--max-pair-exchanges", "4", "--max-waves", "1"], tmp)
        run(["add", "--name", "a", "--depends-on", "b", "--brief", "depends on b"], tmp)
        before_json = (run_dir_of(tmp) / "swarm.json").read_text(encoding="utf-8")

        # P1.1: Adding b -> a MUST fail with Cycle detected without modifying swarm.json
        r = run(["add", "--name", "b", "--depends-on", "a", "--brief", "cycle"], tmp, expect_ok=False)
        assert "Cycle detected" in r.stderr
        assert (run_dir_of(tmp) / "swarm.json").read_text(encoding="utf-8") == before_json

        # P1.1: Batch-add cycle also rejected cleanly
        cyc_batch = [
            {"name": "x", "depends_on": ["y"], "brief": "x"},
            {"name": "y", "depends_on": ["x"], "brief": "y"},
        ]
        r = run(["batch-add", "--json", json.dumps(cyc_batch)], tmp, expect_ok=False)
        assert "Cycle detected" in r.stderr

        # P1.2: Pair ping-pong loop-breaker (threshold=4)
        run(["add", "--name", "p1", "--brief", "p1"], tmp)
        run(["add", "--name", "p2", "--brief", "p2"], tmp)
        for i in range(4):
            sender, target = ("p1", "@p2") if i % 2 == 0 else ("p2", "@p1")
            run(["post", "--from", sender, "--to", target, "--text", f"ping {i}"], tmp)
        st = load_state(tmp)
        assert "p1<->p2" in st["loop_blocked_pairs"]
        assert any("[loop-guard]" in p["text"] for p in st["board"])

        # P1.2: Budget circuit breaker (max_waves=1)
        run(["prompts"], tmp)  # Wave 1 succeeds
        r = run(["prompts"], tmp, expect_ok=False)
        assert "Run budget exceeded" in r.stderr
        run(["prompts", "--override-budget"], tmp)  # Override works
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Suite 5: P1.3 Bisecting land-queue + P1.4 SHA-256 Audit Ledger ----------------


def test_p1_land_queue_bisect_and_audit() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="sig_queue_"))
    try:
        init_git_repo(tmp)
        run(["init", "--title", "Queue & Audit"], tmp)

        for name, fname, content in (
            ("good1", "good1.py", "VAL = 1\n"),
            ("bad", "bad.py", "def broken(:\n  pass\n"),
            ("good2", "good2.py", "VAL = 2\n"),
        ):
            run(["add", "--name", name, "--workspace", "share", "--brief", f"write {fname}"], tmp)
            wd = Path(load_state(tmp)["roster"][name]["working_dir"])
            (wd / fname).write_text(content, encoding="utf-8")

        r = run(["land-queue", "--names", "good1,bad,good2", "--check-ast", "--bisect", "--parallel-gates"], tmp)
        assert "good1" in r.stdout and "good2" in r.stdout and "ISOLATED FAILURE [bad]" in r.stdout
        assert (tmp / "good1.py").exists()
        assert (tmp / "good2.py").exists()
        assert not (tmp / "bad.py").exists()
        st = load_state(tmp)
        assert st["roster"]["good1"]["landed"] is True
        assert st["roster"]["good2"]["landed"] is True
        assert st["roster"]["bad"]["landed"] is False

        # P1.4: SHA-256 Audit verification passes, then detects 1-char tamper
        assert "verified" in run(["audit", "--verify"], tmp).stdout.lower()
        audit_path = run_dir_of(tmp) / "audit.jsonl"
        lines = audit_path.read_text(encoding="utf-8").splitlines()
        assert len(lines) >= 3
        mid = len(lines) // 2
        orig_line = lines[mid]
        lines[mid] = orig_line.replace("coordinator", "evil-hacker")
        assert lines[mid] != orig_line, "Test failed to tamper audit line"
        audit_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        r = run(["audit", "--verify"], tmp, expect_ok=False)
        assert f"line {mid + 1}" in r.stderr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Suite 6: P2.1 Blind Review Channels + P2.2 Mention ACL ----------------


def test_p2_blind_channels_and_acl() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="sig_p2_"))
    try:
        run(["init", "--title", "Blind & ACL"], tmp)
        run(["channel", "create", "--channel", "audit", "--topic", "blind audit", "--blind"], tmp)
        run(["add", "--name", "rev1", "--channels", "audit", "--brief", "blind rev 1"], tmp)
        run(["add", "--name", "rev2", "--channels", "audit", "--brief", "blind rev 2"], tmp)
        run(["post", "--from", "rev1", "--channel", "audit", "--text", "SECRET_FINDING_ALPHA"], tmp)

        # Before reveal: rev2 MUST NOT see rev1's post; coordinator CAN see it
        assert "SECRET_FINDING_ALPHA" not in run(["read", "--as", "rev2", "--channel", "audit"], tmp).stdout
        assert "SECRET_FINDING_ALPHA" in run(["read", "--channel", "audit"], tmp).stdout

        # After reveal: rev2 CAN see rev1's post
        run(["channel", "reveal", "--channel", "audit"], tmp)
        assert "SECRET_FINDING_ALPHA" in run(["read", "--as", "rev2", "--channel", "audit"], tmp).stdout

        # P2.2 Mention ACL
        run(["add", "--name", "restricted", "--allow-mentions", "rev1", "--brief", "can only ping rev1"], tmp)
        r = run(["post", "--from", "restricted", "--text", "@rev1 @rev2 @all hello"], tmp)
        assert "acl_denied=" in r.stdout
        last_post = load_state(tmp)["board"][-1]
        assert last_post["direct_mentions"] == ["rev1"]
        assert last_post["broadcast_all"] is False
        assert "@rev2" in last_post["denied_mentions"] and "@all" in last_post["denied_mentions"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Suite 7: --owns, Executable Postconditions + Auto-Escalate, Presets, and HTML Dashboard ----------------


def test_gemini_app_power_features() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="sig_power_"))
    try:
        init_git_repo(tmp)
        run(["init", "--title", "Power Features"], tmp)

        # 1. Built-in preset list & apply (security-audit with blind channel!)
        pl = run(["preset", "list"], tmp).stdout
        assert "security-audit" in pl and "deep-research" in pl
        pa = run(["preset", "apply", "--name", "security-audit", "--goal", "Audit auth"], tmp).stdout
        assert "sec-auth" in pa and "lead-auditor" in pa
        assert load_state(tmp)["channels"]["audit"]["blind"] is True

        # 2. Hard file-ownership (--owns) conflict detection & scope-enforcement gate on land
        run(["add", "--name", "owner-a", "--workspace", "share", "--owns", "src/a.py,docs/", "--brief", "owns a"], tmp)
        # Overlapping prefix MUST fail
        r = run(["add", "--name", "owner-b", "--workspace", "share", "--owns", "docs/guide.md", "--brief", "overlap"], tmp, expect_ok=False)
        assert "File ownership conflict" in r.stderr
        # Out-of-scope edit in owner-a MUST be blocked on land
        oa_wd = Path(load_state(tmp)["roster"]["owner-a"]["working_dir"])
        (oa_wd / "outside.py").write_text("x = 1\n", encoding="utf-8")
        r = run(["land", "--name", "owner-a"], tmp, expect_ok=False)
        assert "Scope-enforcement gate" in r.stderr

        # 3. Executable [done] postconditions (--expect-files + --check-cmd) + auto-error injection + reasoning auto-escalate
        run([
            "add", "--name", "pc-worker", "--reasoning", "medium",
            "--expect-files", "deliverable.txt",
            "--check-cmd", f'"{sys.executable}" -c "import pathlib, sys; sys.exit(0 if pathlib.Path(\'deliverable.txt\').read_text().strip()==\'OK\' else 1)"',
            "--brief", "Create deliverable.txt containing OK",
        ], tmp)
        run(["prompts", "--agents", "pc-worker"], tmp)
        st = load_state(tmp)
        j1 = st["jobs"]["pc-worker:t1_a1"]
        # Worker claims [done] WITHOUT creating deliverable.txt -> postcondition fails & escalates medium -> high!
        Path(j1["post_out"]).write_text(json.dumps({"from": "pc-worker", "lease_id": j1["lease_id"], "text": "@coordinator [done] finished"}), encoding="utf-8")
        rc = run(["collect"], tmp)
        assert "POSTCONDITION FAILED for pc-worker" in rc.stdout
        st = load_state(tmp)
        assert st["roster"]["pc-worker"]["done"] is False
        assert st["roster"]["pc-worker"]["reasoning"] == "high"
        assert "expect_files failed" in st["roster"]["pc-worker"]["last_error_context"]

        # Re-dispatch attempt a2 -> prompt MUST include injected error & escalated HIGH reasoning!
        run(["prompts", "--agents", "pc-worker"], tmp)
        st = load_state(tmp)
        j2 = st["jobs"]["pc-worker:t1_a2"]
        p2_text = Path(j2["prompt_path"]).read_text(encoding="utf-8")
        assert "expect_files failed" in p2_text and "Reasoning Level: high" in p2_text

        # Now create deliverable.txt with OK and complete [done] -> accepted!
        (tmp / "deliverable.txt").write_text("OK\n", encoding="utf-8")
        Path(j2["post_out"]).write_text(json.dumps({"from": "pc-worker", "lease_id": j2["lease_id"], "text": "@coordinator [done] fixed"}), encoding="utf-8")
        run(["collect"], tmp)
        assert load_state(tmp)["roster"]["pc-worker"]["done"] is True

        # 4. Interactive zero-dependency HTML Swarm Pane (dashboard --html -> OVERVIEW.html)
        rd = run(["dashboard", "--html"], tmp)
        assert "OVERVIEW.html" in rd.stdout
        html_out = (run_dir_of(tmp) / "OVERVIEW.html").read_text(encoding="utf-8")
        assert "<svg" in html_out and "SHA-256 VERIFIED" in html_out and "sec-auth" in html_out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Suite 8: v1.1.0 Hybrid --skills, Evidence/Citation Gate, academic-paper Preset, Inspector Drawer ----------------


def test_v110_skills_evidence_and_inspector() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="sig_v110_"))
    try:
        init_git_repo(tmp)
        ext_skills = tmp / "custom_skills" / "ui-ux-promax"
        ext_skills.mkdir(parents=True, exist_ok=True)
        (ext_skills / "SKILL.md").write_text(
            "---\nname: ui-ux-promax\n---\n# Custom ProMax UI Rules\nAlways use crisp design tokens.\n",
            encoding="utf-8",
        )

        run(["init", "--title", "v1.1.0 Skills & Evidence", "--skills-dir", str(tmp / "custom_skills")], tmp)

        # 1. skills list finds built-in + external Claude/Agent SKILL.md
        sl = run(["skills", "list"], tmp).stdout
        assert "ui-ux" in sl and "academic-research" in sl and "ui-ux-promax" in sl

        # 2. Mount both built-in and external skills on a frontend worker + code evidence gate
        run([
            "add", "--name", "frontend-dev", "--skills", "ui-ux,ui-ux-promax",
            "--require-evidence", "code", "--reasoning", "medium",
            "--brief", "Style landing page",
        ], tmp)
        run(["prompts", "--agents", "frontend-dev"], tmp)
        st = load_state(tmp)
        fj1 = st["jobs"]["frontend-dev:t1_a1"]
        f_prompt = Path(fj1["prompt_path"]).read_text(encoding="utf-8")
        assert "Specialist Playbook: UI/UX Engineering" in f_prompt
        assert "Custom ProMax UI Rules" in f_prompt

        # Claiming [done] with NO code evidence MUST be rejected & escalate reasoning medium -> high!
        Path(fj1["post_out"]).write_text(
            json.dumps({
                "from": "frontend-dev",
                "lease_id": fj1["lease_id"],
                "text": "@coordinator [done] Looks great!",
                "steps": ["Looked at page"],
                "evidence": [],
            }),
            encoding="utf-8",
        )
        rc = run(["collect"], tmp)
        assert "EVIDENCE GATE FAILED for frontend-dev" in rc.stdout
        st = load_state(tmp)
        assert st["roster"]["frontend-dev"]["done"] is False
        assert st["roster"]["frontend-dev"]["reasoning"] == "high"

        # Retry attempt a2 with concrete file:line evidence -> accepted + recorded in activity_log!
        run(["prompts", "--agents", "frontend-dev"], tmp)
        fj2 = load_state(tmp)["jobs"]["frontend-dev:t1_a2"]
        Path(fj2["post_out"]).write_text(
            json.dumps({
                "from": "frontend-dev",
                "lease_id": fj2["lease_id"],
                "text": "@coordinator [done] Styled hero section cleanly.",
                "steps": ["Added CSS tokens at styles.css:1-40", "Checked contrast"],
                "evidence": ["styles.css:12"],
            }),
            encoding="utf-8",
        )
        run(["collect"], tmp)
        st = load_state(tmp)
        assert st["roster"]["frontend-dev"]["done"] is True
        assert any("styles.css:12" in a["evidence"] for a in st["roster"]["frontend-dev"]["activity_log"])

        # 3. academic-paper preset + research citation gate rejects placeholder example.com URLs
        ap = run(["preset", "apply", "--name", "academic-paper", "--goal", "Multi-agent verification"], tmp).stdout
        assert "lit-mapper" in ap and "peer-reviewer" in ap
        assert load_state(tmp)["channels"]["lit-review"]["blind"] is True
        run(["prompts", "--agents", "lit-mapper"], tmp)
        lj1 = load_state(tmp)["jobs"]["lit-mapper:t1_a1"]
        Path(lj1["post_out"]).write_text(
            json.dumps({
                "from": "lit-mapper",
                "lease_id": lj1["lease_id"],
                "text": "@paper-drafter [done] Mapped papers.",
                "evidence": ["https://example.com/fake-paper"],
            }),
            encoding="utf-8",
        )
        rc2 = run(["collect"], tmp)
        assert "EVIDENCE GATE FAILED for lit-mapper" in rc2.stdout

        # Real arXiv/DOI citation passes!
        run(["prompts", "--agents", "lit-mapper"], tmp)
        lj2 = load_state(tmp)["jobs"]["lit-mapper:t1_a2"]
        Path(lj2["post_out"]).write_text(
            json.dumps({
                "from": "lit-mapper",
                "lease_id": lj2["lease_id"],
                "text": "@paper-drafter [done] Verified primary literature.",
                "steps": ["Verified arXiv primary paper"],
                "evidence": ["arXiv:2401.00001", "https://github.com/kaguya-iroha168-24/swarm-in-gemini"],
            }),
            encoding="utf-8",
        )
        run(["collect"], tmp)
        assert load_state(tmp)["roster"]["lit-mapper"]["done"] is True

        # 4. Clickable Subagent Inspector Drawer & Auto-Refresh in OVERVIEW.html
        run(["dashboard", "--html"], tmp)
        html_out = (run_dir_of(tmp) / "OVERVIEW.html").read_text(encoding="utf-8")
        assert "openInspector(" in html_out
        assert "inspectorDrawer" in html_out
        assert "Auto-Refresh (5s)" in html_out
        assert "ui-ux-promax" in html_out
        assert "styles.css:12" in html_out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_all() -> None:
    test_core_leases_and_guards()
    test_p0_parallel_state_lock()
    test_p0_preland_gates_and_virtual_merge()
    test_p1_dag_cycles_and_loop_breaker()
    test_p1_land_queue_bisect_and_audit()
    test_p2_blind_channels_and_acl()
    test_gemini_app_power_features()
    test_v110_skills_evidence_and_inspector()
    print("ALL 8 SWARM-IN-GEMINI v1.1.0 END-TO-END TEST SUITES PASSED!")


if __name__ == "__main__":
    test_all()
