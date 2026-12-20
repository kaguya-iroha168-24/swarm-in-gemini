#!/usr/bin/env python3
"""
swarm-in-gemini (swarm.py v1.0.1)
Multi-agent swarm runtime for Gemini Skills and Gemini Tasks.
Author: kaguya-iroha168-24
Repository: https://github.com/kaguya-iroha168-24/swarm-in-gemini
License: MIT

Stdlib-only Python 3.9+ runtime featuring:
- Cross-OS exclusive state_lock() (fcntl / msvcrt / O_EXCL) + atomic replace
- Shared sequential message board (#1, #2, ...) with topic & blind-review channels
- Email-safe addressing (@name, @group, @#channel, @all, @coordinator) + allow_mentions ACL
- Wave-capped priority scheduler with DFS-verified DAG dependencies (--depends-on)
- Loop-breaker (pair ping-pong + 3-identical-failure halt) & run budget circuit breaker
- Fenced lease_id & attempt-versioned worker outputs (inbox/{name}_t{turn}_a{attempt}.json)
- Real git worktree (share) & local clone (branch) workspaces with non-destructive
  git merge-tree --write-tree dry-run, pre-land verification gates (clean-base,
  sensitive-path deny-list, conflict-marker scan, --check-ast, --verify-cmd, empty-diff),
  Bors/Refinery-style bisecting land-queue, stored repo_root, and post-land kill guards
- Append-only SHA-256 hash-chained audit ledger (audit.jsonl + audit --verify)
- Model pinning, live model discovery (models --discover), reasoning effort levels
  (@swarm-in-gemini low|medium|high|xhigh|auto), warm context forking, shared KV & pins,
  live Overview dashboard with screenshot timeline, and escalating stall monitor
"""

from __future__ import annotations

import argparse
import ast
import concurrent.futures
import contextlib
import datetime as dt
import fnmatch
import hashlib
import html as html_lib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

try:
    import fcntl  # type: ignore[import-not-found]
except ImportError:
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt  # type: ignore[import-not-found]
except ImportError:
    msvcrt = None  # type: ignore[assignment]


VERSION = "1.1.0"
__author__ = "kaguya-iroha168-24"
__license__ = "MIT"
__repo__ = "https://github.com/kaguya-iroha168-24/swarm-in-gemini"

SKILL_DIR = Path(__file__).resolve().parent
SKILL_MD = SKILL_DIR / "SKILL.md"
BUILTIN_SKILLS_DIR = SKILL_DIR / "skills"

SWARM_ROOT_NAME = ".swarm"
LATEST_FILE = "LATEST"
LOCK_FILE_NAME = ".swarm.lock"
AUDIT_FILE_NAME = "audit.jsonl"
GENESIS_HASH = "0" * 64

VALID_WORKSPACES = ("inherit", "share", "branch")
VALID_PRIORITIES = ("high", "normal", "low")
VALID_REASONING = ("auto", "low", "medium", "high", "xhigh")
VALID_EVIDENCE_MODES = ("off", "any", "code", "research")
REASONING_LADDER = ("low", "medium", "high", "xhigh")
PRIORITY_RANK = {"high": 0, "normal": 1, "low": 2}
RESERVED_NAMES = {"all", "coordinator"}

CODE_EVIDENCE_RE = re.compile(
    r"(?:[A-Za-z0-9_./-]+\.(?:py|js|ts|tsx|jsx|go|rs|java|c|cpp|h|cs|rb|php|sh|json|ya?ml|toml|md|html|css|sql):\d+|exit\s+0|passed)",
    re.IGNORECASE,
)
RESEARCH_EVIDENCE_RE = re.compile(
    r"(?:https?://[^\s<>\"']+|doi:\s*10\.\d{4,9}/[^\s]+|arXiv:\d{4}\.\d{4,5}(?:v\d+)?|[A-Za-z0-9_./-]+\.(?:md|pdf|json|txt|py|csv):\d+)",
    re.IGNORECASE,
)
FAKE_EVIDENCE_RE = re.compile(
    r"(?:https?://(?:www\.)?example\.(?:com|org|net)\b|doi:\s*10\.xxxx|placeholder|tbd\b|todo_cite)",
    re.IGNORECASE,
)

BUILTIN_PRESETS: dict[str, dict[str, Any]] = {
    "refactor": {
        "description": "Architect -> parallel worktree builders -> independent verifier",
        "channels": [
            {"name": "code", "topic": "implementation and refactoring"},
            {"name": "qa", "topic": "verification and test checks"},
        ],
        "workers": [
            {
                "name": "architect",
                "channels": ["code"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "high",
                "skills": ["backend-api"],
                "require_evidence": "code",
                "brief": "Inspect target files, define shared contract in set_kv (`refactor_plan`), and assign clear boundaries. Post @builders [done] with file:line evidence when ready.",
            },
            {
                "name": "builders",
                "channels": ["code"],
                "workspace": "share",
                "priority": "normal",
                "reasoning": "medium",
                "skills": ["backend-api"],
                "require_evidence": "code",
                "depends_on": ["architect"],
                "tasks": [
                    "Execute Part 1 of refactor_plan in your worktree and run relevant tests.",
                    "Execute Part 2 of refactor_plan in your worktree and run relevant tests.",
                ],
                "brief": "Follow refactor_plan in Shared Blackboard. Post @verifier [done] with diff summary, file:line evidence, and test output when done.",
            },
            {
                "name": "verifier",
                "channels": ["code", "qa"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "high",
                "skills": ["backend-api"],
                "require_evidence": "code",
                "depends_on": ["builders"],
                "brief": "Audit every builder diff, run the full test suite, and check regressions. Post @builders with exact file:line issues or @coordinator [done] when clean.",
            },
        ],
    },
    "security-audit": {
        "description": "3 blind-channel security specialists -> adversarial xhigh lead synthesizer",
        "channels": [
            {"name": "audit", "topic": "blind independent security findings", "blind": True},
            {"name": "synthesis", "topic": "consolidated security report"},
        ],
        "workers": [
            {
                "name": "sec-auth",
                "channels": ["audit"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "high",
                "skills": ["security-audit"],
                "require_evidence": "code",
                "brief": "Audit authentication, authorization, session handling, and ACL boundaries with file:line evidence. Post @lead-auditor [done] when complete.",
            },
            {
                "name": "sec-data",
                "channels": ["audit"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "high",
                "skills": ["security-audit"],
                "require_evidence": "code",
                "brief": "Audit input validation, injection risks, secrets handling, and data flow with file:line evidence. Post @lead-auditor [done] when complete.",
            },
            {
                "name": "sec-deps",
                "channels": ["audit"],
                "workspace": "inherit",
                "priority": "normal",
                "reasoning": "high",
                "skills": ["security-audit"],
                "require_evidence": "code",
                "brief": "Audit dependencies, build/CI scripts, file permissions, and supply-chain risks with file:line evidence. Post @lead-auditor [done] when complete.",
            },
            {
                "name": "lead-auditor",
                "channels": ["audit", "synthesis"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "xhigh",
                "skills": ["security-audit"],
                "require_evidence": "code",
                "depends_on": ["sec-auth", "sec-data", "sec-deps"],
                "brief": "After #audit is revealed, deduplicate and rank all findings by severity with concrete remediation steps. Post @coordinator [done] with the final report.",
            },
        ],
    },
    "fullstack": {
        "description": "API contract -> parallel frontend (ui-ux) & backend (backend-api) worktrees -> QA verifier",
        "channels": [
            {"name": "backend", "topic": "API and backend logic"},
            {"name": "frontend", "topic": "UI components and client integration"},
            {"name": "qa", "topic": "end-to-end verification"},
        ],
        "workers": [
            {
                "name": "api-spec",
                "channels": ["backend", "frontend"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "high",
                "skills": ["backend-api"],
                "require_evidence": "any",
                "brief": "Define the exact API schema and endpoints in set_kv (`api_contract`). Post @backend-dev @frontend-dev [done] when ready.",
            },
            {
                "name": "backend-dev",
                "channels": ["backend"],
                "workspace": "share",
                "priority": "normal",
                "reasoning": "medium",
                "skills": ["backend-api"],
                "require_evidence": "code",
                "depends_on": ["api-spec"],
                "brief": "Implement the backend endpoints per api_contract and verify with tests. Post @qa-verifier [done] when ready.",
            },
            {
                "name": "frontend-dev",
                "channels": ["frontend"],
                "workspace": "share",
                "priority": "normal",
                "reasoning": "medium",
                "skills": ["ui-ux"],
                "require_evidence": "code",
                "depends_on": ["api-spec"],
                "brief": "Implement the frontend views and client calls per api_contract with clean design tokens and responsive states. Post @qa-verifier [done] when ready.",
            },
            {
                "name": "qa-verifier",
                "channels": ["backend", "frontend", "qa"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "high",
                "skills": ["backend-api", "ui-ux"],
                "require_evidence": "code",
                "depends_on": ["backend-dev", "frontend-dev"],
                "brief": "Verify frontend-backend contract compatibility, UI accessibility, and tests. Post @coordinator [done] when clean.",
            },
        ],
    },
    "deep-research": {
        "description": "3 blind parallel researchers (citation-gated) -> xhigh synthesis report",
        "channels": [
            {"name": "findings", "topic": "blind independent research", "blind": True},
        ],
        "workers": [
            {
                "name": "researcher",
                "channels": ["findings"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "high",
                "skills": ["academic-research"],
                "require_evidence": "research",
                "tasks": [
                    "Investigate Angle 1 (architecture & core mechanics) with verified sources.",
                    "Investigate Angle 2 (edge cases, risks & trade-offs) with verified sources.",
                    "Investigate Angle 3 (alternatives, benchmarks & recommendations) with verified sources.",
                ],
                "brief": "Conduct independent research without guessing. Cite verified URLs, DOIs, or local file:line paths in `evidence` and post @synthesizer [done].",
            },
            {
                "name": "synthesizer",
                "channels": ["findings"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "xhigh",
                "skills": ["academic-research"],
                "require_evidence": "research",
                "depends_on": ["researcher"],
                "brief": "After #findings is revealed, reconcile all perspectives, flag conflicts/unverified gaps, and post @coordinator [done] with a crisp final brief.",
            },
        ],
    },
    "academic-paper": {
        "description": "3 blind lit/method/critique scouts -> paper drafter -> adversarial xhigh peer reviewer",
        "channels": [
            {"name": "lit-review", "topic": "blind literature and methodology verification", "blind": True},
            {"name": "manuscript", "topic": "section drafting and peer review"},
        ],
        "workers": [
            {
                "name": "lit-mapper",
                "channels": ["lit-review"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "high",
                "skills": ["academic-research"],
                "require_evidence": "research",
                "brief": "Map primary literature, verified DOIs/arXiv/URLs, and research gaps into set_kv (`lit_map`). Post @paper-drafter [done].",
            },
            {
                "name": "method-analyst",
                "channels": ["lit-review"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "high",
                "skills": ["academic-research"],
                "require_evidence": "research",
                "brief": "Design rigorous methodology, baselines, metrics, and threats to validity into set_kv (`method_spec`). Post @paper-drafter [done].",
            },
            {
                "name": "critique-scout",
                "channels": ["lit-review"],
                "workspace": "inherit",
                "priority": "normal",
                "reasoning": "high",
                "skills": ["academic-research"],
                "require_evidence": "research",
                "brief": "Identify likely reviewer objections, confounders, and citation pitfalls into set_kv (`critique_checklist`). Post @paper-drafter [done].",
            },
            {
                "name": "paper-drafter",
                "channels": ["lit-review", "manuscript"],
                "workspace": "share",
                "priority": "high",
                "reasoning": "high",
                "skills": ["academic-research"],
                "require_evidence": "research",
                "depends_on": ["lit-mapper", "method-analyst", "critique-scout"],
                "brief": "After #lit-review is revealed, draft or polish the manuscript preserving LaTeX/citation integrity. Post @peer-reviewer [done].",
            },
            {
                "name": "peer-reviewer",
                "channels": ["manuscript"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "xhigh",
                "skills": ["academic-research"],
                "require_evidence": "research",
                "depends_on": ["paper-drafter"],
                "brief": "Perform adversarial top-venue peer review verifying every claim and citation. Post @paper-drafter on blockers or @coordinator [done] when ready.",
            },
        ],
    },
    "docs": {
        "description": "Code reader -> worktree docs writer -> link/example verifier",
        "channels": [
            {"name": "docs", "topic": "documentation authoring"},
            {"name": "qa", "topic": "accuracy and link verification"},
        ],
        "workers": [
            {
                "name": "code-reader",
                "channels": ["docs"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "medium",
                "skills": ["backend-api"],
                "require_evidence": "code",
                "brief": "Inventory public APIs, CLI flags, and behavior into set_kv (`api_inventory`). Post @docs-writer [done].",
            },
            {
                "name": "docs-writer",
                "channels": ["docs"],
                "workspace": "share",
                "priority": "normal",
                "reasoning": "medium",
                "require_evidence": "any",
                "depends_on": ["code-reader"],
                "brief": "Write/update documentation and runnable examples from api_inventory. Post @docs-verifier [done].",
            },
            {
                "name": "docs-verifier",
                "channels": ["docs", "qa"],
                "workspace": "inherit",
                "priority": "high",
                "reasoning": "high",
                "require_evidence": "any",
                "depends_on": ["docs-writer"],
                "brief": "Verify every documented command, flag, code example, and link against the real codebase. Post @docs-writer on mismatches or @coordinator [done].",
            },
        ],
    },
}

REASONING_PROTOCOLS = {
    "low": (
        "LOW (Fast & Direct): Act quickly with minimal overhead. Skip lengthy speculation; "
        "read only the exact target files, apply the straightforward change/lookup, and report concisely."
    ),
    "medium": (
        "MEDIUM (Balanced): Briefly plan your approach, inspect relevant context, check key edge cases, "
        "run targeted verification, and report clearly with evidence."
    ),
    "high": (
        "HIGH (Deep Reasoning): Think thoroughly before acting. Decompose the problem, enumerate edge cases "
        "and failure modes, evaluate trade-offs, self-critique your solution against the brief, and verify "
        "with concrete commands/tests before posting `[done]`."
    ),
    "xhigh": (
        "XHIGH (Maximum Rigor / Adversarial): Apply first-principles analysis. Consider at least two competing "
        "approaches, red-team every assumption, check invariants, concurrency/boundary conditions, and backward "
        "compatibility, then prove correctness with thorough verification evidence before posting `[done]`."
    ),
}

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
MENTION_RE = re.compile(r"(?<![a-zA-Z0-9._-])@(#?[a-z0-9][a-z0-9_-]*)")
SCREENSHOT_RE = re.compile(r"^\s*Screenshot:\s*([^|\n]+?)\s*(?:\|\s*(.+?))?\s*$", re.MULTILINE)
CONFLICT_MARKER_RE = re.compile(r"^(<{7}|={7}|>{7})(\s|$)", re.MULTILINE)

SENSITIVE_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "id_rsa",
    "id_rsa*",
    "credentials*",
    "secrets.yml",
    "secrets.yaml",
)

DEFAULT_MODELS = [
    {"id": "default", "label": "Inherit Coordinator Model", "tier": "default", "suggested": True},
    {"id": "pro", "label": "Gemini Pro (deep reasoning / complex coding)", "tier": "pro", "suggested": True},
    {"id": "flash", "label": "Gemini Flash (fast parallel workers / verifiers)", "tier": "flash", "suggested": True},
    {"id": "flash-lite", "label": "Gemini Flash-Lite (high-volume triage / scans)", "tier": "lite", "suggested": False},
]


# ---------------- Utilities & Locking ----------------


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def now_iso() -> str:
    return now_utc().isoformat()


def parse_iso(ts: str) -> dt.datetime | None:
    if not ts:
        return None
    try:
        return dt.datetime.fromisoformat(ts)
    except ValueError:
        return None


def die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def warn(msg: str) -> None:
    print(f"WARNING: {msg}", file=sys.stderr)


def slug_run_id(title: str = "") -> str:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    if title:
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:24]
        if slug:
            return f"{stamp}-{slug}"
    return stamp


def swarm_root() -> Path:
    return Path.cwd() / SWARM_ROOT_NAME


def get_run_dir(run_id: str | None = None) -> Path:
    root = swarm_root()
    if run_id:
        rd = root / run_id
        if not rd.exists():
            die(f"Run directory not found: {rd}")
        return rd
    latest = root / LATEST_FILE
    if not latest.exists():
        die("No active swarm run found (.swarm/LATEST missing). Run `swarm.py init` first.")
    rid = latest.read_text(encoding="utf-8").strip()
    if not rid:
        die(".swarm/LATEST is empty. Run `swarm.py init` first.")
    rd = root / rid
    if not rd.exists():
        die(f"Active run directory missing: {rd}")
    return rd


@contextlib.contextmanager
def state_lock(run_dir: Path, timeout_s: float = 10.0) -> Iterator[None]:
    """Cross-OS exclusive file lock around load_state -> mutate -> save_state."""
    run_dir.mkdir(parents=True, exist_ok=True)
    lock_path = run_dir / LOCK_FILE_NAME
    deadline = time.monotonic() + timeout_s

    if fcntl is not None:
        fh = lock_path.open("a+b")
        try:
            while True:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        die(f"Timed out waiting for state lock: {lock_path}")
                    time.sleep(0.02)
            yield
        finally:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            fh.close()
        return

    if msvcrt is not None:
        fh = lock_path.open("a+b")
        try:
            # Ensure lock file has at least 1 byte for msvcrt.locking
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"0")
                fh.flush()
            while True:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        die(f"Timed out waiting for state lock: {lock_path}")
                    time.sleep(0.02)
            yield
        finally:
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            fh.close()
        return

    # Fallback: atomic exclusive creation (O_CREAT | O_EXCL)
    fd: int | None = None
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            os.close(fd)
            fd = None
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                die(f"Timed out waiting for state lock: {lock_path}")
            time.sleep(0.02)
    try:
        yield
    finally:
        try:
            lock_path.unlink()
        except OSError:
            pass


# ---------------- Audit Ledger (SHA-256 Hash Chain) ----------------


def _compute_audit_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def append_audit(run_dir: Path, event: str, actor: str, detail: dict[str, Any]) -> dict[str, Any]:
    """Append a SHA-256 hash-chained entry to <run_dir>/audit.jsonl."""
    audit_path = run_dir / AUDIT_FILE_NAME
    seq = 1
    prev_hash = GENESIS_HASH
    if audit_path.exists():
        lines = [ln for ln in audit_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if lines:
            try:
                last = json.loads(lines[-1])
                seq = int(last.get("seq", len(lines))) + 1
                prev_hash = str(last.get("hash", GENESIS_HASH))
            except json.JSONDecodeError:
                seq = len(lines) + 1
    core = {
        "seq": seq,
        "ts": now_iso(),
        "event": event,
        "actor": actor,
        "detail": detail,
        "prev_hash": prev_hash,
    }
    entry = {**core, "hash": _compute_audit_hash(core)}
    with audit_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
    return entry


def verify_audit_ledger(run_dir: Path) -> tuple[bool, int, str]:
    """Verify every SHA-256 link from GENESIS_HASH. Returns (ok, count, message)."""
    audit_path = run_dir / AUDIT_FILE_NAME
    if not audit_path.exists():
        return True, 0, "No audit.jsonl entries yet."
    raw_lines = audit_path.read_text(encoding="utf-8").splitlines()
    expected_prev = GENESIS_HASH
    count = 0
    for idx, line in enumerate(raw_lines, 1):
        if not line.strip():
            continue
        count += 1
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            return False, count, f"Corrupt JSON at line {idx}: {exc}"
        if not isinstance(entry, dict):
            return False, count, f"Invalid entry type at line {idx}."
        if int(entry.get("seq", -1)) != count:
            return False, count, f"Sequence mismatch at line {idx}: expected {count}, got {entry.get('seq')}."
        if entry.get("prev_hash") != expected_prev:
            return False, count, f"Broken hash chain (prev_hash mismatch) at line {idx}."
        core = {
            "seq": entry.get("seq"),
            "ts": entry.get("ts"),
            "event": entry.get("event"),
            "actor": entry.get("actor"),
            "detail": entry.get("detail"),
            "prev_hash": entry.get("prev_hash"),
        }
        recomputed = _compute_audit_hash(core)
        if entry.get("hash") != recomputed:
            return False, count, f"Hash tamper detected at line {idx}: expected {recomputed}, got {entry.get('hash')}."
        expected_prev = recomputed
    return True, count, f"Audit ledger verified: {count} entry/entries intact from GENESIS_HASH."


# ---------------- State Schema & Persistence ----------------


def ensure_state_defaults(state: dict[str, Any]) -> dict[str, Any]:
    """Upgrade older state dicts seamlessly to current schema."""
    state.setdefault("version", VERSION)
    state.setdefault("repo_root", "")
    cfg = state.setdefault("config", {})
    cfg.setdefault("wave", 10)
    cfg.setdefault("max_turns_per_worker", 25)
    cfg.setdefault("stale_minutes", 20)
    cfg.setdefault("default_model", "default")
    cfg.setdefault("default_reasoning", "auto")
    cfg.setdefault("default_evidence", "off")
    cfg.setdefault("skills_dir", "")
    cfg.setdefault("max_pair_exchanges", 8)
    cfg.setdefault("max_identical_failures", 3)
    cfg.setdefault("max_total_turns", 100)
    cfg.setdefault("max_waves", 20)

    state.setdefault("models", [dict(m) for m in DEFAULT_MODELS])
    coord = state.setdefault("coordinator", {})
    coord.setdefault("last_read_seq", 0)
    coord.setdefault("model", cfg["default_model"])
    coord.setdefault("reasoning", cfg["default_reasoning"])

    channels = state.setdefault(
        "channels",
        {
            "main": {
                "topic": "cross-area decisions, asks, and final results",
                "creator": "coordinator",
                "archived": False,
                "blind": False,
                "revealed": True,
            }
        },
    )
    for ch in channels.values():
        ch.setdefault("blind", False)
        ch.setdefault("revealed", not bool(ch.get("blind", False)))

    state.setdefault("roster", {})
    state.setdefault("groups", {})
    state.setdefault("board", [])
    state.setdefault("jobs", {})
    state.setdefault("pins", [])
    state.setdefault("kv", {})
    state.setdefault("screenshots", [])
    state.setdefault("monitor_alerts", {})
    state.setdefault("pair_exchanges", {})
    state.setdefault("loop_blocked_pairs", [])
    state.setdefault("failure_counts", {})
    state.setdefault("land_log", [])
    state.setdefault("wave_counter", 0)
    state.setdefault("done_posted", False)
    state.setdefault("done_summary", "")

    for w in state["roster"].values():
        w.setdefault("model", cfg["default_model"])
        w.setdefault("reasoning", cfg["default_reasoning"])
        w.setdefault("priority", "normal")
        w.setdefault("depends_on", [])
        w.setdefault("owns", [])
        w.setdefault("skills", [])
        w.setdefault("require_evidence", cfg.get("default_evidence", "off"))
        w.setdefault("activity_log", [])
        w.setdefault("expect_files", [])
        w.setdefault("check_cmd", "")
        w.setdefault("last_error_context", "")
        w.setdefault("allow_mentions", None)
        w.setdefault("done", False)
        w.setdefault("done_seq", 0)
        w.setdefault("base_commit", "")
        w.setdefault("landed", False)
        w.setdefault("landed_commit", "")
        w.setdefault("model_history", [])
        w.setdefault("pending_retry", None)
        w.setdefault("active_lease_id", "")
        w.setdefault("active_job_id", "")
        w.setdefault("loop_halted", False)
        w.setdefault("loop_halt_reason", "")
    return state


def load_state(run_dir: Path) -> dict[str, Any]:
    path = run_dir / "swarm.json"
    if not path.exists():
        die(f"Corrupt swarm run: missing {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return ensure_state_defaults(data)


def save_state(run_dir: Path, state: dict[str, Any]) -> None:
    state["updated_at"] = now_iso()
    path = run_dir / "swarm.json"
    tmp = run_dir / f"swarm.json.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for attempt in range(5):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.03 * (attempt + 1))


def validate_worker_name(name: str) -> None:
    if not NAME_RE.match(name):
        die(f"Invalid member name '{name}'. Use lowercase [a-z0-9][a-z0-9_-]{{0,23}} (max 24 chars).")
    if name in RESERVED_NAMES or name.startswith("coordinator-"):
        die(f"Reserved member name '{name}'.")


def load_template(name: str) -> str:
    if not SKILL_MD.exists():
        die(f"SKILL.md not found at {SKILL_MD}")
    text = SKILL_MD.read_text(encoding="utf-8")
    pat = re.compile(
        rf"<!--\s*template:{re.escape(name)}\s*-->(.*?)<!--\s*/template:{re.escape(name)}\s*-->",
        re.DOTALL,
    )
    m = pat.search(text)
    if not m:
        die(f"Template '{name}' not found in {SKILL_MD}")
    fence = re.search(r"```[a-zA-Z0-9_-]*\r?\n(.*?)\r?\n```", m.group(1), re.DOTALL)
    if not fence:
        die(f"Template '{name}' has no fenced code block in {SKILL_MD}")
    return fence.group(1)


def render_template(name: str, values: dict[str, Any]) -> str:
    tpl = load_template(name)
    str_vals = {k: str(v) for k, v in values.items()}

    def repl(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in str_vals:
            die(f"Missing placeholder '{{{{{key}}}}}' while rendering template '{name}'")
        return str_vals[key]

    out = re.sub(r"\{\{([a-zA-Z0-9_]+)\}\}", repl, tpl)
    leftover = re.findall(r"\{\{[a-zA-Z0-9_]+\}\}", out)
    if leftover:
        die(f"Unreplaced placeholders in template '{name}': {leftover}")
    return out


def read_json_lenient(path: Path) -> dict[str, Any] | None:
    """Parse JSON even if wrapped in markdown fences or accidental surrounding prose."""
    if not path.exists():
        return None
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    if not raw or raw == "NO OUTPUT":
        return None
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\r?\n?", "", raw)
        raw = re.sub(r"\r?\n?```\s*$", "", raw).strip()
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = raw[start : end + 1]
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            cleaned = re.sub(r",\s*([}\]])", r"\1", candidate)
            try:
                data = json.loads(cleaned)
                if isinstance(data, dict):
                    return data
            except json.JSONDecodeError:
                return None
    return None


# ---------------- Git, Workspaces & Pre-Land Gates ----------------


def run_git(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def detect_git_root() -> Path | None:
    try:
        res = run_git(["rev-parse", "--show-toplevel"])
        if res.returncode != 0 or not res.stdout.strip():
            return None
        head = run_git(["rev-parse", "--verify", "HEAD"])
        if head.returncode != 0:
            return None
        return Path(res.stdout.strip())
    except (FileNotFoundError, OSError):
        return None


def get_repo_root(state: dict[str, Any] | None = None) -> Path | None:
    """Prefer stored repo_root from swarm.json before falling back to detect_git_root()."""
    if state:
        stored = str(state.get("repo_root") or "").strip()
        if stored:
            p = Path(stored)
            if p.exists():
                return p
    return detect_git_root()


def get_git_head(cwd: Path | None = None) -> str:
    try:
        res = run_git(["rev-parse", "HEAD"], cwd=cwd)
        return res.stdout.strip() if res.returncode == 0 else ""
    except (FileNotFoundError, OSError):
        return ""


def ensure_git_identity(target: Path, source: Path | None = None) -> None:
    """Ensure user.name and user.email exist in target repo (important for local clones)."""
    for key, fallback in (("user.name", "swarm-in-gemini"), ("user.email", "swarm-in-gemini@local")):
        cur = run_git(["config", "--get", key], cwd=target)
        if cur.returncode == 0 and cur.stdout.strip():
            continue
        val = ""
        if source:
            src = run_git(["config", "--get", key], cwd=source)
            if src.returncode == 0 and src.stdout.strip():
                val = src.stdout.strip()
        run_git(["config", key, val or fallback], cwd=target)


def force_rmtree(path: Path) -> None:
    if not path.exists():
        return

    def handle_err(func: Any, p: str, _exc: Any) -> None:
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
            func(p)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=handle_err)
    else:
        shutil.rmtree(path, onerror=handle_err)


def setup_workspace(run_dir: Path, state: dict[str, Any], name: str, mode: str) -> dict[str, str]:
    scratch_dir = run_dir / "workspace" / name
    scratch_dir.mkdir(parents=True, exist_ok=True)
    branch_name = f"swarm/{state['run_id']}/{name}"

    if mode == "inherit":
        return {
            "scratch_dir": str(scratch_dir),
            "workspace_mode": "inherit",
            "workspace_type": "inherit",
            "working_dir": str(Path.cwd()),
            "git_branch": "",
            "git_path": "",
            "base_commit": get_git_head(get_repo_root(state)),
        }

    git_root = get_repo_root(state)
    base_commit = get_git_head(git_root) if git_root else ""

    if mode == "share":
        if git_root:
            wt_dir = run_dir / "worktrees" / name
            wt_dir.parent.mkdir(parents=True, exist_ok=True)
            res = run_git(["worktree", "add", "-b", branch_name, str(wt_dir)], cwd=git_root)
            if res.returncode == 0 and wt_dir.exists():
                return {
                    "scratch_dir": str(scratch_dir),
                    "workspace_mode": "share",
                    "workspace_type": "git-worktree",
                    "working_dir": str(wt_dir),
                    "git_branch": branch_name,
                    "git_path": str(wt_dir),
                    "base_commit": base_commit,
                }
            warn(f"git worktree failed for '{name}': {res.stderr.strip() or res.stdout.strip()} — falling back to isolated-dir.")
        else:
            warn(f"No git repo with HEAD detected for '{name}' (share) — using isolated-dir.")
        shared_dir = scratch_dir / "shared"
        shared_dir.mkdir(parents=True, exist_ok=True)
        return {
            "scratch_dir": str(scratch_dir),
            "workspace_mode": "share",
            "workspace_type": "isolated-dir",
            "working_dir": str(shared_dir),
            "git_branch": "",
            "git_path": "",
            "base_commit": "",
        }

    if mode == "branch":
        if git_root:
            clone_dir = run_dir / "clones" / name
            clone_dir.parent.mkdir(parents=True, exist_ok=True)
            res = run_git(["clone", "--local", str(git_root), str(clone_dir)])
            if res.returncode == 0 and clone_dir.exists():
                ensure_git_identity(clone_dir, source=git_root)
                run_git(["checkout", "-b", branch_name], cwd=clone_dir)
                return {
                    "scratch_dir": str(scratch_dir),
                    "workspace_mode": "branch",
                    "workspace_type": "git-clone",
                    "working_dir": str(clone_dir),
                    "git_branch": branch_name,
                    "git_path": str(clone_dir),
                    "base_commit": get_git_head(clone_dir),
                }
            warn(f"git clone failed for '{name}': {res.stderr.strip() or res.stdout.strip()} — falling back to isolated-dir.")
        else:
            warn(f"No git repo with HEAD detected for '{name}' (branch) — using isolated-dir.")
        branch_dir = scratch_dir / "branched"
        branch_dir.mkdir(parents=True, exist_ok=True)
        return {
            "scratch_dir": str(scratch_dir),
            "workspace_mode": "branch",
            "workspace_type": "isolated-dir",
            "working_dir": str(branch_dir),
            "git_branch": "",
            "git_path": "",
            "base_commit": "",
        }

    die(f"Invalid workspace mode '{mode}'. Choose from: {VALID_WORKSPACES}")
    return {}


def inspect_workspace_changes(worker: dict[str, Any]) -> dict[str, Any]:
    wtype = worker.get("workspace_type", "")
    gpath = worker.get("git_path", "")
    base = worker.get("base_commit", "")
    info = {
        "has_git": False,
        "dirty": False,
        "commits_ahead": 0,
        "head": "",
        "status_short": "",
        "log_short": "",
    }
    if wtype not in ("git-worktree", "git-clone") or not gpath:
        return info
    p = Path(gpath)
    if not p.exists():
        return info
    info["has_git"] = True
    info["head"] = get_git_head(p)
    st = run_git(["status", "--short"], cwd=p)
    info["status_short"] = st.stdout.strip()
    info["dirty"] = bool(info["status_short"])
    if base:
        lg = run_git(["log", "--oneline", f"{base}..HEAD"], cwd=p)
        lines = [ln for ln in lg.stdout.splitlines() if ln.strip()]
        info["commits_ahead"] = len(lines)
        info["log_short"] = "\n".join(lines)
    return info


def has_unlanded_changes(worker: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """True if workspace has uncommitted changes OR commits not yet landed (including post-land commits)."""
    ch = inspect_workspace_changes(worker)
    if not ch["has_git"]:
        return False, ch
    if ch["dirty"]:
        return True, ch
    if ch["commits_ahead"] > 0:
        if not worker.get("landed", False):
            return True, ch
        landed_sha = worker.get("landed_commit", "")
        if not landed_sha or (ch["head"] and ch["head"] != landed_sha):
            return True, ch
    return False, ch


def cleanup_workspace(worker: dict[str, Any], state: dict[str, Any] | None = None, keep_branch: bool = False) -> None:
    wtype = worker.get("workspace_type", "")
    gpath = worker.get("git_path", "")
    gbranch = worker.get("git_branch", "")
    if not gpath:
        return
    p = Path(gpath)
    if wtype == "git-worktree":
        git_root = get_repo_root(state)
        if git_root:
            if p.exists():
                run_git(["worktree", "remove", "--force", str(p)], cwd=git_root)
            run_git(["worktree", "prune"], cwd=git_root)
            if gbranch and not keep_branch:
                run_git(["branch", "-D", gbranch], cwd=git_root)
        force_rmtree(p)
    elif wtype == "git-clone":
        force_rmtree(p)


def normalize_rel_path(p: str) -> str:
    s = p.strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.strip("/")


def paths_overlap(a: str, b: str) -> bool:
    na = normalize_rel_path(a)
    nb = normalize_rel_path(b)
    if not na or not nb:
        return False
    return na == nb or nb.startswith(na + "/") or na.startswith(nb + "/")


def path_within_owns(rel_path: str, owns: list[str]) -> bool:
    nr = normalize_rel_path(rel_path)
    for owned in owns:
        no = normalize_rel_path(owned)
        if not no:
            continue
        if nr == no or nr.startswith(no + "/"):
            return True
    return False


def check_ownership_conflicts(state: dict[str, Any], worker_name: str, owns: list[str]) -> list[str]:
    """Return list of conflict descriptions if any other live worker owns an overlapping path."""
    conflicts: list[str] = []
    if not owns:
        return conflicts
    for other_name, ow in state["roster"].items():
        if other_name == worker_name or ow["state"] == "killed":
            continue
        for o_path in ow.get("owns") or []:
            for new_path in owns:
                if paths_overlap(new_path, o_path):
                    conflicts.append(f"'{new_path}' overlaps '{o_path}' owned by '{other_name}'")
    return conflicts


def escalate_reasoning(state: dict[str, Any], w: dict[str, Any]) -> tuple[str, str]:
    """Bump worker reasoning one step up (low -> medium -> high -> xhigh). Returns (old, new)."""
    cur = resolve_reasoning(state, w)
    idx = REASONING_LADDER.index(cur) if cur in REASONING_LADDER else 1
    nxt = REASONING_LADDER[min(len(REASONING_LADDER) - 1, idx + 1)]
    w["reasoning"] = nxt
    return cur, nxt


def _strip_frontmatter(text: str) -> str:
    s = text.lstrip()
    if s.startswith("---"):
        m = re.match(r"^---\r?\n.*?\r?\n---\r?\n?", s, re.DOTALL)
        if m:
            return s[m.end() :].strip()
    return text.strip()


def discover_skills(state: dict[str, Any] | None = None, extra_dir: str = "") -> dict[str, tuple[Path, str]]:
    """Discover built-in + project ./skills + external --skills-dir SKILL.md files (Claude/Agent Skills format)."""
    found: dict[str, tuple[Path, str]] = {}
    roots: list[tuple[Path, str]] = [(BUILTIN_SKILLS_DIR, "built-in"), (Path.cwd() / "skills", "project")]
    cfg_dir = str((state or {}).get("config", {}).get("skills_dir") or "").strip()
    if cfg_dir:
        roots.append((Path(cfg_dir), "skills-dir"))
    if extra_dir:
        roots.append((Path(extra_dir), "skills-dir"))

    for root, origin in roots:
        if not root.exists() or not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            if entry.is_dir():
                sm = entry / "SKILL.md"
                if sm.exists() and sm.is_file():
                    found[entry.name.lower()] = (sm, origin)
            elif entry.is_file() and entry.suffix.lower() == ".md" and entry.name.lower() != "readme.md":
                found[entry.stem.lower()] = (entry, origin)
    return found


def resolve_skill_file(skill_ref: str, state: dict[str, Any], extra_dir: str = "") -> tuple[str, Path]:
    """Resolve a skill name or explicit path to (label, SKILL.md Path)."""
    ref = skill_ref.strip()
    p = Path(ref)
    if p.exists():
        if p.is_dir() and (p / "SKILL.md").exists():
            return p.name, p / "SKILL.md"
        if p.is_file():
            return p.parent.name if p.name.upper() == "SKILL.MD" else p.stem, p
    catalog = discover_skills(state, extra_dir=extra_dir)
    key = ref.lower()
    if key in catalog:
        return key, catalog[key][0]
    avail = ", ".join(sorted(catalog.keys())) or "(none)"
    die(f"Unknown skill '{skill_ref}'. Available skills: {avail}. Pass a path or set --skills-dir.")
    return key, p


def render_worker_skills_block(state: dict[str, Any], w: dict[str, Any], max_chars_each: int = 2400) -> str:
    skills = w.get("skills") or []
    if not skills:
        return "(No specialist skills mounted — follow your brief and standard worker rules.)"
    sections: list[str] = []
    for ref in skills:
        label, path = resolve_skill_file(ref, state)
        body = _strip_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        if len(body) > max_chars_each:
            body = body[:max_chars_each] + "\n...[truncated; read full file at " + str(path) + "]"
        sections.append(f"--- Skill: {label} ({path.name}) ---\n{body}")
    return "\n\n".join(sections)


def validate_evidence_gate(mode: str, text: str, evidence_items: list[str]) -> tuple[bool, list[str], str]:
    """Enforce anti-hallucination evidence/citation gate on [done] posts."""
    clean_items = [str(x).strip() for x in evidence_items if str(x).strip()]
    if mode == "off" or not mode:
        return True, clean_items, "Evidence gate off."

    for item in clean_items:
        if FAKE_EVIDENCE_RE.search(item):
            return False, clean_items, f"Placeholder/fabricated evidence rejected: '{item}'. Provide real verified sources."

    combined = "\n".join(clean_items + [text or ""])
    if mode == "code":
        if CODE_EVIDENCE_RE.search(combined):
            return True, clean_items, "Code evidence verified."
        return False, clean_items, "Evidence gate (code) requires verified `file:line` references or real test output in `evidence` or `text`."

    if mode == "research":
        if FAKE_EVIDENCE_RE.search(combined) and not clean_items:
            return False, clean_items, "Placeholder URL/DOI rejected in research output."
        if RESEARCH_EVIDENCE_RE.search(combined):
            return True, clean_items, "Research citation/evidence verified."
        return False, clean_items, "Evidence gate (research) requires verifiable URLs (`https://...`), DOIs (`doi:10...`), `arXiv:...`, or `file:line` citations."

    if mode == "any":
        if clean_items or CODE_EVIDENCE_RE.search(combined) or RESEARCH_EVIDENCE_RE.search(combined):
            return True, clean_items, "Evidence verified."
        return False, clean_items, "Evidence gate (any) requires non-empty `evidence` array or concrete `file:line` / URL / DOI citations."

    return True, clean_items, "Evidence verified."


def run_done_postconditions(w: dict[str, Any]) -> tuple[bool, str]:
    """Verify --expect-files (exists & non-empty) and --check-cmd (exit 0) before accepting [done]."""
    wd = Path(w.get("working_dir") or Path.cwd())
    expect_files = w.get("expect_files") or []
    missing_or_empty: list[str] = []
    for rel in expect_files:
        fp = Path(rel) if Path(rel).is_absolute() else (wd / rel)
        if not fp.exists() or not fp.is_file() or fp.stat().st_size == 0:
            missing_or_empty.append(rel)
    if missing_or_empty:
        return False, f"expect_files failed (missing or empty): {', '.join(missing_or_empty)}"

    check_cmd = str(w.get("check_cmd") or "").strip()
    if check_cmd:
        try:
            proc = subprocess.run(
                check_cmd,
                shell=True,
                cwd=str(wd),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False, f"check_cmd timed out (120s): {check_cmd}"
        if proc.returncode != 0:
            tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-500:]
            return False, f"check_cmd failed (exit {proc.returncode}): {tail}"
    return True, "Postconditions passed."


def is_sensitive_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    parts = [p.lower() for p in norm.split("/") if p]
    for part in parts:
        for pat in SENSITIVE_PATTERNS:
            if fnmatch.fnmatch(part, pat):
                return True
    return False


def list_changed_files(wp: Path, base: str) -> list[str]:
    """List files changed relative to base commit plus untracked files in wp."""
    files: set[str] = set()
    if base:
        df = run_git(["diff", "--name-only", base], cwd=wp)
        for ln in df.stdout.splitlines():
            if ln.strip():
                files.add(ln.strip())
    else:
        df = run_git(["diff", "--name-only"], cwd=wp)
        for ln in df.stdout.splitlines():
            if ln.strip():
                files.add(ln.strip())
    untracked = run_git(["ls-files", "--others", "--exclude-standard"], cwd=wp)
    for ln in untracked.stdout.splitlines():
        if ln.strip():
            files.add(ln.strip())
    return sorted(files)


def virtual_merge_check(git_root: Path, land_ref: str, base: str = "") -> tuple[bool, str]:
    """Non-destructive virtual merge conflict check using git merge-tree (zero working-tree mutation)."""
    res = run_git(["merge-tree", "--write-tree", "HEAD", land_ref], cwd=git_root)
    if res.returncode == 0:
        return True, f"Clean virtual merge (tree={res.stdout.splitlines()[0].strip() if res.stdout.strip() else 'ok'})."
    combined = (res.stdout + "\n" + res.stderr).strip()
    if "unknown option" in combined.lower() or "usage: git merge-tree" in combined.lower():
        mb = base
        if not mb:
            mb_res = run_git(["merge-base", "HEAD", land_ref], cwd=git_root)
            mb = mb_res.stdout.strip()
        if not mb:
            return False, "Cannot determine merge-base for legacy git merge-tree."
        old_res = run_git(["merge-tree", mb, "HEAD", land_ref], cwd=git_root)
        out = old_res.stdout
        if "changed in both" in out or "<<<<<<<" in out:
            return False, "Conflict detected by legacy git merge-tree."
        return True, "Clean virtual merge (legacy git merge-tree)."
    return False, f"Virtual merge conflict:\n{combined}"


def run_preland_gates(
    wp: Path,
    base: str,
    *,
    check_conflicts: bool = True,
    check_ast: bool = False,
    allow_sensitive: bool = False,
    allow_empty: bool = False,
    owns: list[str] | None = None,
    allow_out_of_scope: bool = False,
    verify_cmd: str = "",
    verify_timeout: int = 300,
    parallel_gates: bool = False,
) -> tuple[bool, list[str], str]:
    """Run all pre-land gates on workspace wp. Returns (ok, changed_files, detail_message)."""
    changed = list_changed_files(wp, base)
    if not changed:
        if not allow_empty:
            return False, changed, "Empty diff (unverified/empty). Pass --allow-empty to land without file changes."
        return True, changed, "Allowed empty diff."

    if owns and not allow_out_of_scope:
        out_of_scope = [f for f in changed if not path_within_owns(f, owns)]
        if out_of_scope:
            return (
                False,
                changed,
                f"Scope-enforcement gate blocked landing: modified file(s) outside --owns ({', '.join(owns)}): {', '.join(out_of_scope)} (pass --allow-out-of-scope to override).",
            )

    if not allow_sensitive:
        bad_sensitive = [f for f in changed if is_sensitive_path(f)]
        if bad_sensitive:
            return False, changed, f"Sensitive-path deny-list blocked landing: {', '.join(bad_sensitive)} (pass --allow-sensitive to override)."

    if check_conflicts:
        conflict_hits: list[str] = []
        for rel in changed:
            fp = wp / rel
            if not fp.exists() or not fp.is_file():
                continue
            try:
                content = fp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if CONFLICT_MARKER_RE.search(content):
                conflict_hits.append(rel)
        if conflict_hits:
            return False, changed, f"Merge conflict markers found in: {', '.join(conflict_hits)}."

    def _run_ast() -> tuple[bool, str]:
        if not check_ast:
            return True, ""
        errors: list[str] = []
        for rel in changed:
            if not rel.endswith(".py"):
                continue
            fp = wp / rel
            if not fp.exists() or not fp.is_file():
                continue
            try:
                ast.parse(fp.read_text(encoding="utf-8"), filename=rel)
            except SyntaxError as exc:
                errors.append(f"{rel}:{exc.lineno}: {exc.msg}")
        if errors:
            return False, "AST syntax check failed:\n  " + "\n  ".join(errors)
        return True, "AST check passed."

    def _run_verify() -> tuple[bool, str]:
        if not verify_cmd:
            return True, ""
        try:
            proc = subprocess.run(
                verify_cmd,
                shell=True,
                cwd=str(wp),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=verify_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False, f"--verify-cmd timed out after {verify_timeout}s: {verify_cmd}"
        tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-600:]
        if proc.returncode != 0:
            return False, f"--verify-cmd failed (exit {proc.returncode}):\n{tail}"
        return True, f"--verify-cmd passed (exit 0). {tail[:180]}".strip()

    if parallel_gates and check_ast and verify_cmd:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f_ast = pool.submit(_run_ast)
            f_ver = pool.submit(_run_verify)
            ast_ok, ast_msg = f_ast.result()
            ver_ok, ver_msg = f_ver.result()
        if not ast_ok:
            return False, changed, ast_msg
        if not ver_ok:
            return False, changed, ver_msg
        return True, changed, f"{ast_msg} {ver_msg}".strip()

    ast_ok, ast_msg = _run_ast()
    if not ast_ok:
        return False, changed, ast_msg
    ver_ok, ver_msg = _run_verify()
    if not ver_ok:
        return False, changed, ver_msg
    return True, changed, " ".join(x for x in (ast_msg, ver_msg) if x) or "Pre-land gates passed."


# ---------------- DAG Cycle Detection & Loop-Breaker ----------------


def detect_dag_cycle(
    roster: dict[str, Any],
    groups: dict[str, list[str]],
    extra_edges: dict[str, list[str]] | None = None,
) -> list[str] | None:
    """3-color DFS cycle detection over worker/group dependency graph. Returns cycle path or None."""
    adj: dict[str, list[str]] = {}
    for wname, w in roster.items():
        adj[wname] = list(w.get("depends_on") or [])
    for gname, members in groups.items():
        adj.setdefault(gname, [])
        for m in members:
            if m not in adj[gname]:
                adj[gname].append(m)
    if extra_edges:
        for node, deps in extra_edges.items():
            adj[node] = list(deps)

    # WHITE=0, GRAY=1, BLACK=2
    color: dict[str, int] = {}
    stack: list[str] = []

    def dfs(u: str) -> list[str] | None:
        color[u] = 1
        stack.append(u)
        for v in adj.get(u, []):
            c = color.get(v, 0)
            if c == 1:
                idx = stack.index(v)
                return stack[idx:] + [v]
            if c == 0 and v in adj:
                cyc = dfs(v)
                if cyc:
                    return cyc
        stack.pop()
        color[u] = 2
        return None

    for node in list(adj.keys()):
        if color.get(node, 0) == 0:
            cyc = dfs(node)
            if cyc:
                return cyc
    return None


def _pair_key(a: str, b: str) -> str:
    return f"{min(a, b)}<->{max(a, b)}"


def record_failure_signature(state: dict[str, Any], agent: str, signature: str) -> tuple[int, bool]:
    """Increment identical failure counter; halt worker if >= max_identical_failures."""
    sig = re.sub(r"\s+", " ", signature.strip())[:120] or "unknown"
    key = f"{agent}:{sig}"
    fc = state.setdefault("failure_counts", {})
    count = int(fc.get(key, 0)) + 1
    fc[key] = count
    limit = int(state["config"].get("max_identical_failures", 3))
    halted = False
    if count >= limit and agent in state["roster"]:
        w = state["roster"][agent]
        w["loop_halted"] = True
        w["loop_halt_reason"] = f"Identical failure repeated {count}x: {sig}"
        halted = True
    return count, halted


# ---------------- Forking, Addressing & Board ----------------


def build_fork_snapshot(run_dir: Path, state: dict[str, Any], target_name: str, source_name: str) -> tuple[str, str]:
    if source_name != "coordinator" and source_name not in state["roster"]:
        die(f"Cannot fork from '{source_name}': not 'coordinator' or an existing roster member.")
    lines = [f"# Forked Context Snapshot (from `{source_name}` at {now_iso()})", ""]

    if state.get("pins"):
        lines.append("## Pinned Swarm Decisions")
        for pin in state["pins"]:
            ref = f" (#{pin['seq']})" if pin.get("seq") else ""
            lines.append(f"- **{pin['title']}**{ref}: {pin['text']}")
        lines.append("")

    if state.get("kv"):
        lines.append("## Shared Blackboard (KV)")
        for k, entry in state["kv"].items():
            lines.append(f"- `{k}` (by `{entry['by']}`): {entry['value']}")
        lines.append("")

    if source_name == "coordinator":
        task_md = run_dir / "task.md"
        if task_md.exists():
            lines.append("## Task Context")
            lines.append(task_md.read_text(encoding="utf-8")[:3000])
            lines.append("")
        plan_path = run_dir / "plan.json"
        if plan_path.exists():
            lines.append("## Swarm Plan")
            lines.append(plan_path.read_text(encoding="utf-8")[:2000])
            lines.append("")
        lines.append("## Current Roster")
        for mname, m in state["roster"].items():
            lines.append(
                f"- `{mname}` state={m['state']} model={m.get('model','default')} "
                f"channels={m['channels']} done={m.get('done', False)} working_dir={m['working_dir']}"
            )
        lines.append("\n## Recent Board History")
        for post in state["board"][-40:]:
            lines.append(f"- #{post['seq']} [#{post['channel']}] `{post['from']}`: {post['text']}")
    else:
        src = state["roster"][source_name]
        lines.append(
            f"## Source Member: `{source_name}` (state={src['state']}, "
            f"model={src.get('model','default')}, parent={src.get('parent') or 'coordinator'})"
        )
        lines.append(f"- Channels: {', '.join('#' + c for c in src.get('channels', ['main']))}")
        lines.append(f"- Working directory: {src.get('working_dir')}")
        lines.append(f"- Scratch directory: {src.get('scratch_dir')}")
        lines.append(f"\n## Original Brief\n{src.get('brief', '')}\n")

        ws_changes = inspect_workspace_changes(src)
        if ws_changes["has_git"] and (ws_changes["dirty"] or ws_changes["commits_ahead"]):
            lines.append("## Source Workspace Changes")
            if ws_changes["log_short"]:
                lines.append("Commits:\n" + ws_changes["log_short"])
            if ws_changes["status_short"]:
                lines.append("Uncommitted files:\n" + ws_changes["status_short"])
            lines.append("")

        src_scratch = Path(src.get("scratch_dir", ""))
        if src_scratch.exists():
            sfiles = [f.name for f in sorted(src_scratch.iterdir()) if f.is_file() and f.name != "fork_context.md"]
            if sfiles:
                lines.append(f"## Source Scratch Artifacts\n- Directory: {src_scratch}\n- Files: {', '.join(sfiles)}\n")

        lines.append("## Visible Channel & Direct Board History for Source")
        vis = visible_posts_for_member(state, source_name, since=0)[-40:]
        for post in vis:
            lines.append(f"- #{post['seq']} [#{post['channel']}] `{post['from']}`: {post['text']}")

    snap = run_dir / "workspace" / target_name / "fork_context.md"
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_text("\n".join(lines) + "\n", encoding="utf-8")
    summary = f"Forked from `{source_name}`. Read inherited warm context snapshot at: {snap}"
    return str(snap), summary


def extract_tokens(text: str) -> list[str]:
    seen: list[str] = []
    for m in MENTION_RE.finditer(text or ""):
        tok = m.group(1)
        if tok not in seen:
            seen.append(tok)
    return seen


def extract_screenshots(text: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for m in SCREENSHOT_RE.finditer(text or ""):
        found.append({"path": m.group(1).strip(), "caption": (m.group(2) or "").strip()})
    return found


def is_done_message(text: str) -> bool:
    s = (text or "").strip()
    if s.startswith("[done]"):
        return True
    remainder = re.sub(r"^(?:@#?[a-z0-9][a-z0-9_-]*\s+)+", "", s)
    return remainder.startswith("[done]")


def resolve_recipients(
    state: dict[str, Any],
    channel: str,
    text: str,
    sender: str = "coordinator",
) -> tuple[list[str], bool, bool, list[str]]:
    """
    Returns (explicit_worker_targets, mentions_coordinator, broadcast_all, denied_mentions).
    Enforces optional per-worker `allow_mentions` ACL when set.
    """
    tokens = extract_tokens(text)
    targets: set[str] = set()
    mentions_coordinator = False
    broadcast = False
    denied: list[str] = []

    live = {name: w for name, w in state["roster"].items() if w["state"] != "killed"}

    acl_raw = state["roster"][sender].get("allow_mentions") if sender in state["roster"] else None
    allowed_set: set[str] | None = None
    if acl_raw is not None:
        allowed_set = set()
        for item in acl_raw:
            tok = str(item).strip().lstrip("@")
            if not tok:
                continue
            allowed_set.add(tok)
            if tok in state["groups"]:
                allowed_set.update(state["groups"][tok])

    for tok in tokens:
        if tok == "all":
            if allowed_set is not None and "all" not in allowed_set:
                denied.append("@all")
                continue
            broadcast = True
            targets.update(live.keys())
        elif tok == "coordinator":
            if allowed_set is not None and "coordinator" not in allowed_set:
                denied.append("@coordinator")
                continue
            mentions_coordinator = True
        elif tok.startswith("#"):
            ch_name = tok[1:]
            ch = state["channels"].get(ch_name)
            if ch and not ch.get("archived", False):
                for name, w in live.items():
                    if ch_name in w.get("channels", ["main"]):
                        if allowed_set is not None and name not in allowed_set and tok not in allowed_set:
                            denied.append(f"@{name}")
                        else:
                            targets.add(name)
        else:
            if tok in live:
                if allowed_set is not None and tok not in allowed_set:
                    denied.append(f"@{tok}")
                else:
                    targets.add(tok)
            if tok in state["groups"]:
                for member in state["groups"][tok]:
                    if member in live:
                        if allowed_set is not None and member not in allowed_set and tok not in allowed_set:
                            denied.append(f"@{member}")
                        else:
                            targets.add(member)
    return sorted(targets), mentions_coordinator, broadcast, sorted(set(denied))


def post_to_board(
    run_dir: Path,
    state: dict[str, Any],
    sender: str,
    text: str,
    channel: str = "main",
    _internal_alert: bool = False,
) -> dict[str, Any]:
    ch = state["channels"].get(channel)
    if not ch:
        die(f"Unknown channel '{channel}'. Create it first with `channel create`.")
    if ch.get("archived", False):
        die(f"Channel '#{channel}' is archived; cannot post to an archived channel.")
    if re.search(r"(?<![a-zA-Z0-9._-])@#main\b", text):
        die("@#main is refused; use @all to address everyone.")

    seq = len(state["board"]) + 1
    direct_targets, mentions_coordinator, broadcast, denied_mentions = resolve_recipients(state, channel, text, sender=sender)
    tokens = extract_tokens(text)
    done_flag = is_done_message(text)
    shots = extract_screenshots(text)

    entry = {
        "seq": seq,
        "ts": now_iso(),
        "from": sender,
        "channel": channel,
        "text": text.strip(),
        "tokens": tokens,
        "direct_mentions": direct_targets,
        "denied_mentions": denied_mentions,
        "mentions_coordinator": mentions_coordinator,
        "broadcast_all": broadcast,
        "is_done": done_flag,
        "screenshots": shots,
    }
    state["board"].append(entry)

    if shots:
        for s in shots:
            state["screenshots"].append({
                "seq": seq,
                "agent": sender,
                "path": s["path"],
                "caption": s["caption"],
                "ts": entry["ts"],
            })

    if sender in state["roster"]:
        w = state["roster"][sender]
        w["last_post_seq"] = seq
        w["last_post_time"] = entry["ts"]
        if done_flag:
            w["done"] = True
            w["done_seq"] = seq
            # Reset pair exchange counters involving sender
            pe = state.setdefault("pair_exchanges", {})
            for pk in list(pe.keys()):
                if sender in pk.split("<->"):
                    pe[pk] = 0
            lbp = state.setdefault("loop_blocked_pairs", [])
            state["loop_blocked_pairs"] = [pk for pk in lbp if sender not in pk.split("<->")]

    if sender == "coordinator":
        stripped = text.strip()
        if stripped.startswith("[done]") and not direct_targets and not broadcast and not mentions_coordinator:
            state["done_posted"] = True
            state["done_summary"] = stripped
        # Coordinator intervention resets loop-guard on mentioned workers
        if direct_targets and not _internal_alert:
            pe = state.setdefault("pair_exchanges", {})
            lbp = state.setdefault("loop_blocked_pairs", [])
            for t in direct_targets:
                if t in state["roster"]:
                    state["roster"][t]["loop_halted"] = False
                    state["roster"][t]["loop_halt_reason"] = ""
                for pk in list(pe.keys()):
                    if t in pk.split("<->"):
                        pe[pk] = 0
                lbp[:] = [pk for pk in lbp if t not in pk.split("<->")]

    board_md = run_dir / "board.md"
    with board_md.open("a", encoding="utf-8") as f:
        f.write(f"\n### #{seq} | {entry['ts']} | `#{channel}` | `{sender}`\n\n{entry['text']}\n")

    if denied_mentions:
        append_audit(run_dir, "acl_denied", sender, {"seq": seq, "denied": denied_mentions})

    # P1.2 Pair ping-pong loop breaker (non-[done] worker -> worker mentions)
    if not _internal_alert and sender in state["roster"] and not done_flag:
        max_ex = int(state["config"].get("max_pair_exchanges", 8))
        if max_ex > 0:
            pe = state.setdefault("pair_exchanges", {})
            lbp = state.setdefault("loop_blocked_pairs", [])
            for tgt in direct_targets:
                if tgt == sender or tgt not in state["roster"]:
                    continue
                pk = _pair_key(sender, tgt)
                pe[pk] = int(pe.get(pk, 0)) + 1
                if pe[pk] >= max_ex and pk not in lbp:
                    lbp.append(pk)
                    append_audit(run_dir, "loop_guard", sender, {"pair": pk, "count": pe[pk], "seq": seq})
                    post_to_board(
                        run_dir,
                        state,
                        "coordinator",
                        f"@coordinator [loop-guard] Pair `{pk}` reached {pe[pk]} consecutive non-[done] exchanges (at #{seq}); auto-wake paused.",
                        channel="main",
                        _internal_alert=True,
                    )
    return entry


def visible_posts_for_member(state: dict[str, Any], member_name: str, since: int = 0) -> list[dict[str, Any]]:
    if member_name == "coordinator":
        return [p for p in state["board"] if p["seq"] > since]
    w = state["roster"].get(member_name)
    if not w:
        return []
    subs = set(w.get("channels", ["main"]))
    out = []
    for p in state["board"]:
        if p["seq"] <= since:
            continue
        ch_meta = state["channels"].get(p["channel"], {})
        # P2.1 Blind review channel isolation: hide sibling posts until channel reveal
        if ch_meta.get("blind", False) and not ch_meta.get("revealed", False):
            if p["from"] not in (member_name, "coordinator"):
                continue
        if (
            p["channel"] in subs
            or member_name in p.get("direct_mentions", [])
            or p.get("broadcast_all", False)
        ):
            out.append(p)
    return out


def unsatisfied_dependencies(state: dict[str, Any], w: dict[str, Any]) -> list[str]:
    deps = w.get("depends_on") or []
    unmet: list[str] = []
    for dep in deps:
        if dep in state["roster"]:
            dw = state["roster"][dep]
            if dw["state"] != "killed" and not dw.get("done", False):
                unmet.append(dep)
        elif dep in state["groups"]:
            members = state["groups"][dep]
            still_running = [
                m
                for m in members
                if m in state["roster"]
                and state["roster"][m]["state"] != "killed"
                and not state["roster"][m].get("done", False)
            ]
            if still_running:
                unmet.append(f"{dep}({len(still_running)} left)")
        else:
            unmet.append(f"{dep}(missing)")
    return unmet


def unread_wake_posts(state: dict[str, Any], w: dict[str, Any]) -> list[dict[str, Any]]:
    name = w["name"]
    last_read = int(w.get("last_read_seq", 0))
    subs = set(w.get("channels", ["main"]))
    mentions_only = bool(w.get("mentions_only", True))
    blocked_pairs = set(state.get("loop_blocked_pairs", []))
    waking: list[dict[str, Any]] = []
    for p in state["board"]:
        if p["seq"] <= last_read:
            continue
        if p["from"] == name:
            continue
        # Respect blind channel isolation
        ch_meta = state["channels"].get(p["channel"], {})
        if ch_meta.get("blind", False) and not ch_meta.get("revealed", False):
            if p["from"] != "coordinator":
                continue
        # Respect loop-guard blocked pairs
        if p["from"] in state["roster"] and _pair_key(p["from"], name) in blocked_pairs:
            continue
        is_named = (name in p.get("direct_mentions", [])) or p.get("broadcast_all", False)
        in_own_channel = p["channel"] in subs
        if is_named or (not mentions_only and in_own_channel):
            waking.append(p)
    return waking


def get_pending_wakeups(state: dict[str, Any]) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    max_turns = int(state["config"].get("max_turns_per_worker", 25))
    pending: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for w in state["roster"].values():
        if w["state"] not in ("waiting", "stopped"):
            continue
        if w.get("loop_halted", False):
            continue
        if int(w.get("turns_run", 0)) >= max_turns and not w.get("pending_retry"):
            continue
        if unsatisfied_dependencies(state, w):
            continue
        posts = unread_wake_posts(state, w)
        if posts:
            pending.append((w, posts))
    pending.sort(key=lambda item: (PRIORITY_RANK.get(item[0].get("priority", "normal"), 1), item[1][0]["seq"]))
    return pending


def resolve_reasoning(state: dict[str, Any], w: dict[str, Any]) -> str:
    lvl = (w.get("reasoning") or state["config"].get("default_reasoning", "auto")).strip().lower()
    if lvl in ("low", "medium", "high", "xhigh"):
        return lvl
    coord_lvl = state["coordinator"].get("reasoning", "auto")
    if coord_lvl in ("low", "medium", "high", "xhigh"):
        return coord_lvl
    prio = w.get("priority", "normal")
    if prio == "high":
        return "high"
    if prio == "low":
        return "low"
    return "medium"


def add_single_worker(
    run_dir: Path,
    state: dict[str, Any],
    name: str,
    brief: str,
    channels: list[str],
    workspace: str,
    fork_from: str,
    parent: str,
    mentions_only: bool,
    model: str = "",
    reasoning: str = "",
    priority: str = "normal",
    depends_on: list[str] | None = None,
    owns: list[str] | None = None,
    skills: list[str] | None = None,
    require_evidence: str = "",
    expect_files: list[str] | None = None,
    check_cmd: str = "",
    allow_mentions: list[str] | None = None,
) -> dict[str, Any]:
    validate_worker_name(name)
    if name in state["roster"]:
        prev = state["roster"][name]["state"]
        if prev == "killed":
            die(f"Cannot reuse killed member name '{name}'. Pick a new name (e.g. '{name}-2').")
        die(f"Member '{name}' already exists in the swarm.")
    if name in state["groups"]:
        die(f"Name '{name}' is already used by a worker group.")
    if priority not in VALID_PRIORITIES:
        die(f"Invalid priority '{priority}'. Choose from: {VALID_PRIORITIES}")
    chosen_reasoning = (reasoning or "").strip().lower() or state["config"].get("default_reasoning", "auto")
    if chosen_reasoning not in VALID_REASONING:
        die(f"Invalid reasoning level '{chosen_reasoning}'. Choose from: {VALID_REASONING}")
    chosen_evidence = (require_evidence or "").strip().lower() or state["config"].get("default_evidence", "off")
    if chosen_evidence not in VALID_EVIDENCE_MODES:
        die(f"Invalid --require-evidence mode '{chosen_evidence}'. Choose from: {VALID_EVIDENCE_MODES}")

    norm_skills = [s.strip() for s in (skills or []) if s.strip()]
    for sref in norm_skills:
        resolve_skill_file(sref, state)

    norm_owns = [normalize_rel_path(p) for p in (owns or []) if normalize_rel_path(p)]
    own_conflicts = check_ownership_conflicts(state, name, norm_owns)
    if own_conflicts:
        die("File ownership conflict (--owns): " + "; ".join(own_conflicts))
    norm_expect = [p.strip() for p in (expect_files or []) if p.strip()]

    deps = [d.strip() for d in (depends_on or []) if d.strip()]
    if name in deps:
        die(f"Cycle detected in --depends-on: {name} -> {name}")
    cyc = detect_dag_cycle(state["roster"], state["groups"], extra_edges={name: deps})
    if cyc:
        die(f"Cycle detected in --depends-on: {' -> '.join(cyc)}")

    norm_channels = ["main"]
    for ch in channels:
        ch_clean = ch.strip().lstrip("#")
        if not ch_clean:
            continue
        if ch_clean not in state["channels"]:
            die(f"Unknown channel '{ch_clean}'. Create it first with `channel create`.")
        if state["channels"][ch_clean].get("archived"):
            die(f"Channel '#{ch_clean}' is archived.")
        if ch_clean not in norm_channels:
            norm_channels.append(ch_clean)

    default_channel = next((c for c in norm_channels if c != "main"), "main")
    ws_info = setup_workspace(run_dir, state, name, workspace)
    fork_file = ""
    fork_summary = ""
    if fork_from:
        fork_file, fork_summary = build_fork_snapshot(run_dir, state, name, fork_from)

    chosen_model = (model or "").strip() or state["config"].get("default_model", "default")
    acl_norm: list[str] | None = None
    if allow_mentions is not None:
        acl_norm = [a.strip().lstrip("@") for a in allow_mentions if a.strip()]

    pre_seq = len(state["board"])
    worker = {
        "name": name,
        "brief": brief.strip(),
        "state": "waiting",
        "parent": parent,
        "channels": norm_channels,
        "default_channel": default_channel,
        "mentions_only": mentions_only,
        "model": chosen_model,
        "reasoning": chosen_reasoning,
        "model_history": [],
        "priority": priority,
        "depends_on": deps,
        "owns": norm_owns,
        "skills": norm_skills,
        "require_evidence": chosen_evidence,
        "activity_log": [],
        "expect_files": norm_expect,
        "check_cmd": (check_cmd or "").strip(),
        "last_error_context": "",
        "allow_mentions": acl_norm,
        "done": False,
        "done_seq": 0,
        "landed": False,
        "landed_commit": "",
        "last_read_seq": pre_seq,
        "last_post_seq": 0,
        "last_post_time": "",
        "turns_run": 0,
        "pending_retry": None,
        "active_lease_id": "",
        "active_job_id": "",
        "loop_halted": False,
        "loop_halt_reason": "",
        "forked_from": fork_from,
        "fork_context_file": fork_file,
        "fork_summary": fork_summary,
        "created_at": now_iso(),
        "killed_reason": "",
        **ws_info,
    }
    state["roster"][name] = worker
    dep_note = f" [depends_on: {', '.join(deps)}]" if deps else ""
    post_to_board(run_dir, state, parent, f"@{name} {brief.strip()}{dep_note}", channel=default_channel)
    return worker


# ---------------- Monitor Diagnostics ----------------


def get_stale_jobs(state: dict[str, Any], stale_minutes: int | None = None) -> list[dict[str, Any]]:
    limit_min = stale_minutes if stale_minutes is not None else int(state["config"].get("stale_minutes", 20))
    if limit_min <= 0:
        return []
    now = now_utc()
    stale: list[dict[str, Any]] = []
    for j in state["jobs"].values():
        if j["status"] != "dispatched":
            continue
        if Path(j["post_out"]).exists():
            continue
        ts = parse_iso(j.get("dispatched_at", ""))
        if ts and (now - ts).total_seconds() >= limit_min * 60:
            stale.append(j)
    return stale


def run_monitor_diagnosis(
    state: dict[str, Any],
    stale_minutes: int | None = None,
    record_alert: bool = False,
) -> tuple[str, str]:
    if state.get("done_posted"):
        return "DORMANT", "Coordinator posted [done]; swarm is finished."

    live = [w for w in state["roster"].values() if w["state"] != "killed"]
    if not live:
        return "DORMANT", "No live workers remain in the roster."

    halted = [w for w in live if w.get("loop_halted")]
    if halted:
        desc = "; ".join(f"{w['name']} ({w.get('loop_halt_reason', 'halted')})" for w in halted[:3])
        return "STALL", f"@coordinator [stall] loop-breaker halted worker(s): {desc}."

    stale = get_stale_jobs(state, stale_minutes=stale_minutes)
    if stale:
        ids = ", ".join(f"{j['id']} ({j['agent']})" for j in stale[:5])
        return "STALL", f"@coordinator [stall] working job(s) timed out with no output: {ids}. Run `recover --stale`."

    working = [w["name"] for w in live if w["state"] == "working"]
    if working:
        return "OK", f"{len(working)} worker(s) currently working: {', '.join(working)}."

    pending = get_pending_wakeups(state)
    if pending:
        names = ", ".join(w["name"] for w, _ in pending[:6])
        return "OK", f"{len(pending)} worker(s) have pending wakeups ({names}); run `prompts`."

    if state.get("loop_blocked_pairs"):
        return "STALL", f"@coordinator [stall] loop-guard paused pair(s): {', '.join(state['loop_blocked_pairs'])}."

    coord_read = int(state["coordinator"].get("last_read_seq", 0))
    posts = state["board"]

    unaddressed = [
        p
        for p in posts
        if p["seq"] > coord_read
        and p["from"] != "coordinator"
        and not p.get("direct_mentions")
        and not p.get("mentions_coordinator")
        and not p.get("broadcast_all")
    ]
    if unaddressed:
        cites = ", ".join(f"#{p['seq']} ({p['from']})" for p in unaddressed[:5])
        return "STALL", f"@coordinator [stall] {cites} addressed to nobody; everyone is waiting."

    coord_unread = [p for p in posts if p["seq"] > coord_read and p["from"] != "coordinator"]
    if coord_unread:
        cites = ", ".join(f"#{p['seq']}" for p in coord_unread[:6])
        return "STALL", f"@coordinator [stall] unread post(s) {cites} since your last read."

    alerts = state.setdefault("monitor_alerts", {})
    for w in live:
        if unsatisfied_dependencies(state, w):
            continue
        wname = w["name"]
        last_post = int(w.get("last_post_seq", 0))
        named_posts = [
            p
            for p in posts
            if p["seq"] > last_post
            and p["from"] != wname
            and (wname in p.get("direct_mentions", []) or p.get("broadcast_all", False))
        ]
        if named_posts:
            latest = named_posts[-1]
            key = f"unanswered:{wname}:{latest['seq']}"
            prev = alerts.get(key, {"count": 0})
            count = int(prev.get("count", 0))
            if record_alert:
                alerts[key] = {"count": count + 1, "last_seq": latest["seq"], "last_ts": now_iso()}
            if count >= 1:
                return "STALL", f"@coordinator [stall] @{wname} has not answered #{latest['seq']} (escalated after {count + 1} checks)."
            return "STALL", f"@{wname} [stall] #{latest['seq']} is for you (unanswered)."

    blocked = [(w["name"], unsatisfied_dependencies(state, w)) for w in live if unsatisfied_dependencies(state, w)]
    if blocked:
        desc = "; ".join(f"{n} blocked by {', '.join(u)}" for n, u in blocked[:5])
        return "STALL", f"@coordinator [stall] dependency deadlock/wait: {desc}."

    for ch_name, ch in state["channels"].items():
        if ch_name == "main" or ch.get("archived"):
            continue
        ch_posts = [p for p in posts if p["channel"] == ch_name]
        if ch_posts:
            undone_subs = [
                w["name"]
                for w in live
                if ch_name in w.get("channels", []) and not w.get("done", False)
            ]
            if undone_subs:
                return "STALL", f"@coordinator [stall] channel #{ch_name} ({', '.join(undone_subs)}) waiting since #{ch_posts[-1]['seq']}."

    if all(w.get("done", False) for w in live):
        last_seq = posts[-1]["seq"] if posts else 0
        return "STALL", f"@coordinator [stall] all {len(live)} live worker(s) posted [done]; ready for coordinator `[done]` or follow-up (last post #{last_seq})."

    last_seq = posts[-1]["seq"] if posts else 0
    return "STALL", f"@coordinator [stall] all workers waiting with no active work; last post #{last_seq}."


# ---------------- CLI Subcommands ----------------


def cmd_init(args: argparse.Namespace) -> None:
    if args.wave < 1:
        die("--wave must be >= 1.")
    title = args.title or "Swarm"
    run_id = args.run_id or slug_run_id(title)
    root = swarm_root()
    run_dir = root / run_id
    if run_dir.exists():
        die(f"Run directory already exists: {run_dir}")

    for sub in ("prompts", "inbox", "workspace"):
        (run_dir / sub).mkdir(parents=True, exist_ok=True)

    with state_lock(run_dir):
        if args.task_file:
            tf = Path(args.task_file)
            if not tf.exists():
                die(f"Task file not found: {tf}")
            (run_dir / "task.md").write_text(tf.read_text(encoding="utf-8"), encoding="utf-8")

        (run_dir / "board.md").write_text(
            f"# Swarm Message Board — {title} ({run_id})\n\nCreated: {now_iso()}\n",
            encoding="utf-8",
        )

        git_root = detect_git_root()
        state: dict[str, Any] = ensure_state_defaults({
            "version": VERSION,
            "run_id": run_id,
            "title": title,
            "repo_root": str(git_root) if git_root else "",
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "config": {
                "wave": args.wave,
                "max_turns_per_worker": args.max_turns,
                "stale_minutes": args.stale_minutes,
                "default_model": args.default_model,
                "default_reasoning": args.default_reasoning,
                "default_evidence": args.default_evidence,
                "skills_dir": args.skills_dir,
                "max_pair_exchanges": args.max_pair_exchanges,
                "max_identical_failures": args.max_identical_failures,
                "max_total_turns": args.max_total_turns,
                "max_waves": args.max_waves,
            },
            "coordinator": {
                "last_read_seq": 0,
                "model": args.default_model,
                "reasoning": args.default_reasoning,
            },
            "channels": {
                "main": {
                    "topic": "cross-area decisions, asks, and final results",
                    "creator": "coordinator",
                    "archived": False,
                    "blind": False,
                    "revealed": True,
                    "created_at": now_iso(),
                }
            },
        })
        save_state(run_dir, state)
        append_audit(run_dir, "init", "coordinator", {"run_id": run_id, "title": title, "repo_root": state["repo_root"]})
        (root / LATEST_FILE).write_text(run_id + "\n", encoding="utf-8")
    print(f"Initialized swarm '{title}' ({run_id}) at {run_dir} [wave={args.wave}, model={args.default_model}, reasoning={args.default_reasoning}]")


def cmd_title(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        state["title"] = args.title.strip()
        save_state(run_dir, state)
    print(f"Swarm title set to: {state['title']}")


def _probe_live_models() -> tuple[str, list[dict[str, Any]]]:
    """P2.3 optional live model discovery (agy models / gemini) with 5s timeout."""
    for cli_name, cmd in (("agy", ["agy", "models"]), ("gemini", ["gemini", "models"])):
        exe = shutil.which(cli_name)
        if not exe:
            continue
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                check=False,
            )
            if proc.returncode != 0:
                continue
            found: list[dict[str, Any]] = []
            seen: set[str] = set()
            for ln in proc.stdout.splitlines():
                m = re.match(r"^\s*[-*]?\s*([a-zA-Z0-9][a-zA-Z0-9._:/-]{1,63})\b", ln)
                if not m:
                    continue
                mid = m.group(1).strip()
                if mid.lower() in ("model", "models", "available", "name", "id", "default"):
                    continue
                if mid not in seen:
                    seen.add(mid)
                    found.append({"id": mid, "label": f"Discovered via {cli_name}", "tier": "discovered", "suggested": True})
            if found:
                return cli_name, found
        except (OSError, subprocess.TimeoutExpired):
            continue
    return "", []


def cmd_models(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    if args.discover:
        cli_name, discovered = _probe_live_models()
        if not discovered:
            print("No live model CLI (`agy` or `gemini`) responded; keeping configured models.")
        else:
            with state_lock(run_dir):
                state = load_state(run_dir)
                existing = {m["id"] for m in state["models"]}
                added = 0
                for item in discovered:
                    if item["id"] not in existing:
                        state["models"].append(item)
                        existing.add(item["id"])
                        added += 1
                save_state(run_dir, state)
                append_audit(run_dir, "models_discover", "coordinator", {"cli": cli_name, "discovered": len(discovered), "added": added})
            print(f"Discovered {len(discovered)} model(s) via `{cli_name}` ({added} newly registered).")
        return

    if args.add:
        with state_lock(run_dir):
            state = load_state(run_dir)
            mid = args.add.strip()
            if not any(m["id"] == mid for m in state["models"]):
                state["models"].append({"id": mid, "label": args.label or mid, "tier": "custom", "suggested": True})
                save_state(run_dir, state)
                print(f"Registered model '{mid}'.")
            else:
                print(f"Model '{mid}' already registered.")
        return

    state = load_state(run_dir)
    print(f"Coordinator model: {state['coordinator'].get('model', 'default')} | reasoning: {state['coordinator'].get('reasoning', 'auto')}")
    print("Available models:")
    for m in state["models"]:
        if not args.all and not m.get("suggested", True):
            continue
        print(f"  - {m['id']:<18} | {m.get('label', m['id'])}")
    if not args.all:
        print("  (pass --all to see every model, or --discover to probe installed CLI)")
    if state["roster"]:
        counts: dict[str, int] = {}
        for w in state["roster"].values():
            if w["state"] != "killed":
                mod = w.get("model", "default")
                counts[mod] = counts.get(mod, 0) + 1
        if counts:
            dist = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
            print(f"Live worker distribution: {dist}")


def cmd_model(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        new_model = args.model.strip()
        if not new_model:
            die("--model is required.")
        reason = args.reason.strip() or "Model switch requested"
        target = (args.name or "coordinator").strip()

        if target == "coordinator":
            old = state["coordinator"].get("model", "default")
            state["coordinator"]["model"] = new_model
            state["config"]["default_model"] = new_model
            if args.reasoning:
                state["coordinator"]["reasoning"] = args.reasoning
                state["config"]["default_reasoning"] = args.reasoning
            save_state(run_dir, state)
            append_audit(run_dir, "model", "coordinator", {"target": "coordinator", "from": old, "to": new_model, "reason": reason})
            r_note = f", reasoning={args.reasoning}" if args.reasoning else ""
            print(f"Switched coordinator model: {old} -> {new_model}{r_note} ({reason})")
            return

        targets: list[str] = []
        if target == "all":
            targets = [n for n, w in state["roster"].items() if w["state"] in ("waiting", "stopped")]
        elif target in state["roster"]:
            w = state["roster"][target]
            if w["state"] not in ("waiting", "stopped"):
                die(f"Cannot switch model for '{target}' while state={w['state']} (must be waiting or stopped).")
            targets = [target]
        elif target in state["groups"]:
            for m in state["groups"][target]:
                w = state["roster"].get(m)
                if w and w["state"] in ("waiting", "stopped"):
                    targets.append(m)
        else:
            die(f"Member or group '{target}' not found.")

        if not targets:
            die(f"No waiting/stopped workers matched '{target}'.")

        actor = args.by or "coordinator"
        switched: list[str] = []
        for name in targets:
            w = state["roster"][name]
            if actor != "coordinator" and actor != name and w.get("parent") != actor:
                die(f"Permission denied: '{actor}' cannot switch model for '{name}'.")
            old = w.get("model", "default")
            w["model"] = new_model
            if args.reasoning:
                w["reasoning"] = args.reasoning
            w.setdefault("model_history", []).append(
                {"ts": now_iso(), "from": old, "to": new_model, "reasoning": w.get("reasoning", "auto"), "reason": reason}
            )
            switched.append(f"{name} ({old}->{new_model})")

        if args.notify:
            mentions = " ".join(f"@{n}" for n in targets)
            post_to_board(run_dir, state, actor, f"{mentions} [model] switched to `{new_model}` ({reason}); continue unfinished work.", channel="main")

        save_state(run_dir, state)
        append_audit(run_dir, "model", actor, {"targets": targets, "to": new_model, "reason": reason})
    print(f"Switched {len(switched)} worker(s) to '{new_model}': {', '.join(switched)}")


def cmd_reasoning(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        level = args.level.strip().lower()
        if level not in VALID_REASONING:
            die(f"Invalid reasoning level '{level}'. Choose from: {VALID_REASONING}")
        reason = args.reason.strip() or "Reasoning level updated"
        target = (args.name or "all").strip()

        if target == "coordinator":
            old = state["coordinator"].get("reasoning", "auto")
            state["coordinator"]["reasoning"] = level
            state["config"]["default_reasoning"] = level
            save_state(run_dir, state)
            append_audit(run_dir, "reasoning", "coordinator", {"target": "coordinator", "from": old, "to": level})
            print(f"Switched coordinator & default reasoning: {old} -> {level} ({reason})")
            return

        targets: list[str] = []
        if target == "all":
            state["coordinator"]["reasoning"] = level
            state["config"]["default_reasoning"] = level
            targets = [n for n, w in state["roster"].items() if w["state"] != "killed"]
        elif target in state["roster"]:
            targets = [target]
        elif target in state["groups"]:
            targets = [m for m in state["groups"][target] if state["roster"].get(m, {}).get("state") != "killed"]
        else:
            die(f"Member or group '{target}' not found.")

        switched: list[str] = []
        for name in targets:
            w = state["roster"][name]
            old = w.get("reasoning", "auto")
            w["reasoning"] = level
            switched.append(f"{name} ({old}->{level})")

        if args.notify and targets:
            mentions = " ".join(f"@{n}" for n in targets)
            post_to_board(run_dir, state, args.by or "coordinator", f"{mentions} [reasoning] switched to `{level}` ({reason}).", channel="main")

        save_state(run_dir, state)
        append_audit(run_dir, "reasoning", args.by or "coordinator", {"targets": targets, "to": level})
    print(f"Reasoning set to '{level}' for {len(switched)} worker(s): {', '.join(switched) or '(default updated)'}")


def _spawn_workers_spec(
    run_dir: Path,
    state: dict[str, Any],
    name: str,
    brief: str,
    channels: list[str],
    workspace: str,
    fork_from: str,
    actor: str,
    mentions_only: bool,
    model: str = "",
    reasoning: str = "",
    priority: str = "normal",
    depends_on: list[str] | None = None,
    owns: list[str] | None = None,
    skills: list[str] | None = None,
    require_evidence: str = "",
    expect_files: list[str] | None = None,
    check_cmd: str = "",
    allow_mentions: list[str] | None = None,
    n: int = 1,
    tasks: list[str] | None = None,
) -> list[str]:
    created: list[str] = []
    if tasks:
        validate_worker_name(name)
        if name in state["groups"] or name in state["roster"]:
            die(f"Group/member '{name}' already exists.")
        planned = [f"{name}-{idx}" for idx in range(1, len(tasks) + 1)]
        for wname in planned:
            validate_worker_name(wname)
            if wname in state["roster"]:
                die(f"Member '{wname}' already exists.")
        extra = {name: list(planned), **{wname: list(depends_on or []) for wname in planned}}
        cyc = detect_dag_cycle(state["roster"], state["groups"], extra_edges=extra)
        if cyc:
            die(f"Cycle detected in --depends-on: {' -> '.join(cyc)}")
        for wname, slice_desc in zip(planned, tasks):
            full_brief = f"{brief.strip()}\n\nAssigned slice: {slice_desc}".strip()
            add_single_worker(
                run_dir, state, wname, full_brief, channels, workspace, fork_from, actor, mentions_only,
                model=model, reasoning=reasoning, priority=priority, depends_on=depends_on,
                owns=owns, skills=skills, require_evidence=require_evidence,
                expect_files=expect_files, check_cmd=check_cmd, allow_mentions=allow_mentions,
            )
            created.append(wname)
        state["groups"][name] = list(created)
    elif n and n > 1:
        validate_worker_name(name)
        if name in state["groups"] or name in state["roster"]:
            die(f"Group/member '{name}' already exists.")
        planned = [f"{name}-{idx}" for idx in range(1, n + 1)]
        for wname in planned:
            validate_worker_name(wname)
            if wname in state["roster"]:
                die(f"Member '{wname}' already exists.")
        extra = {name: list(planned), **{wname: list(depends_on or []) for wname in planned}}
        cyc = detect_dag_cycle(state["roster"], state["groups"], extra_edges=extra)
        if cyc:
            die(f"Cycle detected in --depends-on: {' -> '.join(cyc)}")
        for wname in planned:
            add_single_worker(
                run_dir, state, wname, brief, channels, workspace, fork_from, actor, mentions_only,
                model=model, reasoning=reasoning, priority=priority, depends_on=depends_on,
                owns=owns, skills=skills, require_evidence=require_evidence,
                expect_files=expect_files, check_cmd=check_cmd, allow_mentions=allow_mentions,
            )
            created.append(wname)
        state["groups"][name] = list(created)
    else:
        add_single_worker(
            run_dir, state, name, brief, channels, workspace, fork_from, actor, mentions_only,
            model=model, reasoning=reasoning, priority=priority, depends_on=depends_on,
            owns=owns, skills=skills, require_evidence=require_evidence,
            expect_files=expect_files, check_cmd=check_cmd, allow_mentions=allow_mentions,
        )
        created.append(name)
    return created


def cmd_add(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        channels = [c.strip() for c in (args.channels or "").split(",") if c.strip()]
        depends_on = [d.strip() for d in (args.depends_on or "").split(",") if d.strip()]
        owns = [o.strip() for o in (args.owns or "").split(",") if o.strip()]
        skills = [s.strip() for s in (args.skills or "").split(",") if s.strip()]
        expect_files = [e.strip() for e in (args.expect_files or "").split(",") if e.strip()]
        allow_mentions = [a.strip() for a in args.allow_mentions.split(",") if a.strip()] if args.allow_mentions else None
        actor = args.by or "coordinator"
        if actor != "coordinator" and actor not in state["roster"]:
            die(f"Adder '{actor}' not in roster.")
        if actor != "coordinator" and not channels:
            channels = [c for c in state["roster"][actor].get("channels", ["main"]) if c != "main"]

        mentions_only = not args.all_posts
        created = _spawn_workers_spec(
            run_dir, state, args.name, args.brief, channels, args.workspace,
            args.fork or "", actor, mentions_only,
            model=args.model or "", reasoning=args.reasoning or "", priority=args.priority,
            depends_on=depends_on, owns=owns, skills=skills, require_evidence=args.require_evidence or "",
            expect_files=expect_files, check_cmd=args.check_cmd or "",
            allow_mentions=allow_mentions, n=args.n, tasks=args.tasks,
        )
        save_state(run_dir, state)
        append_audit(run_dir, "add", actor, {"workers": created, "workspace": args.workspace, "depends_on": depends_on})
        dep_str = f" deps={depends_on}" if depends_on else ""
        eff_r = args.reasoning or state["config"].get("default_reasoning", "auto")
    print(
        f"Added {len(created)} worker(s): {', '.join(created)} "
        f"(ws={args.workspace}, model={args.model or state['config']['default_model']}, reasoning={eff_r}, prio={args.priority}{dep_str})"
    )


def cmd_batch_add(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    if args.file:
        p = Path(args.file)
        if not p.exists():
            die(f"Batch file not found: {p}")
        spec = json.loads(p.read_text(encoding="utf-8"))
    elif args.json:
        spec = json.loads(args.json)
    else:
        die("Provide --file <roster.json> or --json '<json>'.")

    channels_spec = spec.get("channels", []) if isinstance(spec, dict) else []
    workers_spec = spec.get("workers", []) if isinstance(spec, dict) else spec
    if not isinstance(workers_spec, list):
        die('Batch spec must be a JSON array of workers or {"channels": [...], "workers": [...]}.')

    with state_lock(run_dir):
        state = load_state(run_dir)
        # Pre-check entire batch DAG for cycles BEFORE touching disk or state
        extra_edges: dict[str, list[str]] = {}
        for item in workers_spec:
            w_deps = item.get("depends_on") or []
            if isinstance(w_deps, str):
                w_deps = [d.strip() for d in w_deps.split(",") if d.strip()]
            bname = str(item["name"])
            tasks_list = item.get("tasks")
            count_n = int(item.get("n") or 1)
            if tasks_list:
                members = [f"{bname}-{i}" for i in range(1, len(tasks_list) + 1)]
                extra_edges[bname] = members
                for m in members:
                    extra_edges[m] = list(w_deps)
            elif count_n > 1:
                members = [f"{bname}-{i}" for i in range(1, count_n + 1)]
                extra_edges[bname] = members
                for m in members:
                    extra_edges[m] = list(w_deps)
            else:
                extra_edges[bname] = list(w_deps)
        cyc = detect_dag_cycle(state["roster"], state["groups"], extra_edges=extra_edges)
        if cyc:
            die(f"Cycle detected in batch-add --depends-on: {' -> '.join(cyc)}")

        created_channels: list[str] = []
        for ch in channels_spec:
            cname = str(ch.get("name") or ch.get("channel") or "").strip().lstrip("#")
            if cname and cname not in state["channels"]:
                if not NAME_RE.match(cname):
                    die(f"Invalid channel name '{cname}'.")
                is_blind = bool(ch.get("blind", False))
                state["channels"][cname] = {
                    "topic": str(ch.get("topic") or ""),
                    "creator": "coordinator",
                    "archived": False,
                    "blind": is_blind,
                    "revealed": not is_blind,
                    "created_at": now_iso(),
                }
                created_channels.append(cname)

        all_created: list[str] = []
        for item in workers_spec:
            w_channels = item.get("channels") or []
            if isinstance(w_channels, str):
                w_channels = [c.strip() for c in w_channels.split(",") if c.strip()]
            w_deps = item.get("depends_on") or []
            if isinstance(w_deps, str):
                w_deps = [d.strip() for d in w_deps.split(",") if d.strip()]
            w_acl = item.get("allow_mentions")
            if isinstance(w_acl, str):
                w_acl = [a.strip() for a in w_acl.split(",") if a.strip()]
            w_owns = item.get("owns") or []
            if isinstance(w_owns, str):
                w_owns = [o.strip() for o in w_owns.split(",") if o.strip()]
            w_skills = item.get("skills") or []
            if isinstance(w_skills, str):
                w_skills = [s.strip() for s in w_skills.split(",") if s.strip()]
            w_expect = item.get("expect_files") or []
            if isinstance(w_expect, str):
                w_expect = [e.strip() for e in w_expect.split(",") if e.strip()]
            created = _spawn_workers_spec(
                run_dir, state,
                name=str(item["name"]),
                brief=str(item["brief"]),
                channels=w_channels,
                workspace=str(item.get("workspace") or "inherit"),
                fork_from=str(item.get("fork") or ""),
                actor=str(item.get("by") or "coordinator"),
                mentions_only=bool(item.get("mentions_only", True)),
                model=str(item.get("model") or ""),
                reasoning=str(item.get("reasoning") or ""),
                priority=str(item.get("priority") or "normal"),
                depends_on=w_deps,
                owns=w_owns,
                skills=w_skills,
                require_evidence=str(item.get("require_evidence") or ""),
                expect_files=w_expect,
                check_cmd=str(item.get("check_cmd") or ""),
                allow_mentions=w_acl,
                n=int(item.get("n") or 1),
                tasks=item.get("tasks"),
            )
            all_created.extend(created)

        save_state(run_dir, state)
        append_audit(run_dir, "batch_add", "coordinator", {"channels": created_channels, "workers": all_created})
    if created_channels:
        print(f"Created channels: {', '.join('#' + c for c in created_channels)}")
    print(f"Batch-added {len(all_created)} worker(s): {', '.join(all_created)}")


def cmd_diff(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    w = state["roster"].get(args.name)
    if not w:
        die(f"Worker '{args.name}' not found.")
    wtype = w.get("workspace_type", "")
    gpath = w.get("git_path", "")
    if wtype not in ("git-worktree", "git-clone") or not gpath or not Path(gpath).exists():
        die(f"Worker '{args.name}' has no active git workspace (type={wtype}).")
    p = Path(gpath)
    base = w.get("base_commit", "")
    print(f"=== Workspace Diff: {args.name} ({wtype} @ {gpath}, branch={w.get('git_branch')}) ===")
    st = run_git(["status", "--short"], cwd=p)
    if st.stdout.strip():
        print("\n-- Uncommitted Status --")
        print(st.stdout.strip())
    if base:
        lg = run_git(["log", "--oneline", f"{base}..HEAD"], cwd=p)
        if lg.stdout.strip():
            print("\n-- Commits Ahead of Base --")
            print(lg.stdout.strip())
        diff_args = ["diff", "--stat", base] if args.stat else ["diff", base]
        df = run_git(diff_args, cwd=p)
        print("\n-- Diff vs Base --")
        print(df.stdout.strip() or "(no diff)")
    else:
        diff_args = ["diff", "--stat"] if args.stat else ["diff"]
        df = run_git(diff_args, cwd=p)
        print(df.stdout.strip() or "(no diff)")


def cmd_land(args: argparse.Namespace) -> None:
    """Safely land a share/branch worker with non-destructive dry-run and pre-land gates."""
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        w = state["roster"].get(args.name)
        if not w:
            die(f"Worker '{args.name}' not found.")
        wtype = w.get("workspace_type", "")
        gpath = w.get("git_path", "")
        gbranch = w.get("git_branch", "")
        base = w.get("base_commit", "")
        if wtype not in ("git-worktree", "git-clone") or not gpath or not Path(gpath).exists():
            die(f"Worker '{args.name}' has no active git workspace to land (type={wtype}).")

        git_root = get_repo_root(state)
        if not git_root:
            die("Coordinator working directory is not a git repository.")

        wp = Path(gpath)
        st = run_git(["status", "--short"], cwd=wp)
        if st.stdout.strip():
            if args.no_autocommit:
                die(f"Worker '{args.name}' has uncommitted changes. Commit them first or omit --no-autocommit.")
            if not args.dry_run:
                ensure_git_identity(wp, source=git_root)
                run_git(["add", "-A"], cwd=wp)
                cm = run_git(["commit", "-m", f"swarm({args.name}): auto-commit before landing"], cwd=wp)
                if cm.returncode != 0:
                    die(f"Auto-commit in worker '{args.name}' failed: {cm.stderr.strip() or cm.stdout.strip()}")

        # Pre-land gates (sensitive paths, conflict markers, AST, --verify-cmd, empty-diff)
        gate_ok, changed_files, gate_msg = run_preland_gates(
            wp,
            base,
            check_conflicts=not args.no_check_conflicts,
            check_ast=args.check_ast,
            allow_sensitive=args.allow_sensitive,
            allow_empty=args.allow_empty,
            owns=w.get("owns") or [],
            allow_out_of_scope=args.allow_out_of_scope,
            verify_cmd=args.verify_cmd,
            verify_timeout=args.verify_timeout,
        )
        reviewed_commit = get_git_head(wp)
        state.setdefault("land_log", []).append({
            "ts": now_iso(),
            "worker": args.name,
            "dry_run": bool(args.dry_run),
            "ok": gate_ok,
            "reviewed_commit": reviewed_commit,
            "changed_files": changed_files,
            "detail": gate_msg,
        })
        if not gate_ok:
            record_failure_signature(state, args.name, f"land_gate:{gate_msg[:80]}")
            save_state(run_dir, state)
            append_audit(run_dir, "land_blocked", "coordinator", {"worker": args.name, "reason": gate_msg[:200], "commit": reviewed_commit})
            die(f"Pre-land gate failed for '{args.name}': {gate_msg}")

        # Prepare ref for clone (non-mutating temp ref for dry-run)
        land_ref = gbranch
        temp_ref_to_delete = ""
        if wtype == "git-clone":
            land_ref = (
                f"refs/swarm-dryrun/{state['run_id']}/{args.name}"
                if args.dry_run
                else f"refs/swarm-land/{state['run_id']}/{args.name}"
            )
            fe = run_git(["fetch", str(wp), f"{gbranch}:{land_ref}"], cwd=git_root)
            if fe.returncode != 0:
                die(f"Failed to fetch from clone '{wp}': {fe.stderr.strip()}")
            if args.dry_run:
                temp_ref_to_delete = land_ref

        try:
            if args.dry_run:
                if args.strategy == "merge":
                    ok_v, msg_v = virtual_merge_check(git_root, land_ref, base=base)
                    if not ok_v:
                        die(f"[dry-run] {msg_v}")
                    print(f"[dry-run] {msg_v} ({len(changed_files)} file(s); {gate_msg})")
                else:
                    print(f"[dry-run] Worker '{args.name}' ({land_ref}) ready for {args.strategy}: {len(changed_files)} file(s); {gate_msg}")
                save_state(run_dir, state)
                return

            # Clean-base guard on coordinator repo before real mutation
            base_st = run_git(["status", "--porcelain", "--untracked-files=no"], cwd=git_root)
            if base_st.stdout.strip():
                die(f"Clean-base guard: coordinator repo has uncommitted tracked changes:\n{base_st.stdout.strip()}")

            if args.strategy == "merge":
                ok_v, msg_v = virtual_merge_check(git_root, land_ref, base=base)
                if not ok_v:
                    die(f"Pre-merge virtual check failed for '{args.name}': {msg_v}")
                ensure_git_identity(git_root)
                res = run_git(["merge", "--no-ff", "-m", f"swarm: land {args.name}", land_ref], cwd=git_root)
                if res.returncode != 0:
                    die(f"Merge failed for '{args.name}'. Resolve conflicts or run `git merge --abort`.\n{res.stdout}\n{res.stderr}")
            elif args.strategy == "cherry-pick":
                if not base:
                    die("Missing base_commit for cherry-pick.")
                ensure_git_identity(git_root)
                res = run_git(["cherry-pick", f"{base}..{land_ref}"], cwd=git_root)
                if res.returncode != 0:
                    die(f"Cherry-pick failed for '{args.name}'. Resolve or run `git cherry-pick --abort`.\n{res.stdout}\n{res.stderr}")
            elif args.strategy == "patch":
                diff_res = run_git(["diff", base or "HEAD", land_ref], cwd=git_root)
                if not diff_res.stdout.strip():
                    if not args.allow_empty:
                        die(f"Empty patch diff for '{args.name}' (unverified/empty). Pass --allow-empty to override.")
                else:
                    ap = subprocess.run(
                        ["git", "apply", "--3way"],
                        cwd=str(git_root),
                        input=diff_res.stdout,
                        text=True,
                        encoding="utf-8",
                        capture_output=True,
                        check=False,
                    )
                    if ap.returncode != 0:
                        die(f"git apply failed for '{args.name}': {ap.stderr.strip()}")

            w["landed"] = True
            w["landed_commit"] = reviewed_commit
            save_state(run_dir, state)
            append_audit(
                run_dir,
                "land",
                "coordinator",
                {"worker": args.name, "strategy": args.strategy, "landed_commit": reviewed_commit, "files": changed_files},
            )
        finally:
            if temp_ref_to_delete:
                run_git(["update-ref", "-d", temp_ref_to_delete], cwd=git_root)
    print(f"Landed '{args.name}' ({reviewed_commit[:8]}) into {git_root} via {args.strategy}. Safe to kill when ready.")


def cmd_land_queue(args: argparse.Namespace) -> None:
    """P1.3 Bors/Refinery-style batch landing with optional binary bisect."""
    run_dir = get_run_dir(args.run)
    names = [n.strip() for n in args.names.split(",") if n.strip()]
    if not names:
        die("--names requires at least one worker name.")

    with state_lock(run_dir):
        state = load_state(run_dir)
        git_root = get_repo_root(state)
        if not git_root:
            die("Coordinator working directory is not a git repository.")

        base_st = run_git(["status", "--porcelain", "--untracked-files=no"], cwd=git_root)
        if base_st.stdout.strip():
            die(f"Clean-base guard: coordinator repo has uncommitted tracked changes:\n{base_st.stdout.strip()}")

        base_head = get_git_head(git_root)
        candidates: list[dict[str, Any]] = []
        failed: list[tuple[str, str]] = []

        for name in names:
            w = state["roster"].get(name)
            if not w:
                failed.append((name, "worker not found"))
                continue
            wtype = w.get("workspace_type", "")
            gpath = w.get("git_path", "")
            gbranch = w.get("git_branch", "")
            if wtype not in ("git-worktree", "git-clone") or not gpath or not Path(gpath).exists():
                failed.append((name, f"no active git workspace (type={wtype})"))
                continue
            wp = Path(gpath)
            st = run_git(["status", "--short"], cwd=wp)
            if st.stdout.strip():
                ensure_git_identity(wp, source=git_root)
                run_git(["add", "-A"], cwd=wp)
                cm = run_git(["commit", "-m", f"swarm({name}): auto-commit for land-queue"], cwd=wp)
                if cm.returncode != 0:
                    failed.append((name, f"auto-commit failed: {cm.stderr.strip()}"))
                    continue
            # Fast per-worker static gates (sensitive, conflict markers, empty-diff)
            ok_s, _, msg_s = run_preland_gates(
                wp,
                w.get("base_commit", ""),
                check_conflicts=not args.no_check_conflicts,
                check_ast=False,
                allow_sensitive=args.allow_sensitive,
                allow_empty=args.allow_empty,
                owns=w.get("owns") or [],
                allow_out_of_scope=args.allow_out_of_scope,
                verify_cmd="",
            )
            if not ok_s:
                failed.append((name, msg_s))
                continue
            ref = gbranch
            if wtype == "git-clone":
                ref = f"refs/swarm-land/{state['run_id']}/{name}"
                fe = run_git(["fetch", str(wp), f"{gbranch}:{ref}"], cwd=git_root)
                if fe.returncode != 0:
                    failed.append((name, f"fetch failed: {fe.stderr.strip()}"))
                    continue
            ok_v, msg_v = virtual_merge_check(git_root, ref, base=w.get("base_commit", ""))
            if not ok_v:
                failed.append((name, msg_v))
                continue
            candidates.append({"name": name, "worker": w, "wp": wp, "ref": ref, "head": get_git_head(wp)})

        if not candidates:
            for n, r in failed:
                print(f"  FAILED {n}: {r}")
            die("No clean candidates left in land-queue.")

        wt_dir = run_dir / "land-queue-wt"
        if wt_dir.exists():
            run_git(["worktree", "remove", "--force", str(wt_dir)], cwd=git_root)
            force_rmtree(wt_dir)

        res_wt = run_git(["worktree", "add", "--detach", str(wt_dir), base_head], cwd=git_root)
        if res_wt.returncode != 0:
            die(f"Failed to create integration worktree: {res_wt.stderr.strip()}")

        landed_names: list[str] = []
        try:
            ensure_git_identity(wt_dir, source=git_root)

            def test_batch(batch: list[dict[str, Any]]) -> tuple[bool, str]:
                run_git(["merge", "--abort"], cwd=wt_dir)
                run_git(["reset", "--hard", base_head], cwd=wt_dir)
                run_git(["clean", "-fd"], cwd=wt_dir)
                for item in batch:
                    m = run_git(["merge", "--no-ff", "-m", f"swarm: queue {item['name']}", item["ref"]], cwd=wt_dir)
                    if m.returncode != 0:
                        run_git(["merge", "--abort"], cwd=wt_dir)
                        return False, f"merge conflict on {item['name']}"
                ok_g, _, msg_g = run_preland_gates(
                    wt_dir,
                    base_head,
                    check_conflicts=not args.no_check_conflicts,
                    check_ast=args.check_ast,
                    allow_sensitive=args.allow_sensitive,
                    allow_empty=True,
                    verify_cmd=args.verify_cmd,
                    verify_timeout=args.verify_timeout,
                    parallel_gates=args.parallel_gates,
                )
                return ok_g, msg_g

            def isolate(batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
                ok, msg = test_batch(batch)
                if ok:
                    return batch
                if len(batch) == 1:
                    failed.append((batch[0]["name"], msg))
                    return []
                mid = len(batch) // 2
                left_ok = isolate(batch[:mid])
                right_ok = isolate(batch[mid:])
                return left_ok + right_ok

            ok_all, msg_all = test_batch(candidates)
            if ok_all:
                healthy = candidates
            elif args.bisect:
                healthy = isolate(candidates)
                if healthy:
                    ok_h, msg_h = test_batch(healthy)
                    if not ok_h:
                        # Fallback to individual sequential verification if interaction failure
                        final_healthy: list[dict[str, Any]] = []
                        for item in healthy:
                            ok_one, msg_one = test_batch(final_healthy + [item])
                            if ok_one:
                                final_healthy.append(item)
                            else:
                                failed.append((item["name"], f"interaction failure: {msg_one}"))
                        healthy = final_healthy
            else:
                die(f"land-queue batch failed (pass --bisect to isolate failing branches): {msg_all}")

            if healthy:
                ok_fin, msg_fin = test_batch(healthy)
                if not ok_fin:
                    die(f"Final integration check failed: {msg_fin}")
                tip_sha = get_git_head(wt_dir)
                ensure_git_identity(git_root)
                ff = run_git(["merge", "--ff-only", tip_sha], cwd=git_root)
                if ff.returncode != 0:
                    die(f"Fast-forward into coordinator repo failed: {ff.stderr.strip()}")
                for item in healthy:
                    item["worker"]["landed"] = True
                    item["worker"]["landed_commit"] = item["head"]
                    landed_names.append(item["name"])
        finally:
            run_git(["worktree", "remove", "--force", str(wt_dir)], cwd=git_root)
            run_git(["worktree", "prune"], cwd=git_root)
            force_rmtree(wt_dir)

        save_state(run_dir, state)
        append_audit(
            run_dir,
            "land_queue",
            "coordinator",
            {"landed": landed_names, "failed": [{"worker": n, "reason": r[:200]} for n, r in failed]},
        )

    print(f"Land-queue complete: landed={landed_names} | failed={[n for n, _ in failed]}")
    for n, r in failed:
        print(f"  ISOLATED FAILURE [{n}]: {r}")


def cmd_kill(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        actor = args.by or "coordinator"
        targets: list[str] = []
        if args.name in state["roster"]:
            targets = [args.name]
        elif args.name in state["groups"]:
            targets = [m for m in state["groups"][args.name] if state["roster"].get(m, {}).get("state") != "killed"]
            if not targets:
                die(f"No live members left in group '{args.name}'.")
        else:
            die(f"Member or group '{args.name}' not found.")

        for tname in targets:
            w = state["roster"][tname]
            if w["state"] == "killed":
                continue
            if actor != "coordinator" and w.get("parent") != actor:
                die(f"Permission denied: '{actor}' can only kill helpers it added (parent='{w.get('parent')}').")
            if not args.force:
                unlanded, ch = has_unlanded_changes(w)
                if unlanded:
                    die(
                        f"Refusing to kill '{tname}': unlanded git changes detected "
                        f"(dirty={ch['dirty']}, commits_ahead={ch['commits_ahead']}, landed_commit={w.get('landed_commit') or 'none'}). "
                        f"Run `diff --name {tname}` / `land --name {tname}` first, or pass `--force` to discard."
                    )

        surviving_helpers: list[str] = []
        for tname in targets:
            w = state["roster"][tname]
            if w["state"] == "killed":
                continue
            cleanup_workspace(w, state=state, keep_branch=args.keep_branch)
            w["state"] = "killed"
            w["killed_reason"] = args.reason or f"Killed by {actor}"
            for hname, hw in state["roster"].items():
                if hw.get("parent") == tname and hw["state"] != "killed":
                    surviving_helpers.append(hname)

        save_state(run_dir, state)
        append_audit(run_dir, "kill", actor, {"targets": targets, "force": bool(args.force), "reason": args.reason})
    print(f"Killed: {', '.join(targets)} (permanent; names cannot be reused).")
    if surviving_helpers:
        print(f"WARNING: Surviving helper(s) added by killed worker(s) remain live: {', '.join(surviving_helpers)}")


def cmd_stop(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        if args.name == "all" or not args.name:
            targets = [n for n, w in state["roster"].items() if w["state"] in ("waiting", "working")]
        elif args.name in state["roster"]:
            targets = [args.name]
        elif args.name in state["groups"]:
            targets = [m for m in state["groups"][args.name] if state["roster"].get(m, {}).get("state") in ("waiting", "working")]
        else:
            die(f"Member or group '{args.name}' not found.")

        stopped: list[str] = []
        for name in targets:
            w = state["roster"][name]
            if w["state"] != "killed":
                w["state"] = "stopped"
                stopped.append(name)
        save_state(run_dir, state)
    print(f"Stopped {len(stopped)} worker(s): {', '.join(stopped) or '(none)'} (revived on next @mention).")


def cmd_status(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    total_turns = sum(int(w.get("turns_run", 0)) for w in state["roster"].values())
    print(
        f"Swarm: {state['title']} ({state['run_id']}) | v{state.get('version', VERSION)} | "
        f"wave={state['config']['wave']} ({state.get('wave_counter',0)}/{state['config']['max_waves']}) | "
        f"turns={total_turns}/{state['config']['max_total_turns']} | posts=#{len(state['board'])} | "
        f"pins={len(state['pins'])} | kv={len(state['kv'])} | done={state.get('done_posted', False)}"
    )
    ch_labels = []
    for k, v in state["channels"].items():
        tags = []
        if v.get("blind") and not v.get("revealed"):
            tags.append("blind")
        elif v.get("blind") and v.get("revealed"):
            tags.append("revealed")
        if v.get("archived"):
            tags.append("archived")
        suffix = f"[{'/'.join(tags)}]" if tags else ""
        ch_labels.append(f"#{k}{suffix}")
    print(f"Channels: {', '.join(ch_labels)}")
    if not state["roster"]:
        print("Roster: (empty)")
        return
    print(f"Roster ({len(state['roster'])}):")
    for name, w in state["roster"].items():
        ch_str = ",".join("#" + c for c in w.get("channels", ["main"]))
        fork_str = f" fork={w['forked_from']}" if w.get("forked_from") else ""
        parent_str = f" parent={w['parent']}" if w.get("parent") != "coordinator" else ""
        done_str = f" [done@#{w['done_seq']}]" if w.get("done") else ""
        land_str = f" [landed@{w['landed_commit'][:7]}]" if w.get("landed") and w.get("landed_commit") else (" [landed]" if w.get("landed") else "")
        halt_str = " [LOOP-HALTED]" if w.get("loop_halted") else ""
        unmet = unsatisfied_dependencies(state, w)
        dep_str = f" blocked=({','.join(unmet)})" if unmet else ""
        print(
            f"  - {name:<16} state={w['state']:<8} model={w.get('model','default'):<10} "
            f"reason={resolve_reasoning(state, w):<6} ws={w['workspace_type']:<12} prio={w.get('priority','normal'):<6} "
            f"ch=[{ch_str}] read=#{w['last_read_seq']} post=#{w['last_post_seq']}"
            f"{done_str}{land_str}{halt_str}{dep_str}{parent_str}{fork_str}"
        )


def cmd_channel(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    op = args.op

    if op == "list":
        state = load_state(run_dir)
        for cname, ch in state["channels"].items():
            subs = [n for n, w in state["roster"].items() if w["state"] != "killed" and cname in w.get("channels", [])]
            flags = []
            if ch.get("blind") and not ch.get("revealed"):
                flags.append("BLIND")
            elif ch.get("blind") and ch.get("revealed"):
                flags.append("REVEALED")
            if ch.get("archived"):
                flags.append("ARCHIVED")
            fstr = f" [{' '.join(flags)}]" if flags else ""
            print(f"  #{cname:<14} subs={len(subs)} ({', '.join(subs) or '-'}){fstr} | {ch.get('topic', '')}")
        return

    cname = (args.channel or "").strip().lstrip("#")
    if not cname:
        die("--channel is required for this operation.")

    with state_lock(run_dir):
        state = load_state(run_dir)
        if op == "create":
            if not NAME_RE.match(cname):
                die(f"Invalid channel name '{cname}'.")
            if cname in state["channels"]:
                die(f"Channel '#{cname}' already exists.")
            is_blind = bool(args.blind)
            state["channels"][cname] = {
                "topic": args.topic or "",
                "creator": args.by or "coordinator",
                "archived": False,
                "blind": is_blind,
                "revealed": not is_blind,
                "created_at": now_iso(),
            }
            save_state(run_dir, state)
            append_audit(run_dir, "channel", args.by or "coordinator", {"op": "create", "channel": cname, "blind": is_blind})
            print(f"Created channel #{cname}{' [BLIND]' if is_blind else ''}")

        elif op == "reveal":
            if cname not in state["channels"]:
                die(f"Channel '#{cname}' not found.")
            state["channels"][cname]["revealed"] = True
            save_state(run_dir, state)
            append_audit(run_dir, "channel", args.by or "coordinator", {"op": "reveal", "channel": cname})
            print(f"Revealed blind channel #{cname}; all subscribers can now read sibling posts.")

        elif op == "archive":
            if cname == "main":
                die("Cannot archive #main.")
            if cname not in state["channels"]:
                die(f"Channel '#{cname}' not found.")
            state["channels"][cname]["archived"] = True
            save_state(run_dir, state)
            append_audit(run_dir, "channel", args.by or "coordinator", {"op": "archive", "channel": cname})
            print(f"Archived channel #{cname}")

        elif op in ("subscribe", "unsubscribe"):
            if cname not in state["channels"]:
                die(f"Channel '#{cname}' not found.")
            if cname == "main" and op == "unsubscribe":
                die("Everyone is always in #main.")
            target = args.name
            if not target or target not in state["roster"]:
                die(f"Worker '{target}' not found.")
            actor = args.by or "coordinator"
            w = state["roster"][target]
            if actor not in ("coordinator", target) and w.get("parent") != actor:
                die(f"Permission denied: '{actor}' cannot change subscriptions for '{target}'.")
            subs = w.setdefault("channels", ["main"])
            if op == "subscribe":
                if cname not in subs:
                    subs.append(cname)
            else:
                if cname in subs:
                    subs.remove(cname)
            save_state(run_dir, state)
            append_audit(run_dir, "channel", actor, {"op": op, "channel": cname, "target": target})
            print(f"{op.capitalize()}d '{target}' -> #{cname} (channels={subs})")


def cmd_post(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        sender = args.sender or "coordinator"
        if sender != "coordinator" and sender not in state["roster"]:
            die(f"Unknown sender '{sender}'.")
        ch = (args.channel or "").strip().lstrip("#")
        if not ch:
            ch = state["roster"][sender]["default_channel"] if sender in state["roster"] else "main"

        text = args.text.strip()
        if args.to:
            prefix = " ".join(t if t.startswith("@") else f"@{t}" for t in args.to.split())
            if not text.startswith(prefix):
                text = f"{prefix} {text}"

        entry = post_to_board(run_dir, state, sender, text, channel=ch)
        if args.mentions_only is not None and sender in state["roster"]:
            state["roster"][sender]["mentions_only"] = args.mentions_only == "true"
        save_state(run_dir, state)
    targets = ", ".join(entry["direct_mentions"]) or (
        "ALL" if entry["broadcast_all"] else ("coordinator" if entry["mentions_coordinator"] else "none")
    )
    denied_note = f" | acl_denied={entry['denied_mentions']}" if entry.get("denied_mentions") else ""
    print(f"Posted #{entry['seq']} in #{ch} from {sender} (wakes: {targets}{denied_note})")


def cmd_read(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)

    if args.status:
        for name, w in state["roster"].items():
            print(
                f"{name}: state={w['state']} model={w.get('model','default')} "
                f"wake_mode={'mentions' if w['mentions_only'] else 'anything'} "
                f"last_read_seq=#{w['last_read_seq']} last_post_seq=#{w['last_post_seq']} "
                f"done={w.get('done', False)} last_post_time={w.get('last_post_time') or '-'} channels={w['channels']}"
            )
        print(
            f"coordinator: last_read_seq=#{state['coordinator']['last_read_seq']} "
            f"model={state['coordinator'].get('model','default')} done_posted={state.get('done_posted', False)}"
        )
        return

    viewer = args.as_member or "coordinator"
    if args.seq:
        wanted = {int(s.strip().lstrip("#")) for s in args.seq.split(",") if s.strip()}
        posts = [p for p in state["board"] if p["seq"] in wanted]
    elif args.channel == "*":
        posts = [p for p in state["board"] if p["seq"] > args.since]
    elif args.channel:
        ch = args.channel.lstrip("#")
        if viewer != "coordinator":
            posts = [p for p in visible_posts_for_member(state, viewer, since=args.since) if p["channel"] == ch]
        else:
            posts = [p for p in state["board"] if p["seq"] > args.since and p["channel"] == ch]
    else:
        posts = visible_posts_for_member(state, viewer, since=args.since)

    if args.grep:
        pat = re.compile(args.grep, re.IGNORECASE)
        posts = [p for p in posts if pat.search(p["text"]) or pat.search(p["from"])]

    if args.tail and args.tail > 0:
        posts = posts[-args.tail :]
    elif args.limit > 0:
        posts = posts[: args.limit]

    if posts and viewer == "coordinator" and (not args.channel or args.channel == "*") and not args.grep and not args.seq:
        max_seq = max(p["seq"] for p in posts)
        if max_seq > int(state["coordinator"].get("last_read_seq", 0)):
            with state_lock(run_dir):
                fresh = load_state(run_dir)
                if max_seq > int(fresh["coordinator"].get("last_read_seq", 0)):
                    fresh["coordinator"]["last_read_seq"] = max_seq
                    save_state(run_dir, fresh)

    if args.json:
        print(json.dumps(posts, indent=2, ensure_ascii=False))
        return

    if not posts:
        print(f"No posts matched (since=#{args.since}).")
        return
    for p in posts:
        print(f"#{p['seq']} [#{p['channel']}] {p['from']}: {p['text']}")


def cmd_pin(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    if args.op == "list":
        state = load_state(run_dir)
        if not state["pins"]:
            print("No pinned decisions.")
            return
        for p in state["pins"]:
            ref = f" (ref #{p['seq']})" if p.get("seq") else ""
            print(f"  [{p['id']}] {p['title']}{ref}: {p['text']} (by {p['by']})")
        return

    with state_lock(run_dir):
        state = load_state(run_dir)
        if args.op == "add":
            pid = len(state["pins"]) + 1
            text = args.text or ""
            if args.seq and not text:
                match = next((b for b in state["board"] if b["seq"] == args.seq), None)
                if not match:
                    die(f"Board post #{args.seq} not found.")
                text = match["text"]
            if not text:
                die("Provide --text or --seq to pin.")
            state["pins"].append({
                "id": pid,
                "seq": args.seq or 0,
                "title": args.title or f"Decision {pid}",
                "text": text.strip(),
                "by": args.by or "coordinator",
                "ts": now_iso(),
            })
            save_state(run_dir, state)
            append_audit(run_dir, "pin", args.by or "coordinator", {"op": "add", "id": pid, "title": args.title or f"Decision {pid}"})
            print(f"Pinned [{pid}] {args.title or f'Decision {pid}'}")
        elif args.op == "remove":
            before = len(state["pins"])
            state["pins"] = [p for p in state["pins"] if p["id"] != args.id]
            if len(state["pins"]) == before:
                die(f"Pin id {args.id} not found.")
            save_state(run_dir, state)
            append_audit(run_dir, "pin", args.by or "coordinator", {"op": "remove", "id": args.id})
            print(f"Removed pin [{args.id}]")


def cmd_kv(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    if args.op in ("list", "get"):
        state = load_state(run_dir)
        if args.op == "list":
            if not state["kv"]:
                print("Blackboard KV is empty.")
                return
            for k, v in sorted(state["kv"].items()):
                print(f"  {k} = {v['value']} (by {v['by']} @ {v['ts']})")
        else:
            if not args.key or args.key not in state["kv"]:
                die(f"KV key '{args.key}' not found.")
            print(state["kv"][args.key]["value"])
        return

    with state_lock(run_dir):
        state = load_state(run_dir)
        if args.op == "set":
            if not args.key:
                die("--key is required.")
            state["kv"][args.key] = {"value": args.value, "by": args.by or "coordinator", "ts": now_iso()}
            save_state(run_dir, state)
            append_audit(run_dir, "kv", args.by or "coordinator", {"op": "set", "key": args.key})
            print(f"KV set: {args.key}")
        elif args.op == "delete":
            if not args.key or args.key not in state["kv"]:
                die(f"KV key '{args.key}' not found.")
            del state["kv"][args.key]
            save_state(run_dir, state)
            append_audit(run_dir, "kv", args.by or "coordinator", {"op": "delete", "key": args.key})
            print(f"KV deleted: {args.key}")


def _format_shared_context(state: dict[str, Any]) -> str:
    parts: list[str] = []
    if state.get("pins"):
        parts.append("Pinned Decisions:")
        for p in state["pins"][-10:]:
            ref = f" (#{p['seq']})" if p.get("seq") else ""
            parts.append(f"  - {p['title']}{ref}: {p['text']}")
    if state.get("kv"):
        parts.append("Shared Blackboard (KV):")
        for k, v in sorted(state["kv"].items()):
            val = str(v["value"])
            if len(val) > 300:
                val = val[:300] + "..."
            parts.append(f"  - {k}: {val}")
    return "\n".join(parts) if parts else "(None)"


def cmd_prompts(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        wave_size = args.wave if args.wave is not None else int(state["config"]["wave"])
        if wave_size < 1:
            die("--wave must be >= 1.")

        # P1.2 Run budget circuit breaker
        total_turns = sum(int(w.get("turns_run", 0)) for w in state["roster"].values())
        max_total_turns = int(state["config"].get("max_total_turns", 100))
        max_waves = int(state["config"].get("max_waves", 20))
        if not args.override_budget:
            if total_turns >= max_total_turns:
                die(f"Run budget exceeded: total turns {total_turns} >= max_total_turns ({max_total_turns}). Pass --override-budget to continue.")
            if int(state.get("wave_counter", 0)) >= max_waves:
                die(f"Run budget exceeded: waves {state.get('wave_counter', 0)} >= max_waves ({max_waves}). Pass --override-budget to continue.")

        pending = get_pending_wakeups(state)
        if args.agents:
            wanted = {a.strip() for a in args.agents.split(",") if a.strip()}
            pending = [(w, posts) for w, posts in pending if w["name"] in wanted]

        if not pending:
            blocked = [
                w["name"]
                for w in state["roster"].values()
                if w["state"] in ("waiting", "stopped") and unsatisfied_dependencies(state, w)
            ]
            if blocked:
                print(f"No unblocked workers ready. Waiting on dependencies: {', '.join(blocked)}")
            else:
                print("No workers have pending briefs or unread wakeups.")
            return

        deferred_count = 0
        if not args.all_waves and len(pending) > wave_size:
            deferred_count = len(pending) - wave_size
            to_dispatch = pending[:wave_size]
        else:
            to_dispatch = pending

        state["wave_counter"] = int(state.get("wave_counter", 0)) + 1
        wave_id = state["wave_counter"]
        shared_ctx = _format_shared_context(state)
        stale_min = int(state["config"].get("stale_minutes", 20))

        dispatched: list[dict[str, Any]] = []
        for w, new_posts in to_dispatch:
            name = w["name"]
            retry_info = w.get("pending_retry")
            if isinstance(retry_info, dict):
                turn_num = int(retry_info["turn"])
                attempt = int(retry_info["attempt"])
                w["pending_retry"] = None
            else:
                turn_num = int(w.get("turns_run", 0)) + 1
                attempt = 1
                w["turns_run"] = turn_num

            # P0.3 Fenced lease_id & attempt-versioned output paths
            lease_id = uuid.uuid4().hex[:12]
            job_id = f"{name}:t{turn_num}_a{attempt}"
            post_out = run_dir / "inbox" / f"{name}_t{turn_num}_a{attempt}.json"
            prompt_path = run_dir / "prompts" / f"{name}_t{turn_num}_a{attempt}.txt"
            lease_expires_at = (now_utc() + dt.timedelta(minutes=max(1, stale_min))).isoformat()

            since_seq = int(w.get("last_read_seq", 0))
            new_block = "\n".join(f"#{p['seq']} [#{p['channel']}] {p['from']}: {p['text']}" for p in new_posts)
            recent_view = visible_posts_for_member(state, name, since=0)[-25:]
            board_view = "\n".join(f"#{p['seq']} [#{p['channel']}] {p['from']}: {p['text']}" for p in recent_view) or "(Empty)"
            role_line = "worker" if w["parent"] == "coordinator" else f"helper added by {w['parent']}"
            fork_block = w.get("fork_summary") or "Forked Context: (fresh conversation)"
            eff_reasoning = resolve_reasoning(state, w)
            reasoning_block = REASONING_PROTOCOLS[eff_reasoning]
            owns_line = ", ".join(w.get("owns") or []) or "(unrestricted — follow your brief)"
            skills_line = ", ".join(w.get("skills") or []) or "(none)"
            skills_block = render_worker_skills_block(state, w)
            ev_mode = w.get("require_evidence", "off")
            err_ctx = str(w.get("last_error_context") or "").strip()
            retry_block = (
                f"Attempt #{attempt} (RETRY — previous attempt failed; fix this exact issue):\n{err_ctx}"
                if err_ctx
                else f"Attempt #{attempt} (fresh)"
            )

            rendered = render_template(
                "worker",
                {
                    "agent": name,
                    "swarm_title": state["title"],
                    "role_line": role_line,
                    "model_name": w.get("model", "default"),
                    "reasoning_level": eff_reasoning,
                    "reasoning_block": reasoning_block,
                    "lease_id": lease_id,
                    "owns_line": owns_line,
                    "skills_line": skills_line,
                    "skills_block": skills_block,
                    "evidence_mode": ev_mode,
                    "retry_block": retry_block,
                    "channels_line": ", ".join("#" + c for c in w.get("channels", ["main"])),
                    "default_channel": w.get("default_channel", "main"),
                    "wake_mode": "mentions_only" if w.get("mentions_only", True) else "all_in_channels",
                    "workspace_mode": f"{w.get('workspace_type', 'inherit')} ({w.get('git_branch') or 'no branch'})",
                    "working_dir": w.get("working_dir", str(Path.cwd())),
                    "scratch_dir": w.get("scratch_dir", ""),
                    "fork_block": fork_block,
                    "shared_context": shared_ctx,
                    "since_seq": since_seq,
                    "new_messages": new_block,
                    "board_view": board_view,
                    "post_out": str(post_out),
                },
            )
            prompt_path.write_text(rendered, encoding="utf-8")
            w["state"] = "working"
            w["last_read_seq"] = len(state["board"])
            w["active_lease_id"] = lease_id
            w["active_job_id"] = job_id

            job = {
                "id": job_id,
                "wave_id": wave_id,
                "agent": name,
                "turn": turn_num,
                "attempt": attempt,
                "lease_id": lease_id,
                "lease_expires_at": lease_expires_at,
                "reviewed_commit": "",
                "model": w.get("model", "default"),
                "reasoning": eff_reasoning,
                "prompt_path": str(prompt_path),
                "post_out": str(post_out),
                "status": "dispatched",
                "dispatched_at": now_iso(),
                "prev_last_read_seq": since_seq,
            }
            state["jobs"][job_id] = job
            dispatched.append(job)

        save_state(run_dir, state)
        append_audit(run_dir, "prompts", "coordinator", {"wave_id": wave_id, "jobs": [j["id"] for j in dispatched]})

    waves = [dispatched[i : i + wave_size] for i in range(0, len(dispatched), wave_size)]
    print(f"Wave #{wave_id}: Dispatching {len(dispatched)} worker(s) | Wave size: {wave_size} | Deferred to next wave: {deferred_count}")
    for idx, batch in enumerate(waves, 1):
        label = f"Wave #{wave_id}" if len(waves) == 1 else f"Wave #{wave_id}.{idx}/{len(waves)}"
        print(f"\n--- {label} ({len(batch)} parallel Gemini Tasks) ---")
        for j in batch:
            print(f"  [{j['id']}] agent={j['agent']} model={j['model']} reasoning={j['reasoning']} lease={j['lease_id']} | prompt={j['prompt_path']}")
            print(f"       instruction: Read {j['prompt_path']} and follow it exactly. It is your whole brief.")
    print("\nLaunch these Gemini Tasks in parallel, wait for them to finish, then run `collect`.")
    if deferred_count:
        print(f"({deferred_count} more pending worker(s) remain in `waiting` and will get fresh context on the next `prompts` call.)")


def cmd_check(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    dispatched = [j for j in state["jobs"].values() if j["status"] == "dispatched"]
    if not dispatched:
        print("No uncollected dispatched jobs.")
        return
    stale_ids = {j["id"] for j in get_stale_jobs(state, stale_minutes=args.stale_minutes)}
    missing = 0
    invalid = 0
    for j in dispatched:
        p = Path(j["post_out"])
        if not p.exists():
            missing += 1
            tag = "STALE/MISSING" if j["id"] in stale_ids else "MISSING"
            print(f"  [{j['id']}] agent={j['agent']} lease={j.get('lease_id','-')} | {tag}: {p}")
        else:
            raw = p.read_text(encoding="utf-8", errors="replace").strip()
            if raw == "NO OUTPUT" or read_json_lenient(p) is not None:
                print(f"  [{j['id']}] agent={j['agent']} lease={j.get('lease_id','-')} | READY")
            else:
                invalid += 1
                print(f"  [{j['id']}] agent={j['agent']} lease={j.get('lease_id','-')} | INVALID_JSON: {p}")
    print(f"Summary: total={len(dispatched)} ready={len(dispatched)-missing-invalid} missing={missing} invalid_json={invalid}")
    if missing or invalid:
        print("Tip: Run `recover --all-missing` (or `--job <id>`) to cleanly requeue with a fresh lease_id.")


def cmd_recover(args: argparse.Namespace) -> None:
    """P0.3 Fenced recovery: never decrements turns_run; bumps attempt & expires old lease."""
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        dispatched = [j for j in state["jobs"].values() if j["status"] == "dispatched"]
        if not dispatched:
            print("No dispatched jobs to recover.")
            return

        stale_ids = {j["id"] for j in get_stale_jobs(state, stale_minutes=args.stale_minutes)}
        to_recover: list[tuple[dict[str, Any], str]] = []

        for j in dispatched:
            p = Path(j["post_out"])
            is_missing = not p.exists()
            is_invalid = (
                p.exists()
                and p.read_text(encoding="utf-8", errors="replace").strip() != "NO OUTPUT"
                and read_json_lenient(p) is None
            )
            if args.job and j["id"] == args.job:
                to_recover.append((j, "manual_recover"))
            elif args.stale and j["id"] in stale_ids:
                to_recover.append((j, "stale_timeout"))
            elif args.all_missing and (is_missing or is_invalid):
                to_recover.append((j, "invalid_json" if is_invalid else "missing_output"))

        if not to_recover:
            print("No jobs matched recovery criteria (use --job <id>, --stale, or --all-missing).")
            return

        recovered_agents: list[str] = []
        halted_notes: list[str] = []
        for j, reason_sig in to_recover:
            j["status"] = "expired" if reason_sig == "stale_timeout" else "recovered"
            w = state["roster"].get(j["agent"])
            if w and w["state"] != "killed":
                w["state"] = "waiting"
                w["last_read_seq"] = int(j.get("prev_last_read_seq", 0))
                w["active_lease_id"] = ""
                w["active_job_id"] = ""
                # Preserve turns_run; schedule next attempt version (a1 -> a2)
                w["pending_retry"] = {
                    "turn": int(j.get("turn", w.get("turns_run", 1))),
                    "attempt": int(j.get("attempt", 1)) + 1,
                }
                esc_note = ""
                if not args.no_escalate:
                    old_r, new_r = escalate_reasoning(state, w)
                    if new_r != old_r:
                        esc_note = f" [reasoning auto-escalated: {old_r}->{new_r}]"
                w["last_error_context"] = (
                    f"Previous job {j['id']} failed ({reason_sig}). "
                    f"Write strictly valid JSON to the new output path with the new lease_id.{esc_note}"
                )
                cnt, halted = record_failure_signature(state, j["agent"], reason_sig)
                if halted:
                    halted_notes.append(f"{j['agent']} halted after {cnt}x {reason_sig}")
                recovered_agents.append(f"{j['agent']} (next attempt a{w['pending_retry']['attempt']}{esc_note})")

        save_state(run_dir, state)
        append_audit(run_dir, "recover", "coordinator", {"jobs": [j["id"] for j, _ in to_recover], "halted": halted_notes})
    print(f"Recovered {len(to_recover)} job(s) -> reset to waiting: {', '.join(recovered_agents)}. Run `prompts` to re-dispatch.")
    for h in halted_notes:
        print(f"  LOOP-GUARD HALT: {h}")


def cmd_collect(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        collected = 0
        awaiting = 0
        invalid = 0
        stale_ignored = 0
        notes: list[str] = []

        for job_id, job in list(state["jobs"].items()):
            if job["status"] != "dispatched":
                continue
            post_path = Path(job["post_out"])
            if not post_path.exists():
                awaiting += 1
                continue

            agent = job["agent"]
            w = state["roster"].get(agent)
            raw_text = post_path.read_text(encoding="utf-8", errors="replace").strip()
            if raw_text == "NO OUTPUT":
                job["status"] = "no_output"
                job["collected_at"] = now_iso()
                if w and w["state"] != "killed":
                    w["state"] = "waiting"
                    w["active_lease_id"] = ""
                notes.append(f"{agent}: NO OUTPUT")
                collected += 1
                continue

            data = read_json_lenient(post_path)
            if not data:
                invalid += 1
                notes.append(f"{agent}: INVALID JSON at {post_path} (run `recover --job {job_id}`)")
                continue

            # P0.3 Fenced lease_id validation
            expected_lease = str(job.get("lease_id") or "")
            given_lease = str(data.get("lease_id") or "").strip()
            if expected_lease and given_lease and given_lease != expected_lease:
                job["status"] = "stale_ignored"
                job["collected_at"] = now_iso()
                stale_ignored += 1
                notes.append(f"{agent}: STALE_IGNORED (lease mismatch: got {given_lease}, expected {expected_lease})")
                append_audit(run_dir, "stale_ignored", agent, {"job_id": job_id, "got": given_lease, "expected": expected_lease})
                continue
            if w and expected_lease and w.get("active_lease_id") and w["active_lease_id"] != expected_lease:
                job["status"] = "stale_ignored"
                job["collected_at"] = now_iso()
                stale_ignored += 1
                notes.append(f"{agent}: STALE_IGNORED (superseded lease {expected_lease})")
                append_audit(run_dir, "stale_ignored", agent, {"job_id": job_id, "superseded": expected_lease})
                continue

            # 1. Apply channel subscriptions / unsubscriptions & wake mode
            if w:
                for ch in data.get("subscribe_channels") or []:
                    cname = str(ch).strip().lstrip("#")
                    if cname in state["channels"] and not state["channels"][cname].get("archived"):
                        if cname not in w["channels"]:
                            w["channels"].append(cname)
                for ch in data.get("unsubscribe_channels") or []:
                    cname = str(ch).strip().lstrip("#")
                    if cname != "main" and cname in w["channels"]:
                        w["channels"].remove(cname)
                if "mentions_only" in data and isinstance(data["mentions_only"], bool):
                    w["mentions_only"] = data["mentions_only"]

            # 2. Apply shared blackboard KV writes from worker
            if isinstance(data.get("set_kv"), dict):
                for k, v in data["set_kv"].items():
                    key = str(k).strip()
                    if key:
                        state["kv"][key] = {"value": str(v), "by": agent, "ts": now_iso()}
                        notes.append(f"{agent} set kv `{key}`")

            # 3. Spawn worker-added helpers
            for idx, h in enumerate(data.get("add_helpers") or [], 1):
                if not isinstance(h, dict):
                    continue
                h_brief = str(h.get("brief") or "").strip()
                if not h_brief:
                    continue
                raw_hname = re.sub(r"[^a-z0-9_-]", "-", str(h.get("name") or "").lower()).strip("-")
                hname = raw_hname[:24] if raw_hname else f"{agent[:16]}-h{idx}"
                if not NAME_RE.match(hname) or hname in state["roster"] or hname in state["groups"] or hname in RESERVED_NAMES:
                    suffix = 1
                    base = hname[:18] if NAME_RE.match(hname[:18]) else f"{agent[:14]}-h"
                    while (
                        f"{base}-{suffix}" in state["roster"]
                        or f"{base}-{suffix}" in state["groups"]
                        or not NAME_RE.match(f"{base}-{suffix}")
                    ):
                        suffix += 1
                    hname = f"{base}-{suffix}"
                h_channels = [str(c).strip().lstrip("#") for c in (h.get("channels") or []) if str(c).strip()]
                if not h_channels and w:
                    h_channels = [c for c in w.get("channels", ["main"]) if c != "main"]
                h_ws = str(h.get("workspace") or "inherit")
                if h_ws not in VALID_WORKSPACES:
                    h_ws = "inherit"
                h_fork = str(h.get("fork") or "").strip()
                h_model = str(h.get("model") or (w.get("model", "") if w else "")).strip()
                h_reasoning = str(h.get("reasoning") or (w.get("reasoning", "") if w else "")).strip()
                h_deps = [str(d).strip() for d in (h.get("depends_on") or []) if str(d).strip()]
                h_acl = h.get("allow_mentions")
                add_single_worker(
                    run_dir, state, hname, h_brief, h_channels, h_ws, h_fork, agent, True,
                    model=h_model, reasoning=h_reasoning, depends_on=h_deps, allow_mentions=h_acl,
                )
                notes.append(f"{agent} added helper `{hname}` (model={h_model or 'default'})")

            # 4. Kill worker-owned helpers (P0.4 enforces unlanded git guard unless force: true!)
            for k in data.get("kill_helpers") or []:
                kname = str(k.get("name") if isinstance(k, dict) else k).strip()
                kreason = str(k.get("reason") if isinstance(k, dict) else "Done by parent")
                kforce = bool(k.get("force", False)) if isinstance(k, dict) else False
                hw = state["roster"].get(kname)
                if hw and hw.get("parent") == agent and hw["state"] != "killed":
                    unlanded, ch = has_unlanded_changes(hw)
                    if unlanded and not kforce:
                        notes.append(
                            f"BLOCKED {agent} kill_helper `{kname}`: unlanded git changes "
                            f"(dirty={ch['dirty']}, commits={ch['commits_ahead']}); land first or set force:true."
                        )
                        append_audit(run_dir, "kill_helper_blocked", agent, {"helper": kname, "dirty": ch["dirty"], "commits": ch["commits_ahead"]})
                        continue
                    cleanup_workspace(hw, state=state)
                    hw["state"] = "killed"
                    hw["killed_reason"] = kreason
                    notes.append(f"{agent} killed helper `{kname}`{' (forced)' if kforce else ''}")
                    append_audit(run_dir, "kill_helper", agent, {"helper": kname, "force": kforce, "reason": kreason})

            # 5. Post worker message to board (enforce executable [done] postconditions & evidence/citation gate!)
            text = str(data.get("text") or "").strip()
            ch = str(data.get("channel") or (w["default_channel"] if w else "main")).strip().lstrip("#")
            steps_list = [str(s).strip() for s in (data.get("steps") or []) if str(s).strip()]
            raw_evidence = data.get("evidence") or []
            if isinstance(raw_evidence, str):
                raw_evidence = [raw_evidence]
            evidence_list = [str(e).strip() for e in raw_evidence if str(e).strip()]
            postcond_failed = False

            if text and w and is_done_message(text):
                # 5a. Evidence / anti-hallucination gate
                ev_mode = w.get("require_evidence", "off")
                ev_ok, clean_ev, ev_msg = validate_evidence_gate(ev_mode, text, evidence_list)
                if not ev_ok:
                    postcond_failed = True
                    old_r, new_r = escalate_reasoning(state, w)
                    esc = f" (reasoning escalated {old_r}->{new_r})" if new_r != old_r else ""
                    w["last_error_context"] = f"Anti-hallucination evidence gate failed: {ev_msg}{esc}"
                    w["pending_retry"] = {"turn": int(job.get("turn", w.get("turns_run", 1))), "attempt": int(job.get("attempt", 1)) + 1}
                    w["last_read_seq"] = int(job.get("prev_last_read_seq", 0))
                    record_failure_signature(state, agent, f"evidence_gate:{ev_msg[:80]}")
                    post_to_board(
                        run_dir,
                        state,
                        "coordinator",
                        f"@{agent} [evidence-gate-failed] {ev_msg}{esc}. Provide real verified citations/evidence and re-submit.",
                        channel=ch if ch in state["channels"] and not state["channels"][ch].get("archived") else "main",
                        _internal_alert=True,
                    )
                    notes.append(f"EVIDENCE GATE FAILED for {agent}: {ev_msg}{esc}")
                    append_audit(run_dir, "evidence_gate_failed", agent, {"job_id": job_id, "mode": ev_mode, "reason": ev_msg[:200], "reasoning": new_r})
                elif w.get("expect_files") or w.get("check_cmd"):
                    # 5b. Executable file & command postconditions
                    pc_ok, pc_msg = run_done_postconditions(w)
                    if not pc_ok:
                        postcond_failed = True
                        old_r, new_r = escalate_reasoning(state, w)
                        esc = f" (reasoning escalated {old_r}->{new_r})" if new_r != old_r else ""
                        w["last_error_context"] = f"Executable [done] postcondition failed: {pc_msg}{esc}"
                        w["pending_retry"] = {"turn": int(job.get("turn", w.get("turns_run", 1))), "attempt": int(job.get("attempt", 1)) + 1}
                        w["last_read_seq"] = int(job.get("prev_last_read_seq", 0))
                        record_failure_signature(state, agent, f"postcondition:{pc_msg[:80]}")
                        post_to_board(
                            run_dir,
                            state,
                            "coordinator",
                            f"@{agent} [postcondition-failed] {pc_msg}{esc}. Fix and re-submit.",
                            channel=ch if ch in state["channels"] and not state["channels"][ch].get("archived") else "main",
                            _internal_alert=True,
                        )
                        notes.append(f"POSTCONDITION FAILED for {agent}: {pc_msg}{esc}")
                        append_audit(run_dir, "postcondition_failed", agent, {"job_id": job_id, "reason": pc_msg[:200], "reasoning": new_r})

            posted_seq = 0
            if text and not postcond_failed:
                if ch not in state["channels"] or state["channels"][ch].get("archived"):
                    ch = "main"
                text = re.sub(r"(?<![a-zA-Z0-9._-])@#main\b", "@all", text)
                entry = post_to_board(run_dir, state, agent, text, channel=ch)
                posted_seq = entry["seq"]
                if w:
                    w["last_error_context"] = ""
                notes.append(f"#{entry['seq']} [#{ch}] {agent}{' [done]' if entry['is_done'] else ''}")

            if w:
                ws_ch = inspect_workspace_changes(w)
                w.setdefault("activity_log", []).append({
                    "ts": now_iso(),
                    "job_id": job_id,
                    "turn": int(job.get("turn", 1)),
                    "attempt": int(job.get("attempt", 1)),
                    "seq": posted_seq,
                    "status": "rejected" if postcond_failed else "ok",
                    "steps": steps_list[:20],
                    "evidence": evidence_list[:20],
                    "changed_files": ws_ch.get("status_short", ""),
                    "summary": text[:240],
                })

            if w and w["state"] != "killed":
                w["state"] = "waiting"
                w["active_lease_id"] = ""
            job["status"] = "collected"
            job["collected_at"] = now_iso()
            if w and w.get("git_path") and Path(w["git_path"]).exists():
                job["reviewed_commit"] = get_git_head(Path(w["git_path"]))
            collected += 1

        save_state(run_dir, state)
        if collected or stale_ignored:
            append_audit(run_dir, "collect", "coordinator", {"collected": collected, "stale_ignored": stale_ignored, "invalid": invalid})
        pending = get_pending_wakeups(state)
        mon_tag, mon_msg = run_monitor_diagnosis(state)

    print(f"Collected: {collected} | Still awaiting: {awaiting} | Invalid JSON: {invalid} | Stale ignored: {stale_ignored}")
    for n in notes:
        print(f"  - {n}")
    if pending:
        print(f"Pending wakeups ({len(pending)}): {', '.join(w['name'] for w, _ in pending)} -> run `prompts`")
    else:
        print(f"Monitor ({mon_tag}): {mon_msg}")


def cmd_monitor(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    with state_lock(run_dir):
        state = load_state(run_dir)
        tag, msg = run_monitor_diagnosis(state, stale_minutes=args.stale_minutes, record_alert=True)
        if args.post and tag == "STALL":
            post_to_board(run_dir, state, "coordinator", msg, channel="main", _internal_alert=True)
        save_state(run_dir, state)
    print(f"MONITOR {tag}: {msg}")


def cmd_audit(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    if args.verify:
        ok, count, msg = verify_audit_ledger(run_dir)
        if not ok:
            die(msg)
        print(msg)
        return
    audit_path = run_dir / AUDIT_FILE_NAME
    if not audit_path.exists():
        print("No audit.jsonl entries yet.")
        return
    lines = [ln for ln in audit_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if args.tail > 0:
        lines = lines[-args.tail :]
    for ln in lines:
        try:
            e = json.loads(ln)
            print(f"#{e['seq']} {e['ts']} [{e['event']}] {e['actor']} {json.dumps(e['detail'], ensure_ascii=False)} (hash={e['hash'][:12]})")
        except json.JSONDecodeError:
            print(f"[CORRUPT] {ln}")


def cmd_next(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    if state.get("done_posted"):
        print("NEXT: DONE -> Coordinator posted [done]. Report final result to the user.")
        return
    dispatched = [j for j in state["jobs"].values() if j["status"] == "dispatched"]
    ready_files = [j for j in dispatched if Path(j["post_out"]).exists()]
    if ready_files:
        print(f"NEXT: COLLECT -> {len(ready_files)}/{len(dispatched)} worker output(s) ready. Run `collect`.")
        return
    if dispatched:
        stale = get_stale_jobs(state)
        if stale:
            print(f"NEXT: RECOVER -> {len(stale)}/{len(dispatched)} working job(s) timed out. Run `recover --stale`.")
        else:
            print(f"NEXT: WAIT -> {len(dispatched)} worker(s) working. Run `check` or wait for Gemini Tasks wave.")
        return
    pending = get_pending_wakeups(state)
    if pending:
        print(f"NEXT: DISPATCH -> {len(pending)} worker(s) to wake ({', '.join(w['name'] for w, _ in pending[:10])}). Run `prompts`.")
        return
    tag, msg = run_monitor_diagnosis(state)
    print(f"NEXT: {tag} -> {msg}")


def cmd_plan(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    plan_path = run_dir / "plan.json"
    if args.show:
        if not plan_path.exists():
            print("No plan.json written yet.")
            return
        print(plan_path.read_text(encoding="utf-8"))
        return

    with state_lock(run_dir):
        plan: dict[str, Any] = {}
        if plan_path.exists():
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        if args.goal_title or args.goal_line:
            goal = plan.get("goal", {})
            if args.goal_title:
                goal["title"] = args.goal_title
            if args.goal_line:
                goal["line"] = args.goal_line
            plan["goal"] = goal
        if args.tasks_json:
            plan["tasks"] = json.loads(args.tasks_json)
        if args.threads_json:
            plan["threads"] = json.loads(args.threads_json)
        plan_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved {plan_path}")


def cmd_skills(args: argparse.Namespace) -> None:
    """List built-in and external SKILL.md files available for --skills mounting."""
    state: dict[str, Any] | None = None
    try:
        rd = get_run_dir(args.run)
        state = load_state(rd)
    except SystemExit:
        state = None
    catalog = discover_skills(state, extra_dir=args.skills_dir or "")
    if not catalog:
        print("No skills found.")
        return
    print(f"Available specialist skills ({len(catalog)}):")
    for sname, (spath, origin) in sorted(catalog.items()):
        print(f"  - {sname:<20} [{origin:<10}] {spath}")


def cmd_claim(args: argparse.Namespace) -> None:
    """Attach or update hard file-ownership paths (--owns) for a live worker."""
    run_dir = get_run_dir(args.run)
    owns = [normalize_rel_path(o) for o in args.owns.split(",") if normalize_rel_path(o)]
    if not owns:
        die("--owns requires at least one path or directory prefix.")
    with state_lock(run_dir):
        state = load_state(run_dir)
        w = state["roster"].get(args.name)
        if not w or w["state"] == "killed":
            die(f"Live worker '{args.name}' not found.")
        conflicts = check_ownership_conflicts(state, args.name, owns)
        if conflicts:
            die("File ownership conflict: " + "; ".join(conflicts))
        if args.replace:
            w["owns"] = owns
        else:
            existing = w.setdefault("owns", [])
            for p in owns:
                if p not in existing:
                    existing.append(p)
        save_state(run_dir, state)
        append_audit(run_dir, "claim", args.name, {"owns": w["owns"]})
    print(f"Worker '{args.name}' now owns: {', '.join(w['owns'])}")


def cmd_preset(args: argparse.Namespace) -> None:
    """List or apply built-in 1-command swarm presets (refactor, security-audit, fullstack, deep-research, docs)."""
    if args.op == "list":
        print("Built-in swarm-in-gemini presets:")
        for pname, spec in BUILTIN_PRESETS.items():
            print(f"  - {pname:<16} | {spec['description']}")
        return

    pname = (args.name or "").strip().lower()
    if pname not in BUILTIN_PRESETS:
        die(f"Unknown preset '{pname}'. Choose from: {', '.join(BUILTIN_PRESETS.keys())}")
    spec = BUILTIN_PRESETS[pname]
    goal_suffix = f"\n\nGoal context: {args.goal.strip()}" if args.goal else ""
    run_dir = get_run_dir(args.run)

    with state_lock(run_dir):
        state = load_state(run_dir)
        created_channels: list[str] = []
        for ch in spec.get("channels", []):
            cname = ch["name"]
            if cname not in state["channels"]:
                is_blind = bool(ch.get("blind", False))
                state["channels"][cname] = {
                    "topic": ch.get("topic", ""),
                    "creator": "coordinator",
                    "archived": False,
                    "blind": is_blind,
                    "revealed": not is_blind,
                    "created_at": now_iso(),
                }
                created_channels.append(f"#{cname}{'[blind]' if is_blind else ''}")

        all_created: list[str] = []
        for item in spec["workers"]:
            created = _spawn_workers_spec(
                run_dir,
                state,
                name=item["name"],
                brief=item["brief"] + goal_suffix,
                channels=item.get("channels", []),
                workspace=item.get("workspace", "inherit"),
                fork_from="",
                actor="coordinator",
                mentions_only=True,
                model=item.get("model", ""),
                reasoning=item.get("reasoning", ""),
                priority=item.get("priority", "normal"),
                depends_on=item.get("depends_on", []),
                skills=item.get("skills", []),
                require_evidence=item.get("require_evidence", ""),
                n=int(item.get("n", 1)),
                tasks=item.get("tasks"),
            )
            all_created.extend(created)
        save_state(run_dir, state)
        append_audit(run_dir, "preset_apply", "coordinator", {"preset": pname, "channels": created_channels, "workers": all_created})
    print(f"Applied preset '{pname}': channels={created_channels or '(existing)'} | workers={all_created}")


def _render_html_dashboard(run_dir: Path, state: dict[str, Any], plan: dict[str, Any]) -> str:
    """Render zero-dependency standalone dark-mode OVERVIEW.html with clickable Subagent Inspector Drawer & auto-refresh."""
    goal = plan.get("goal", {})
    g_title = goal.get("title") or state["title"]
    g_line = goal.get("line") or "Active multi-agent swarm."
    audit_ok, audit_cnt, audit_msg = verify_audit_ledger(run_dir)
    tag, _ = run_monitor_diagnosis(state)

    nodes = list(state["roster"].values())
    node_pos: dict[str, tuple[int, int]] = {}
    layers: dict[int, list[dict[str, Any]]] = {}
    for w in nodes:
        depth = 0 if not (w.get("depends_on") or []) else 1
        for dep in w.get("depends_on") or []:
            if dep in state["roster"] and (state["roster"][dep].get("depends_on") or []):
                depth = 2
        layers.setdefault(depth, []).append(w)

    svg_parts: list[str] = []
    max_y = 90
    for depth in sorted(layers.keys()):
        col = layers[depth]
        x = 30 + depth * 260
        for idx, w in enumerate(col):
            y = 24 + idx * 78
            node_pos[w["name"]] = (x, y)
            max_y = max(max_y, y + 72)

    for w in nodes:
        tx, ty = node_pos[w["name"]]
        for dep in w.get("depends_on") or []:
            dep_targets = state["groups"].get(dep, [dep])
            for dt_name in dep_targets:
                if dt_name in node_pos:
                    sx, sy = node_pos[dt_name]
                    svg_parts.append(
                        f'<line x1="{sx + 180}" y1="{sy + 26}" x2="{tx}" y2="{ty + 26}" '
                        f'stroke="#38bdf8" stroke-width="1.8" stroke-opacity="0.65" />'
                    )

    state_colors = {"working": "#38bdf8", "waiting": "#a78bfa", "stopped": "#fbbf24", "killed": "#64748b"}
    inspector_data: dict[str, Any] = {}
    worker_cards: list[str] = []

    for w in nodes:
        name = w["name"]
        x, y = node_pos[name]
        stroke = "#22c55e" if w.get("done") else state_colors.get(w["state"], "#94a3b8")
        badge = "DONE" if w.get("done") else w["state"].upper()
        js_name = json.dumps(name)
        svg_parts.append(
            f'<g style="cursor:pointer" onclick=\'openInspector({js_name})\'>'
            f'<rect x="{x}" y="{y}" width="180" height="52" rx="10" fill="#111827" stroke="{stroke}" stroke-width="2" />'
            f'<text x="{x + 12}" y="{y + 22}" fill="#f8fafc" font-size="13" font-weight="600">{html_lib.escape(name)}</text>'
            f'<text x="{x + 12}" y="{y + 40}" fill="#94a3b8" font-size="11">{html_lib.escape(badge)} · {html_lib.escape(resolve_reasoning(state, w))}</text></g>'
        )

        owns_str = ", ".join(w.get("owns") or []) or "unrestricted"
        skills_str = ", ".join(w.get("skills") or []) or "none"
        deps_str = ", ".join(w.get("depends_on") or []) or "none"
        status_cls = "done" if w.get("done") else w["state"]
        worker_cards.append(
            f'<div class="card clickable" onclick=\'openInspector({js_name})\'><div class="row"><strong>{html_lib.escape(name)}</strong>'
            f'<span class="pill {status_cls}">{html_lib.escape("DONE" if w.get("done") else w["state"])}</span></div>'
            f'<div class="meta">model: {html_lib.escape(w.get("model","default"))} · reasoning: {html_lib.escape(resolve_reasoning(state, w))} · evidence: {html_lib.escape(w.get("require_evidence","off"))}</div>'
            f'<div class="meta">skills: <code>{html_lib.escape(skills_str)}</code> · owns: <code>{html_lib.escape(owns_str)}</code></div>'
            f'<div class="meta">deps: {html_lib.escape(deps_str)} · <em>Click to inspect activity</em></div></div>'
        )

        ws_ch = inspect_workspace_changes(w)
        related_posts = [
            {"seq": p["seq"], "channel": p["channel"], "from": p["from"], "ts": p["ts"], "text": p["text"]}
            for p in state["board"]
            if p["from"] == name or name in p.get("direct_mentions", [])
        ][-25:]
        inspector_data[name] = {
            "name": name,
            "state": "done" if w.get("done") else w["state"],
            "model": w.get("model", "default"),
            "reasoning": resolve_reasoning(state, w),
            "lease_id": w.get("active_lease_id") or "-",
            "workspace": f"{w.get('workspace_type','inherit')} ({w.get('working_dir','')})",
            "skills": w.get("skills") or [],
            "owns": w.get("owns") or [],
            "require_evidence": w.get("require_evidence", "off"),
            "depends_on": w.get("depends_on") or [],
            "brief": w.get("brief", ""),
            "landed_commit": w.get("landed_commit", ""),
            "git_status": ws_ch.get("status_short", ""),
            "git_log": ws_ch.get("log_short", ""),
            "activity_log": w.get("activity_log") or [],
            "posts": related_posts,
        }

    svg_w = max(560, (max(layers.keys()) + 1) * 260 + 40) if layers else 560
    dag_svg = f'<svg width="100%" viewBox="0 0 {svg_w} {max_y}" xmlns="http://www.w3.org/2000/svg">{"".join(svg_parts)}</svg>'

    board_rows = []
    for p in reversed(state["board"][-100:]):
        board_rows.append(
            f'<div class="post" data-ch="{html_lib.escape(p["channel"])}" data-text="{html_lib.escape((p["from"] + " " + p["text"]).lower())}">'
            f'<span class="seq">#{p["seq"]}</span> <span class="ch">#{html_lib.escape(p["channel"])}</span> '
            f'<strong>{html_lib.escape(p["from"])}</strong>: <span>{html_lib.escape(p["text"])}</span></div>'
        )

    kv_items = "".join(
        f'<li><code>{html_lib.escape(k)}</code>: {html_lib.escape(str(v["value"]))} <em>(by {html_lib.escape(v["by"])})</em></li>'
        for k, v in sorted(state["kv"].items())
    ) or "<li>(empty)</li>"

    shot_items = "".join(
        f'<li><code>#{s["seq"]}</code> ({html_lib.escape(s["agent"])}): <code>{html_lib.escape(s["path"])}</code> — {html_lib.escape(s["caption"] or "")}</li>'
        for s in state["screenshots"]
    ) or "<li>(no screenshots yet)</li>"

    audit_cls = "done" if audit_ok else "error"
    audit_label = f"SHA-256 VERIFIED ({audit_cnt})" if audit_ok else f"AUDIT TAMPERED: {audit_msg}"
    safe_json = json.dumps(inspector_data, ensure_ascii=False).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>swarm-in-gemini — {html_lib.escape(g_title)}</title>
<style>
body{{margin:0;background:#070b14;color:#e2e8f0;font-family:ui-sans-serif,system-ui,-apple-system,sans-serif;line-height:1.5;padding:24px}}
.wrap{{max-width:1120px;margin:0 auto}}
.topbar{{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}}
h1{{margin:0 0 4px;font-size:24px;color:#f8fafc}} .sub{{color:#94a3b8;margin:0 0 18px}}
.badges{{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:20px}}
.pill{{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;background:#1e293b;color:#cbd5e1}}
.pill.done{{background:#052e16;color:#4ade80}} .pill.working{{background:#0c4a6e;color:#38bdf8}}
.pill.waiting{{background:#2e1065;color:#c4b5fd}} .pill.error{{background:#450a0a;color:#f87171}}
.btn{{background:#1e293b;color:#e2e8f0;border:1px solid #334155;border-radius:8px;padding:6px 12px;font-size:12px;cursor:pointer}}
.btn.active{{background:#0c4a6e;border-color:#38bdf8;color:#7dd3fc}}
.panel{{background:#0f172a;border:1px solid #1e293b;border-radius:12px;padding:16px;margin-bottom:18px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px}}
.card{{background:#111827;border:1px solid #1f2937;border-radius:10px;padding:12px;transition:border-color .15s,transform .15s}}
.card.clickable{{cursor:pointer}} .card.clickable:hover{{border-color:#38bdf8;transform:translateY(-1px)}}
.row{{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px}}
.meta{{font-size:12px;color:#94a3b8;margin-top:2px}} code{{background:#1e293b;padding:1px 5px;border-radius:4px;color:#7dd3fc}}
input{{background:#111827;border:1px solid #334155;color:#f8fafc;border-radius:8px;padding:7px 11px;width:280px;margin-bottom:10px}}
.post{{padding:8px 0;border-bottom:1px solid #1e293b;font-size:13px}} .seq{{color:#38bdf8;font-weight:700}} .ch{{color:#a78bfa}}
.drawer-bg{{position:fixed;inset:0;background:rgba(2,6,23,.7);display:none;z-index:40}}
.drawer{{position:fixed;top:0;right:0;bottom:0;width:min(540px,94vw);background:#0b1220;border-left:1px solid #1e293b;padding:20px;overflow-y:auto;display:none;z-index:50}}
.drawer.open,.drawer-bg.open{{display:block}}
.sec{{margin-top:16px;padding-top:12px;border-top:1px solid #1e293b}} .sec h3{{margin:0 0 8px;font-size:14px;color:#7dd3fc}}
pre{{background:#070b14;border:1px solid #1e293b;border-radius:8px;padding:10px;overflow-x:auto;font-size:12px;white-space:pre-wrap}}
</style></head><body><div class="wrap">
<div class="topbar"><div><h1>{html_lib.escape(g_title)}</h1><p class="sub">{html_lib.escape(g_line)}</p></div>
<button id="arBtn" class="btn" onclick="toggleRefresh()">Auto-Refresh (5s): OFF</button></div>
<div class="badges">
  <span class="pill">run: {html_lib.escape(state["run_id"])}</span>
  <span class="pill">v{html_lib.escape(state.get("version", VERSION))}</span>
  <span class="pill">waves: {state.get("wave_counter", 0)}</span>
  <span class="pill">posts: #{len(state["board"])}</span>
  <span class="pill {audit_cls}">{html_lib.escape(audit_label)}</span>
  <span class="pill">{html_lib.escape("DONE" if state.get("done_posted") else tag)}</span>
</div>
<div class="panel"><h2>DAG & Roster Graph (Click any subagent to inspect)</h2>{dag_svg}</div>
<div class="panel"><h2>Workers ({len(state["roster"])})</h2><div class="grid">{"".join(worker_cards)}</div></div>
<div class="panel"><h2>Shared Blackboard (KV) & Screenshots</h2><ul>{kv_items}</ul><h3>Screenshot Timeline</h3><ul>{shot_items}</ul></div>
<div class="panel"><h2>Message Board</h2><input id="q" placeholder="Filter by worker, channel, or text..." oninput="flt()"><div id="posts">{"".join(board_rows)}</div></div>
</div>
<div id="drawerBg" class="drawer-bg" onclick="closeInspector()"></div>
<aside id="inspectorDrawer" class="drawer" aria-label="Subagent Inspector"><div class="row"><h2 id="insTitle" style="margin:0">Subagent</h2><button class="btn" onclick="closeInspector()">Close</button></div><div id="insBody"></div></aside>
<script id="swarm-data" type="application/json">{safe_json}</script>
<script>
const SWARM_DATA=JSON.parse(document.getElementById('swarm-data').textContent);
function esc(s){{return String(s||'').replace(/[&<>\"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}}[c]));}}
function flt(){{var q=document.getElementById('q').value.toLowerCase();document.querySelectorAll('.post').forEach(function(el){{el.style.display=(!q||el.dataset.text.includes(q)||el.dataset.ch.includes(q))?'block':'none';}});}}
function openInspector(name){{
  const w=SWARM_DATA[name]; if(!w)return;
  document.getElementById('insTitle').textContent=w.name;
  let h='<div class="badges"><span class="pill '+esc(w.state)+'">'+esc(w.state.toUpperCase())+'</span><span class="pill">model: '+esc(w.model)+'</span><span class="pill">reasoning: '+esc(w.reasoning)+'</span><span class="pill">evidence: '+esc(w.require_evidence)+'</span></div>';
  h+='<div class="meta">Lease: <code>'+esc(w.lease_id)+'</code> · Workspace: <code>'+esc(w.workspace)+'</code></div>';
  h+='<div class="meta">Skills: <code>'+esc((w.skills||[]).join(', ')||'none')+'</code> · Owns: <code>'+esc((w.owns||[]).join(', ')||'unrestricted')+'</code></div>';
  h+='<div class="sec"><h3>Original Brief</h3><pre>'+esc(w.brief)+'</pre></div>';
  if(w.git_status||w.git_log){{h+='<div class="sec"><h3>Workspace Changes</h3><pre>'+esc((w.git_log?w.git_log+'\\n':'')+(w.git_status||''))+'</pre></div>';}}
  h+='<div class="sec"><h3>Activity Log & Evidence ('+(w.activity_log||[]).length+')</h3>';
  if(!(w.activity_log||[]).length){{h+='<div class="meta">No recorded turns yet.</div>';}}else{{
    w.activity_log.slice().reverse().forEach(function(a){{
      h+='<div class="card" style="margin-bottom:8px"><div class="row"><strong>'+esc(a.job_id)+' (#'+esc(a.seq||'-')+')</strong><span class="pill '+(a.status==='ok'?'done':'error')+'">'+esc(a.status)+'</span></div>';
      if(a.steps&&a.steps.length){{h+='<div class="meta"><strong>Steps:</strong><ul>'+a.steps.map(s=>'<li>'+esc(s)+'</li>').join('')+'</ul></div>';}}
      if(a.evidence&&a.evidence.length){{h+='<div class="meta"><strong>Evidence:</strong><ul>'+a.evidence.map(e=>'<li><code>'+esc(e)+'</code></li>').join('')+'</ul></div>';}}
      h+='<div class="meta">'+esc(a.summary)+'</div></div>';
    }});
  }}
  h+='</div><div class="sec"><h3>Board Posts ('+(w.posts||[]).length+')</h3>';
  (w.posts||[]).slice().reverse().forEach(function(p){{h+='<div class="post"><span class="seq">#'+esc(p.seq)+'</span> <span class="ch">#'+esc(p.channel)+'</span> <strong>'+esc(p.from)+'</strong>: '+esc(p.text)+'</div>';}});
  h+='</div>';
  document.getElementById('insBody').innerHTML=h;
  document.getElementById('drawerBg').classList.add('open');
  document.getElementById('inspectorDrawer').classList.add('open');
}}
function closeInspector(){{document.getElementById('drawerBg').classList.remove('open');document.getElementById('inspectorDrawer').classList.remove('open');}}
let arTimer=null;
function toggleRefresh(){{
  const b=document.getElementById('arBtn');
  if(arTimer){{clearInterval(arTimer);arTimer=null;b.textContent='Auto-Refresh (5s): OFF';b.classList.remove('active');}}
  else{{arTimer=setInterval(()=>location.reload(),5000);b.textContent='Auto-Refresh (5s): ON';b.classList.add('active');}}
}}
</script></body></html>
"""


def cmd_dashboard(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    plan_path = run_dir / "plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8")) if plan_path.exists() else {}

    goal = plan.get("goal", {})
    g_title = goal.get("title") or state["title"]
    g_line = goal.get("line") or "Active multi-agent swarm."

    live = [w for w in state["roster"].values() if w["state"] != "killed"]
    done_cnt = sum(1 for w in live if w.get("done"))
    working_cnt = sum(1 for w in live if w["state"] == "working")
    tag, mon_msg = run_monitor_diagnosis(state)

    lines = [
        f"# Swarm Overview — {g_title}",
        f"> {g_line}",
        "",
        f"- **Run ID**: `{state['run_id']}` | **Version**: `v{state.get('version', VERSION)}` | **Posts**: `#{len(state['board'])}` | **Waves**: `{state.get('wave_counter', 0)}`",
        f"- **Live Workers**: `{len(live)}` (`{working_cnt}` working, `{done_cnt}` done) | **Killed**: `{len(state['roster']) - len(live)}`",
        f"- **Status**: `{'DONE' if state.get('done_posted') else tag}` — {state.get('done_summary') or mon_msg}",
        "",
    ]

    threads = plan.get("threads") or []
    tasks_map = plan.get("tasks") or {}
    if threads:
        lines.append("## Outcome Threads")
        for th in threads:
            members = th.get("tasks") or []
            m_done = sum(
                1
                for m in members
                if state["roster"].get(m, {}).get("done") or state["roster"].get(m, {}).get("state") == "killed"
            )
            lines.append(f"### {th.get('title', th.get('id', 'Thread'))} (`{m_done}/{len(members)}` complete)")
            if th.get("goal"):
                lines.append(f"_{th['goal']}_")
            for m in members:
                w = state["roster"].get(m)
                if not w:
                    lines.append(f"- `{m}`: (not yet added)")
                else:
                    desc = f" — {tasks_map[m]}" if m in tasks_map else ""
                    unmet = unsatisfied_dependencies(state, w)
                    blk = f" [blocked: {', '.join(unmet)}]" if unmet else ""
                    dn = " [DONE]" if w.get("done") else ""
                    lines.append(f"- `{m}` (`{w['state']}`, `{w.get('model','default')}`){dn}{blk}{desc}")
            lines.append("")

    if state["pins"]:
        lines.append("## Pinned Decisions")
        for p in state["pins"]:
            ref = f" (#{p['seq']})" if p.get("seq") else ""
            lines.append(f"- **[{p['id']}] {p['title']}**{ref}: {p['text']}")
        lines.append("")

    if state["kv"]:
        lines.append("## Shared Blackboard (KV)")
        for k, v in sorted(state["kv"].items()):
            lines.append(f"- `{k}`: {v['value']} _(by `{v['by']}`)_")
        lines.append("")

    if state["screenshots"]:
        lines.append("## Screenshot Timeline")
        for s in state["screenshots"]:
            lines.append(f"- `#{s['seq']}` (`{s['agent']}`): `{s['path']}` — {s['caption'] or '(no caption)'}")
        lines.append("")

    out_text = "\n".join(lines).strip() + "\n"
    overview_path = run_dir / "OVERVIEW.md"
    overview_path.write_text(out_text, encoding="utf-8")
    print(out_text)
    print(f"[Saved live overview to {overview_path}]")
    if args.html:
        html_path = run_dir / "OVERVIEW.html"
        html_path.write_text(_render_html_dashboard(run_dir, state, plan), encoding="utf-8")
        print(f"[Saved interactive HTML Swarm Pane to {html_path}]")


def cmd_summary(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    tag, mon_msg = run_monitor_diagnosis(state)

    unlanded: list[str] = []
    for name, w in state["roster"].items():
        if w["state"] != "killed":
            is_un, ch = has_unlanded_changes(w)
            if is_un:
                unlanded.append(f"{name} (commits={ch['commits_ahead']}, dirty={ch['dirty']})")

    lines = [
        f"# Swarm Summary — {state['title']} ({state['run_id']})",
        f"Generated: {now_iso()}",
        "",
        "## State",
        f"- Done posted: `{state.get('done_posted', False)}` {state.get('done_summary', '')}",
        f"- Monitor: `{tag}` — {mon_msg}",
        f"- Coordinator last_read_seq: `#{state['coordinator'].get('last_read_seq', 0)}` / `#{len(state['board'])}`",
        f"- Unlanded git workspaces: {', '.join(unlanded) or '(none)'}",
        "",
        "## Pinned Decisions",
    ]
    if state["pins"]:
        for p in state["pins"]:
            lines.append(f"- [{p['id']}] {p['title']}: {p['text']}")
    else:
        lines.append("- (none)")

    lines.append("\n## Worker Final Posts")
    for name, w in state["roster"].items():
        lseq = int(w.get("last_post_seq", 0))
        post = next((b for b in state["board"] if b["seq"] == lseq), None)
        snippet = post["text"].replace("\n", " ")[:180] if post else "(no posts)"
        lines.append(f"- `{name}` [{w['state']}{', done' if w.get('done') else ''}]: #{lseq} {snippet}")

    lines.append("\n## Recent Board (last 10)")
    for p in state["board"][-10:]:
        lines.append(f"- #{p['seq']} [#{p['channel']}] `{p['from']}`: {p['text'].replace(chr(10), ' ')[:200]}")

    out_text = "\n".join(lines) + "\n"
    summary_path = run_dir / "SUMMARY.md"
    summary_path.write_text(out_text, encoding="utf-8")
    print(out_text)
    print(f"[Saved summary to {summary_path}]")


# ---------------- Argument Parser ----------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="swarm.py",
        description=f"swarm-in-gemini (v{VERSION}): Multi-agent swarm runtime for Gemini Skills and Gemini Tasks",
    )
    p.add_argument("--version", action="version", version=f"swarm-in-gemini {VERSION}")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("init", help="Initialize a swarm run")
    pi.add_argument("--title", default="Swarm")
    pi.add_argument("--wave", type=int, default=10)
    pi.add_argument("--max-turns", type=int, default=25)
    pi.add_argument("--stale-minutes", type=int, default=20)
    pi.add_argument("--default-model", default="default")
    pi.add_argument("--default-reasoning", default="auto", choices=VALID_REASONING)
    pi.add_argument("--default-evidence", default="off", choices=VALID_EVIDENCE_MODES)
    pi.add_argument("--skills-dir", default="", help="Optional external directory of Claude/Agent SKILL.md files")
    pi.add_argument("--max-pair-exchanges", type=int, default=8)
    pi.add_argument("--max-identical-failures", type=int, default=3)
    pi.add_argument("--max-total-turns", type=int, default=100)
    pi.add_argument("--max-waves", type=int, default=20)
    pi.add_argument("--task-file", default="")
    pi.add_argument("--run-id", default="")

    pt = sub.add_parser("title", help="Rename the swarm")
    pt.add_argument("--run", default=None)
    pt.add_argument("--title", required=True)

    pms = sub.add_parser("models", help="List, register, or discover models")
    pms.add_argument("--run", default=None)
    pms.add_argument("--all", action="store_true")
    pms.add_argument("--add", default="")
    pms.add_argument("--label", default="")
    pms.add_argument("--discover", action="store_true", help="Probe installed CLI for live models")

    pmo = sub.add_parser("model", help="Switch model (and optionally reasoning) for a worker, group, all, or coordinator")
    pmo.add_argument("--run", default=None)
    pmo.add_argument("--name", default="coordinator")
    pmo.add_argument("--model", required=True)
    pmo.add_argument("--reasoning", default="", choices=("",) + VALID_REASONING)
    pmo.add_argument("--reason", default="")
    pmo.add_argument("--by", default="coordinator")
    pmo.add_argument("--notify", action="store_true")

    prs = sub.add_parser("reasoning", help="Set reasoning level (auto|low|medium|high|xhigh)")
    prs.add_argument("--run", default=None)
    prs.add_argument("--name", default="all")
    prs.add_argument("--level", required=True, choices=VALID_REASONING)
    prs.add_argument("--reason", default="")
    prs.add_argument("--by", default="coordinator")
    prs.add_argument("--notify", action="store_true")

    pa = sub.add_parser("add", help="Add worker(s) or group to the swarm")
    pa.add_argument("--run", default=None)
    pa.add_argument("--name", required=True)
    pa.add_argument("--brief", required=True)
    pa.add_argument("--channels", default="")
    pa.add_argument("--n", type=int, default=1)
    pa.add_argument("--tasks", nargs="+", default=None)
    pa.add_argument("--workspace", default="inherit", choices=VALID_WORKSPACES)
    pa.add_argument("--fork", default="")
    pa.add_argument("--model", default="")
    pa.add_argument("--reasoning", default="", choices=("",) + VALID_REASONING)
    pa.add_argument("--priority", default="normal", choices=VALID_PRIORITIES)
    pa.add_argument("--depends-on", default="")
    pa.add_argument("--owns", default="", help="Comma-separated file/dir paths owned by this worker (enforced on add & land)")
    pa.add_argument("--skills", default="", help="Comma-separated specialist skill names or SKILL.md paths to mount on this worker")
    pa.add_argument("--require-evidence", default="", choices=("",) + VALID_EVIDENCE_MODES, help="Anti-hallucination evidence/citation gate mode")
    pa.add_argument("--expect-files", default="", help="Comma-separated files that must exist and be non-empty on [done]")
    pa.add_argument("--check-cmd", default="", help="Shell command that must exit 0 before [done] is accepted")
    pa.add_argument("--allow-mentions", default="", help="Comma-separated mention ACL (optional)")
    pa.add_argument("--by", default="coordinator")
    pa.add_argument("--all-posts", action="store_true")

    psk = sub.add_parser("skills", help="List built-in and external SKILL.md files available for --skills")
    psk.add_argument("op", choices=("list",))
    psk.add_argument("--run", default=None)
    psk.add_argument("--skills-dir", default="")

    pclm = sub.add_parser("claim", help="Claim hard file-ownership paths (--owns) for a worker")
    pclm.add_argument("--run", default=None)
    pclm.add_argument("--name", required=True)
    pclm.add_argument("--owns", required=True)
    pclm.add_argument("--replace", action="store_true")

    pprs = sub.add_parser("preset", help="List or apply built-in 1-command swarm presets")
    pprs.add_argument("op", choices=("list", "apply"))
    pprs.add_argument("--run", default=None)
    pprs.add_argument("--name", default="")
    pprs.add_argument("--goal", default="")

    pba = sub.add_parser("batch-add", help="Add channels and multiple workers in one atomic call")
    pba.add_argument("--run", default=None)
    pba.add_argument("--file", default="")
    pba.add_argument("--json", default="")

    pdf = sub.add_parser("diff", help="Inspect git diff for a share/branch worker")
    pdf.add_argument("--run", default=None)
    pdf.add_argument("--name", required=True)
    pdf.add_argument("--stat", action="store_true")

    pld = sub.add_parser("land", help="Land a share/branch worker with pre-land gates and virtual merge-tree dry-run")
    pld.add_argument("--run", default=None)
    pld.add_argument("--name", required=True)
    pld.add_argument("--strategy", default="merge", choices=("merge", "cherry-pick", "patch"))
    pld.add_argument("--dry-run", action="store_true")
    pld.add_argument("--no-autocommit", action="store_true")
    pld.add_argument("--verify-cmd", default="", help="Shell command that must exit 0 inside worker workspace")
    pld.add_argument("--verify-timeout", type=int, default=300)
    pld.add_argument("--check-ast", action="store_true", help="Run ast.parse() on all changed .py files")
    pld.add_argument("--no-check-conflicts", action="store_true", help="Disable conflict marker scan")
    pld.add_argument("--allow-empty", action="store_true", help="Allow landing empty diffs")
    pld.add_argument("--allow-sensitive", action="store_true", help="Override sensitive-path deny-list")
    pld.add_argument("--allow-out-of-scope", action="store_true", help="Override --owns scope-enforcement gate")

    plq = sub.add_parser("land-queue", help="Batch-land multiple workers with optional binary bisect")
    plq.add_argument("--run", default=None)
    plq.add_argument("--names", required=True, help="Comma-separated worker names")
    plq.add_argument("--verify-cmd", default="")
    plq.add_argument("--verify-timeout", type=int, default=300)
    plq.add_argument("--check-ast", action="store_true")
    plq.add_argument("--no-check-conflicts", action="store_true")
    plq.add_argument("--allow-empty", action="store_true")
    plq.add_argument("--allow-sensitive", action="store_true")
    plq.add_argument("--allow-out-of-scope", action="store_true")
    plq.add_argument("--bisect", action="store_true", help="Binary-bisect failing batches to isolate bad branches")
    plq.add_argument("--parallel-gates", action="store_true", help="Run AST and verify-cmd gates in parallel")

    pk = sub.add_parser("kill", help="Permanently kill a worker or group")
    pk.add_argument("--run", default=None)
    pk.add_argument("--name", required=True)
    pk.add_argument("--reason", default="")
    pk.add_argument("--by", default="coordinator")
    pk.add_argument("--force", action="store_true")
    pk.add_argument("--keep-branch", action="store_true")

    pst = sub.add_parser("stop", help="Mark workers as stopped (revived on next @mention)")
    pst.add_argument("--run", default=None)
    pst.add_argument("--name", default="all")

    ps = sub.add_parser("status", help="Show swarm status and member states")
    ps.add_argument("--run", default=None)

    pc = sub.add_parser("channel", help="Manage board channels (including blind-review channels)")
    pc.add_argument("op", choices=("create", "list", "subscribe", "unsubscribe", "archive", "reveal"))
    pc.add_argument("--run", default=None)
    pc.add_argument("--channel", default="")
    pc.add_argument("--topic", default="")
    pc.add_argument("--name", default="")
    pc.add_argument("--blind", action="store_true", help="Create as a blind-review channel until `channel reveal`")
    pc.add_argument("--by", default="coordinator")

    ppo = sub.add_parser("post", help="Post a message on the shared board")
    ppo.add_argument("--run", default=None)
    ppo.add_argument("--from", dest="sender", default="coordinator")
    ppo.add_argument("--to", default="")
    ppo.add_argument("--channel", default="")
    ppo.add_argument("--text", required=True)
    ppo.add_argument("--mentions-only", choices=("true", "false"), default=None)

    prd = sub.add_parser("read", help="Read board messages or member status")
    prd.add_argument("--run", default=None)
    prd.add_argument("--since", type=int, default=0)
    prd.add_argument("--limit", type=int, default=200)
    prd.add_argument("--tail", type=int, default=0)
    prd.add_argument("--seq", default="")
    prd.add_argument("--grep", default="")
    prd.add_argument("--channel", default="")
    prd.add_argument("--as", dest="as_member", default="coordinator")
    prd.add_argument("--status", action="store_true")
    prd.add_argument("--json", action="store_true")

    ppn = sub.add_parser("pin", help="Pin/list/remove key swarm decisions")
    ppn.add_argument("op", choices=("add", "list", "remove"))
    ppn.add_argument("--run", default=None)
    ppn.add_argument("--title", default="")
    ppn.add_argument("--text", default="")
    ppn.add_argument("--seq", type=int, default=0)
    ppn.add_argument("--id", type=int, default=0)
    ppn.add_argument("--by", default="coordinator")

    pkv = sub.add_parser("kv", help="Shared blackboard key-value store")
    pkv.add_argument("op", choices=("set", "get", "list", "delete"))
    pkv.add_argument("--run", default=None)
    pkv.add_argument("--key", default="")
    pkv.add_argument("--value", default="")
    pkv.add_argument("--by", default="coordinator")

    ppr = sub.add_parser("prompts", help="Generate next wave briefs with fenced lease_id")
    ppr.add_argument("--run", default=None)
    ppr.add_argument("--wave", type=int, default=None)
    ppr.add_argument("--agents", default="")
    ppr.add_argument("--all-waves", action="store_true")
    ppr.add_argument("--override-budget", action="store_true")

    pck = sub.add_parser("check", help="Check outputs & staleness for dispatched workers")
    pck.add_argument("--run", default=None)
    pck.add_argument("--stale-minutes", type=int, default=None)

    prc = sub.add_parser("recover", aliases=["retry"], help="Requeue stuck, missing, or invalid-JSON jobs with new attempt & lease_id")
    prc.add_argument("--run", default=None)
    prc.add_argument("--job", default="")
    prc.add_argument("--stale", action="store_true")
    prc.add_argument("--all-missing", action="store_true")
    prc.add_argument("--stale-minutes", type=int, default=None)
    prc.add_argument("--no-escalate", action="store_true", help="Do not auto-escalate reasoning level on recovery")

    pcl = sub.add_parser("collect", help="Ingest completed worker posts with fenced lease validation")
    pcl.add_argument("--run", default=None)

    pmn = sub.add_parser("monitor", help="Run stall monitor diagnostics")
    pmn.add_argument("--run", default=None)
    pmn.add_argument("--stale-minutes", type=int, default=None)
    pmn.add_argument("--post", action="store_true")

    pau = sub.add_parser("audit", help="Inspect or verify SHA-256 audit ledger")
    pau.add_argument("--run", default=None)
    pau.add_argument("--verify", action="store_true")
    pau.add_argument("--tail", type=int, default=20)

    pnx = sub.add_parser("next", help="Determine next swarm step")
    pnx.add_argument("--run", default=None)

    ppl = sub.add_parser("plan", help="Write or view .swarm/<run>/plan.json")
    ppl.add_argument("--run", default=None)
    ppl.add_argument("--show", action="store_true")
    ppl.add_argument("--goal-title", default="")
    ppl.add_argument("--goal-line", default="")
    ppl.add_argument("--tasks-json", default="")
    ppl.add_argument("--threads-json", default="")

    pdb = sub.add_parser("dashboard", aliases=["overview"], help="Render live OVERVIEW.md (and optional OVERVIEW.html)")
    pdb.add_argument("--run", default=None)
    pdb.add_argument("--html", action="store_true", help="Also generate zero-dependency interactive OVERVIEW.html")

    psm = sub.add_parser("summary", help="Generate compaction-proof SUMMARY.md")
    psm.add_argument("--run", default=None)

    return p


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.cmd

    dispatch = {
        "init": cmd_init,
        "title": cmd_title,
        "models": cmd_models,
        "model": cmd_model,
        "reasoning": cmd_reasoning,
        "add": cmd_add,
        "skills": cmd_skills,
        "claim": cmd_claim,
        "preset": cmd_preset,
        "batch-add": cmd_batch_add,
        "diff": cmd_diff,
        "land": cmd_land,
        "land-queue": cmd_land_queue,
        "kill": cmd_kill,
        "stop": cmd_stop,
        "status": cmd_status,
        "channel": cmd_channel,
        "post": cmd_post,
        "read": cmd_read,
        "pin": cmd_pin,
        "kv": cmd_kv,
        "prompts": cmd_prompts,
        "check": cmd_check,
        "recover": cmd_recover,
        "retry": cmd_recover,
        "collect": cmd_collect,
        "monitor": cmd_monitor,
        "audit": cmd_audit,
        "next": cmd_next,
        "plan": cmd_plan,
        "dashboard": cmd_dashboard,
        "overview": cmd_dashboard,
        "summary": cmd_summary,
    }
    dispatch[cmd](args)


if __name__ == "__main__":
    main()
