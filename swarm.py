#!/usr/bin/env python3
"""
SwarminG (swarm.py v2.0)
Multi-agent Swarm runtime for Gemini Skills and Gemini Tasks.
Author: kaguya-iroha168-24
Repository: https://github.com/kaguya-iroha168-24/SwarminG
License: MIT

Features:
- Shared sequential message board (#1, #2, ...) with main + topic channels
- Exact addressing (@name, @prefix group, @#channel, @all, @coordinator) with
  email-safe regex and mentions_only / all-posts wake modes
- True wave-capped scheduler with DAG dependencies (--depends-on) & priorities
- Model pinning (--model), model registry (models), and hot-switch (model)
- Real git worktree (share) & local clone (branch) workspaces with diff,
  safe land (merge/cherry-pick/patch + dry-run), unmerged-work kill guard,
  and automatic branch cleanup
- Rich context forking (--fork <member|coordinator>)
- Shared blackboard KV (kv) and pinned decisions (pin)
- Fault tolerance: lenient JSON extraction, stale-job detection, recover/retry,
  stop/revive, and batch-add
- Live Overview dashboard (dashboard/overview) with outcome threads &
  auto-extracted screenshot timeline, plus compaction-proof summary
- Fixed & escalating stall monitor (monitor) with stuck-job timeout detection

Uses Python 3 standard library only (Python 3.9+, Linux/macOS/Windows).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any


VERSION = "2.0.0"
__author__ = "kaguya-iroha168-24"
__license__ = "MIT"
__repo__ = "https://github.com/kaguya-iroha168-24/SwarminG"

SKILL_DIR = Path(__file__).resolve().parent
SKILL_MD = SKILL_DIR / "SKILL.md"

SWARM_ROOT_NAME = ".swarm"
LATEST_FILE = "LATEST"

VALID_WORKSPACES = ("inherit", "share", "branch")
VALID_PRIORITIES = ("high", "normal", "low")
VALID_REASONING = ("auto", "low", "medium", "high", "xhigh")
PRIORITY_RANK = {"high": 0, "normal": 1, "low": 2}
RESERVED_NAMES = {"all", "coordinator"}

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
# Email-safe mention regex: '@' must not be preceded by identifier/email chars
MENTION_RE = re.compile(r"(?<![a-zA-Z0-9._-])@(#?[a-z0-9][a-z0-9_-]*)")
SCREENSHOT_RE = re.compile(r"^\s*Screenshot:\s*([^|\n]+?)\s*(?:\|\s*(.+?))?\s*$", re.MULTILINE)

DEFAULT_MODELS = [
    {"id": "default", "label": "Inherit Coordinator Model", "tier": "default", "suggested": True},
    {"id": "pro", "label": "Gemini Pro (deep reasoning / complex coding)", "tier": "pro", "suggested": True},
    {"id": "flash", "label": "Gemini Flash (fast parallel workers / verifiers)", "tier": "flash", "suggested": True},
    {"id": "flash-lite", "label": "Gemini Flash-Lite (high-volume triage / scans)", "tier": "lite", "suggested": False},
]


# ---------------- Utilities ----------------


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


def ensure_state_defaults(state: dict[str, Any]) -> dict[str, Any]:
    """Upgrade v1 state dicts seamlessly to v2 schema."""
    state.setdefault("version", VERSION)
    cfg = state.setdefault("config", {})
    cfg.setdefault("wave", 10)
    cfg.setdefault("max_turns_per_worker", 25)
    cfg.setdefault("stale_minutes", 20)
    cfg.setdefault("default_model", "default")
    cfg.setdefault("default_reasoning", "auto")
    state.setdefault("models", list(DEFAULT_MODELS))
    coord = state.setdefault("coordinator", {})
    coord.setdefault("last_read_seq", 0)
    coord.setdefault("model", cfg["default_model"])
    coord.setdefault("reasoning", cfg["default_reasoning"])
    state.setdefault("channels", {"main": {"topic": "cross-area decisions, asks, and final results", "creator": "coordinator", "archived": False}})
    state.setdefault("roster", {})
    state.setdefault("groups", {})
    state.setdefault("board", [])
    state.setdefault("jobs", {})
    state.setdefault("pins", [])
    state.setdefault("kv", {})
    state.setdefault("screenshots", [])
    state.setdefault("monitor_alerts", {})
    state.setdefault("wave_counter", 0)
    state.setdefault("done_posted", False)
    state.setdefault("done_summary", "")
    for w in state["roster"].values():
        w.setdefault("model", cfg["default_model"])
        w.setdefault("reasoning", cfg["default_reasoning"])
        w.setdefault("priority", "normal")
        w.setdefault("depends_on", [])
        w.setdefault("done", False)
        w.setdefault("done_seq", 0)
        w.setdefault("base_commit", "")
        w.setdefault("landed", False)
        w.setdefault("model_history", [])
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
    tmp = run_dir / f"swarm.json.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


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
    # Strip markdown code fences if present
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\r?\n?", "", raw)
        raw = re.sub(r"\r?\n?```\s*$", "", raw).strip()
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    # Fallback: extract outermost JSON object {...}
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = raw[start : end + 1]
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            # Try removing trailing commas before } or ]
            cleaned = re.sub(r",\s*([}\]])", r"\1", candidate)
            try:
                data = json.loads(cleaned)
                if isinstance(data, dict):
                    return data
            except json.JSONDecodeError:
                return None
    return None


# ---------------- Git & Workspace Helpers ----------------


def run_git(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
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


def get_git_head(cwd: Path | None = None) -> str:
    try:
        res = run_git(["rev-parse", "HEAD"], cwd=cwd)
        return res.stdout.strip() if res.returncode == 0 else ""
    except (FileNotFoundError, OSError):
        return ""


def ensure_git_identity(target: Path, source: Path | None = None) -> None:
    """Ensure user.name and user.email exist in target repo (useful for local clones on fresh CI runners)."""
    for key, fallback in (("user.name", "SwarminG"), ("user.email", "swarming@local")):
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
            "base_commit": get_git_head(),
        }

    git_root = detect_git_root()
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
    """Check whether a share/branch workspace has uncommitted changes or commits ahead of base_commit."""
    wtype = worker.get("workspace_type", "")
    gpath = worker.get("git_path", "")
    base = worker.get("base_commit", "")
    info = {"has_git": False, "dirty": False, "commits_ahead": 0, "status_short": "", "log_short": ""}
    if wtype not in ("git-worktree", "git-clone") or not gpath:
        return info
    p = Path(gpath)
    if not p.exists():
        return info
    info["has_git"] = True
    st = run_git(["status", "--short"], cwd=p)
    info["status_short"] = st.stdout.strip()
    info["dirty"] = bool(info["status_short"])
    if base:
        lg = run_git(["log", "--oneline", f"{base}..HEAD"], cwd=p)
        lines = [ln for ln in lg.stdout.splitlines() if ln.strip()]
        info["commits_ahead"] = len(lines)
        info["log_short"] = "\n".join(lines)
    return info


def cleanup_workspace(worker: dict[str, Any], keep_branch: bool = False) -> None:
    wtype = worker.get("workspace_type", "")
    gpath = worker.get("git_path", "")
    gbranch = worker.get("git_branch", "")
    if not gpath:
        return
    p = Path(gpath)
    if wtype == "git-worktree":
        git_root = detect_git_root()
        if git_root:
            if p.exists():
                run_git(["worktree", "remove", "--force", str(p)], cwd=git_root)
            run_git(["worktree", "prune"], cwd=git_root)
            if gbranch and not keep_branch:
                run_git(["branch", "-D", gbranch], cwd=git_root)
        force_rmtree(p)
    elif wtype == "git-clone":
        force_rmtree(p)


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
        lines.append(f"## Source Member: `{source_name}` (state={src['state']}, model={src.get('model','default')}, parent={src.get('parent') or 'coordinator'})")
        lines.append(f"- Channels: {', '.join('#' + c for c in src.get('channels', ['main']))}")
        lines.append(f"- Working directory: {src.get('working_dir')}")
        lines.append(f"- Scratch directory: {src.get('scratch_dir')}")
        lines.append(f"\n## Original Brief\n{src.get('brief', '')}\n")

        # Include workspace git diff summary if applicable
        ws_changes = inspect_workspace_changes(src)
        if ws_changes["has_git"] and (ws_changes["dirty"] or ws_changes["commits_ahead"]):
            lines.append("## Source Workspace Changes")
            if ws_changes["log_short"]:
                lines.append("Commits:\n" + ws_changes["log_short"])
            if ws_changes["status_short"]:
                lines.append("Uncommitted files:\n" + ws_changes["status_short"])
            lines.append("")

        # List scratch files produced by source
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
    """True if message starts with [done] or starts with @mentions followed by [done]."""
    s = (text or "").strip()
    if s.startswith("[done]"):
        return True
    # Strip leading @mentions and whitespace
    remainder = re.sub(r"^(?:@#?[a-z0-9][a-z0-9_-]*\s+)+", "", s)
    return remainder.startswith("[done]")


def resolve_recipients(state: dict[str, Any], channel: str, text: str) -> tuple[list[str], bool, bool]:
    """
    Returns (explicit_worker_targets, mentions_coordinator, broadcast_all).
    Handles @name, @prefix (group), @#channel, @coordinator, and @all.
    """
    tokens = extract_tokens(text)
    targets: set[str] = set()
    mentions_coordinator = False
    broadcast = False

    live = {
        name: w for name, w in state["roster"].items()
        if w["state"] != "killed"
    }

    for tok in tokens:
        if tok == "all":
            broadcast = True
            targets.update(live.keys())
        elif tok == "coordinator":
            mentions_coordinator = True
        elif tok.startswith("#"):
            ch_name = tok[1:]
            ch = state["channels"].get(ch_name)
            if ch and not ch.get("archived", False):
                for name, w in live.items():
                    if ch_name in w.get("channels", ["main"]):
                        targets.add(name)
        else:
            if tok in live:
                targets.add(tok)
            if tok in state["groups"]:
                for member in state["groups"][tok]:
                    if member in live:
                        targets.add(member)
    return sorted(targets), mentions_coordinator, broadcast


def post_to_board(
    run_dir: Path,
    state: dict[str, Any],
    sender: str,
    text: str,
    channel: str = "main",
) -> dict[str, Any]:
    ch = state["channels"].get(channel)
    if not ch:
        die(f"Unknown channel '{channel}'. Create it first with `channel create`.")
    if ch.get("archived", False):
        die(f"Channel '#{channel}' is archived; cannot post to an archived channel.")
    if re.search(r"(?<![a-zA-Z0-9._-])@#main\b", text):
        die("@#main is refused; use @all to address everyone.")

    seq = len(state["board"]) + 1
    direct_targets, mentions_coordinator, broadcast = resolve_recipients(state, channel, text)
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

    if sender == "coordinator":
        stripped = text.strip()
        if stripped.startswith("[done]") and not direct_targets and not broadcast and not mentions_coordinator:
            state["done_posted"] = True
            state["done_summary"] = stripped

    board_md = run_dir / "board.md"
    with board_md.open("a", encoding="utf-8") as f:
        f.write(f"\n### #{seq} | {entry['ts']} | `#{channel}` | `{sender}`\n\n{entry['text']}\n")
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
        if (
            p["channel"] in subs
            or member_name in p.get("direct_mentions", [])
            or p.get("broadcast_all", False)
        ):
            out.append(p)
    return out


def unsatisfied_dependencies(state: dict[str, Any], w: dict[str, Any]) -> list[str]:
    """Return list of unmet dependency names (workers or groups) for worker w."""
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
                m for m in members
                if m in state["roster"]
                and state["roster"][m]["state"] != "killed"
                and not state["roster"][m].get("done", False)
            ]
            if still_running:
                unmet.append(f"{dep}({len(still_running)} left)")
        else:
            # Unknown dependency name: treat as unmet until added & done
            unmet.append(f"{dep}(missing)")
    return unmet


def unread_wake_posts(state: dict[str, Any], w: dict[str, Any]) -> list[dict[str, Any]]:
    name = w["name"]
    last_read = int(w.get("last_read_seq", 0))
    subs = set(w.get("channels", ["main"]))
    mentions_only = bool(w.get("mentions_only", True))
    waking: list[dict[str, Any]] = []
    for p in state["board"]:
        if p["seq"] <= last_read:
            continue
        if p["from"] == name:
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
        if int(w.get("turns_run", 0)) >= max_turns:
            continue
        if unsatisfied_dependencies(state, w):
            continue
        posts = unread_wake_posts(state, w)
        if posts:
            pending.append((w, posts))
    # Sort by priority (high -> normal -> low), then earliest waking post #seq
    pending.sort(key=lambda item: (PRIORITY_RANK.get(item[0].get("priority", "normal"), 1), item[1][0]["seq"]))
    return pending


def resolve_reasoning(state: dict[str, Any], w: dict[str, Any]) -> str:
    """Resolve effective reasoning level (low|medium|high|xhigh) for a worker."""
    lvl = (w.get("reasoning") or state["config"].get("default_reasoning", "auto")).strip().lower()
    if lvl in ("low", "medium", "high", "xhigh"):
        return lvl
    # 'auto': infer from coordinator default if explicit, otherwise from worker priority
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
    deps = [d.strip() for d in (depends_on or []) if d.strip()]

    # Set cursor to current head BEFORE posting brief so the brief post is the worker's first wakeup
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
        "done": False,
        "done_seq": 0,
        "landed": False,
        "last_read_seq": pre_seq,
        "last_post_seq": 0,
        "last_post_time": "",
        "turns_run": 0,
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
    """
    Upgraded monitor.md stall diagnostic with:
    - Fixed Rule 1 (@coordinator is NOT treated as 'addressed to nobody')
    - Stuck working-job timeout detection
    - Escalation tracking on repeated unanswered @mention alerts
    - Smart channel stall detection (ignores channels where all live subs are done)
    Returns (status_tag, message) where status_tag is DORMANT | OK | STALL.
    """
    if state.get("done_posted"):
        return "DORMANT", "Coordinator posted [done]; swarm is finished."

    live = [w for w in state["roster"].values() if w["state"] != "killed"]
    if not live:
        return "DORMANT", "No live workers remain in the roster."

    # Check for stuck working jobs first
    stale = get_stale_jobs(state, stale_minutes=stale_minutes)
    if stale:
        ids = ", ".join(f"{j['id']} ({j['agent']})" for j in stale[:5])
        return "STALL", f"@coordinator [stall] working job(s) timed out with no output: {ids}. Run `recover --stale`."

    working = [w["name"] for w in live if w["state"] == "working"]
    if working:
        return "OK", f"{len(working)} worker(s) currently working: {', '.join(working)}."

    # If there are ready pending wakeups, not stalled (needs dispatch)
    pending = get_pending_wakeups(state)
    if pending:
        names = ", ".join(w["name"] for w, _ in pending[:6])
        return "OK", f"{len(pending)} worker(s) have pending wakeups ({names}); run `prompts`."

    coord_read = int(state["coordinator"].get("last_read_seq", 0))
    posts = state["board"]

    # 1. Result went to nobody (non-coordinator post after coord_read with NO target at all, including @coordinator)
    unaddressed = [
        p for p in posts
        if p["seq"] > coord_read
        and p["from"] != "coordinator"
        and not p.get("direct_mentions")
        and not p.get("mentions_coordinator")
        and not p.get("broadcast_all")
    ]
    if unaddressed:
        cites = ", ".join(f"#{p['seq']} ({p['from']})" for p in unaddressed[:5])
        return "STALL", f"@coordinator [stall] {cites} addressed to nobody; everyone is waiting."

    # 2. Coordinator has unread posts (including @coordinator posts)
    coord_unread = [
        p for p in posts
        if p["seq"] > coord_read and p["from"] != "coordinator"
    ]
    if coord_unread:
        cites = ", ".join(f"#{p['seq']}" for p in coord_unread[:6])
        return "STALL", f"@coordinator [stall] unread post(s) {cites} since your last read."

    # 3. Unanswered @mention (named after its last_post_seq and has not posted since)
    alerts = state.setdefault("monitor_alerts", {})
    for w in live:
        if unsatisfied_dependencies(state, w):
            continue
        wname = w["name"]
        last_post = int(w.get("last_post_seq", 0))
        named_posts = [
            p for p in posts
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

    # 4. Dependency deadlock check
    blocked = [(w["name"], unsatisfied_dependencies(state, w)) for w in live if unsatisfied_dependencies(state, w)]
    if blocked:
        desc = "; ".join(f"{n} blocked by {', '.join(u)}" for n, u in blocked[:5])
        return "STALL", f"@coordinator [stall] dependency deadlock/wait: {desc}."

    # 5. Stalled non-main channel (only if some live subscriber in that channel is NOT done)
    for ch_name, ch in state["channels"].items():
        if ch_name == "main" or ch.get("archived"):
            continue
        ch_posts = [p for p in posts if p["channel"] == ch_name]
        if ch_posts:
            undone_subs = [
                w["name"] for w in live
                if ch_name in w.get("channels", []) and not w.get("done", False)
            ]
            if undone_subs:
                return "STALL", f"@coordinator [stall] channel #{ch_name} ({', '.join(undone_subs)}) waiting since #{ch_posts[-1]['seq']}."

    # 6. All live workers done, waiting for coordinator [done]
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

    if args.task_file:
        tf = Path(args.task_file)
        if not tf.exists():
            die(f"Task file not found: {tf}")
        (run_dir / "task.md").write_text(tf.read_text(encoding="utf-8"), encoding="utf-8")

    (run_dir / "board.md").write_text(
        f"# Swarm Message Board — {title} ({run_id})\n\nCreated: {now_iso()}\n",
        encoding="utf-8",
    )

    state: dict[str, Any] = ensure_state_defaults({
        "version": VERSION,
        "run_id": run_id,
        "title": title,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "config": {
            "wave": args.wave,
            "max_turns_per_worker": args.max_turns,
            "stale_minutes": args.stale_minutes,
            "default_model": args.default_model,
            "default_reasoning": args.default_reasoning,
        },
        "coordinator": {
            "last_read_seq": 0,
            "model": args.default_model,
            "reasoning": args.default_reasoning,
        },
        "channels": {
            "main": {"topic": "cross-area decisions, asks, and final results", "creator": "coordinator", "archived": False, "created_at": now_iso()}
        },
    })
    save_state(run_dir, state)
    (root / LATEST_FILE).write_text(run_id + "\n", encoding="utf-8")
    print(f"Initialized swarm '{title}' ({run_id}) at {run_dir} [wave={args.wave}, model={args.default_model}, reasoning={args.default_reasoning}]")


def cmd_title(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    state["title"] = args.title.strip()
    save_state(run_dir, state)
    print(f"Swarm title set to: {state['title']}")


def cmd_models(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    if args.add:
        mid = args.add.strip()
        if not any(m["id"] == mid for m in state["models"]):
            state["models"].append({"id": mid, "label": args.label or mid, "tier": "custom", "suggested": True})
            save_state(run_dir, state)
            print(f"Registered model '{mid}'.")
        else:
            print(f"Model '{mid}' already registered.")
        return

    print(f"Coordinator model: {state['coordinator'].get('model', 'default')}")
    print("Available models:")
    for m in state["models"]:
        if not args.all and not m.get("suggested", True):
            continue
        print(f"  - {m['id']:<14} | {m.get('label', m['id'])}")
    if not args.all:
        print("  (pass --all to see every model; any custom model string is also accepted by `add --model` and `model`)")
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
        w.setdefault("model_history", []).append({"ts": now_iso(), "from": old, "to": new_model, "reasoning": w.get("reasoning", "auto"), "reason": reason})
        switched.append(f"{name} ({old}->{new_model})")

    if args.notify:
        mentions = " ".join(f"@{n}" for n in targets)
        post_to_board(run_dir, state, actor, f"{mentions} [model] switched to `{new_model}` ({reason}); continue unfinished work.", channel="main")

    save_state(run_dir, state)
    print(f"Switched {len(switched)} worker(s) to '{new_model}': {', '.join(switched)}")


def cmd_reasoning(args: argparse.Namespace) -> None:
    """Switch reasoning/effort level (auto|low|medium|high|xhigh) for a worker, group, all, or coordinator."""
    run_dir = get_run_dir(args.run)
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
    n: int = 1,
    tasks: list[str] | None = None,
) -> list[str]:
    created: list[str] = []
    if tasks:
        validate_worker_name(name)
        if name in state["groups"] or name in state["roster"]:
            die(f"Group/member '{name}' already exists.")
        # Pre-validate all generated names before touching disk
        planned = [f"{name}-{idx}" for idx in range(1, len(tasks) + 1)]
        for wname in planned:
            validate_worker_name(wname)
            if wname in state["roster"]:
                die(f"Member '{wname}' already exists.")
        for wname, slice_desc in zip(planned, tasks):
            full_brief = f"{brief.strip()}\n\nAssigned slice: {slice_desc}".strip()
            add_single_worker(
                run_dir, state, wname, full_brief, channels, workspace, fork_from, actor, mentions_only,
                model=model, reasoning=reasoning, priority=priority, depends_on=depends_on,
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
        for wname in planned:
            add_single_worker(
                run_dir, state, wname, brief, channels, workspace, fork_from, actor, mentions_only,
                model=model, reasoning=reasoning, priority=priority, depends_on=depends_on,
            )
            created.append(wname)
        state["groups"][name] = list(created)
    else:
        add_single_worker(
            run_dir, state, name, brief, channels, workspace, fork_from, actor, mentions_only,
            model=model, reasoning=reasoning, priority=priority, depends_on=depends_on,
        )
        created.append(name)
    return created


def cmd_add(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    channels = [c.strip() for c in (args.channels or "").split(",") if c.strip()]
    depends_on = [d.strip() for d in (args.depends_on or "").split(",") if d.strip()]
    actor = args.by or "coordinator"
    if actor != "coordinator" and actor not in state["roster"]:
        die(f"Adder '{actor}' not in roster.")
    if actor != "coordinator" and not channels:
        channels = [c for c in state["roster"][actor].get("channels", ["main"]) if c != "main"]

    mentions_only = not args.all_posts
    created = _spawn_workers_spec(
        run_dir, state, args.name, args.brief, channels, args.workspace,
        args.fork or "", actor, mentions_only,
        model=args.model or "", reasoning=args.reasoning or "", priority=args.priority, depends_on=depends_on,
        n=args.n, tasks=args.tasks,
    )
    save_state(run_dir, state)
    dep_str = f" deps={depends_on}" if depends_on else ""
    eff_r = args.reasoning or state["config"].get("default_reasoning", "auto")
    print(f"Added {len(created)} worker(s): {', '.join(created)} (ws={args.workspace}, model={args.model or state['config']['default_model']}, reasoning={eff_r}, prio={args.priority}{dep_str})")


def cmd_batch_add(args: argparse.Namespace) -> None:
    """Spawn channels and multiple workers/groups in one atomic CLI call."""
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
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
        die("Batch spec must be a JSON array of workers or {\"channels\": [...], \"workers\": [...]}.")

    created_channels: list[str] = []
    for ch in channels_spec:
        cname = str(ch.get("name") or ch.get("channel") or "").strip().lstrip("#")
        if cname and cname not in state["channels"]:
            if not NAME_RE.match(cname):
                die(f"Invalid channel name '{cname}'.")
            state["channels"][cname] = {
                "topic": str(ch.get("topic") or ""),
                "creator": "coordinator",
                "archived": False,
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
            n=int(item.get("n") or 1),
            tasks=item.get("tasks"),
        )
        all_created.extend(created)

    save_state(run_dir, state)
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
    """Safely land (merge / cherry-pick / patch) a share or branch worker's work into the coordinator repo."""
    run_dir = get_run_dir(args.run)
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

    git_root = detect_git_root()
    if not git_root:
        die("Coordinator working directory is not a git repository.")

    wp = Path(gpath)
    # 1. Auto-commit dirty changes inside worker workspace unless --no-autocommit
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

    # 2. If git-clone, fetch its branch into coordinator repo
    land_ref = gbranch
    if wtype == "git-clone":
        land_ref = f"refs/swarm-land/{state['run_id']}/{args.name}"
        if not args.dry_run:
            fe = run_git(["fetch", str(wp), f"{gbranch}:{land_ref}"], cwd=git_root)
            if fe.returncode != 0:
                die(f"Failed to fetch from clone '{wp}': {fe.stderr.strip()}")
        else:
            print(f"[dry-run] Would fetch {gbranch} from {wp} and land via {args.strategy}.")
            changes = inspect_workspace_changes(w)
            print(f"  dirty={changes['dirty']}, commits_ahead={changes['commits_ahead']}")
            return

    if args.dry_run:
        if args.strategy == "merge":
            res = run_git(["merge", "--no-commit", "--no-ff", land_ref], cwd=git_root)
            run_git(["merge", "--abort"], cwd=git_root)
            if res.returncode == 0:
                print(f"[dry-run] Clean merge possible for '{args.name}' ({land_ref}).")
            else:
                die(f"[dry-run] Merge conflict detected for '{args.name}': {res.stdout.strip()} {res.stderr.strip()}")
        else:
            changes = inspect_workspace_changes(w)
            print(f"[dry-run] Worker '{args.name}' ({land_ref}): commits_ahead={changes['commits_ahead']}, dirty={changes['dirty']}.")
        return

    if args.strategy == "merge":
        res = run_git(["merge", "--no-ff", "-m", f"swarm: land {args.name}", land_ref], cwd=git_root)
        if res.returncode != 0:
            die(f"Merge failed for '{args.name}'. Resolve conflicts or run `git merge --abort`.\n{res.stdout}\n{res.stderr}")
    elif args.strategy == "cherry-pick":
        if not base:
            die("Missing base_commit for cherry-pick.")
        res = run_git(["cherry-pick", f"{base}..{land_ref}"], cwd=git_root)
        if res.returncode != 0:
            die(f"Cherry-pick failed for '{args.name}'. Resolve or run `git cherry-pick --abort`.\n{res.stdout}\n{res.stderr}")
    elif args.strategy == "patch":
        diff_res = run_git(["diff", base or "HEAD", land_ref], cwd=git_root)
        if not diff_res.stdout.strip():
            print(f"No diff to apply for '{args.name}'.")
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
    save_state(run_dir, state)
    print(f"Landed '{args.name}' into {git_root} via {args.strategy}. Safe to kill when ready.")


def cmd_kill(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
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

    # Pre-check permissions and unlanded workspace guard
    for tname in targets:
        w = state["roster"][tname]
        if w["state"] == "killed":
            continue
        if actor != "coordinator" and w.get("parent") != actor:
            die(f"Permission denied: '{actor}' can only kill helpers it added (parent='{w.get('parent')}').")
        if not args.force and not w.get("landed", False):
            ch = inspect_workspace_changes(w)
            if ch["has_git"] and (ch["dirty"] or ch["commits_ahead"] > 0):
                die(
                    f"Refusing to kill '{tname}': unlanded git changes detected "
                    f"(dirty={ch['dirty']}, commits_ahead={ch['commits_ahead']}). "
                    f"Run `diff --name {tname}` / `land --name {tname}` first, or pass `--force` to discard."
                )

    surviving_helpers: list[str] = []
    for tname in targets:
        w = state["roster"][tname]
        if w["state"] == "killed":
            continue
        cleanup_workspace(w, keep_branch=args.keep_branch)
        w["state"] = "killed"
        w["killed_reason"] = args.reason or f"Killed by {actor}"
        for hname, hw in state["roster"].items():
            if hw.get("parent") == tname and hw["state"] != "killed":
                surviving_helpers.append(hname)

    save_state(run_dir, state)
    print(f"Killed: {', '.join(targets)} (permanent; names cannot be reused).")
    if surviving_helpers:
        print(f"WARNING: Surviving helper(s) added by killed worker(s) remain live: {', '.join(surviving_helpers)}")


def cmd_stop(args: argparse.Namespace) -> None:
    """Mark waiting/working workers as stopped (clean pause/restart). A mention revives them."""
    run_dir = get_run_dir(args.run)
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
    print(
        f"Swarm: {state['title']} ({state['run_id']}) | v{state.get('version', VERSION)} | "
        f"wave={state['config']['wave']} | posts=#{len(state['board'])} | "
        f"pins={len(state['pins'])} | kv={len(state['kv'])} | done={state.get('done_posted', False)}"
    )
    print(f"Channels: {', '.join('#' + k + ('[archived]' if v.get('archived') else '') for k, v in state['channels'].items())}")
    if not state["roster"]:
        print("Roster: (empty)")
        return
    print(f"Roster ({len(state['roster'])}):")
    for name, w in state["roster"].items():
        ch_str = ",".join("#" + c for c in w.get("channels", ["main"]))
        fork_str = f" fork={w['forked_from']}" if w.get("forked_from") else ""
        parent_str = f" parent={w['parent']}" if w.get("parent") != "coordinator" else ""
        done_str = f" [done@#{w['done_seq']}]" if w.get("done") else ""
        land_str = " [landed]" if w.get("landed") else ""
        unmet = unsatisfied_dependencies(state, w)
        dep_str = f" blocked=({','.join(unmet)})" if unmet else ""
        print(
            f"  - {name:<16} state={w['state']:<8} model={w.get('model','default'):<10} "
            f"reason={resolve_reasoning(state, w):<6} ws={w['workspace_type']:<12} prio={w.get('priority','normal'):<6} "
            f"ch=[{ch_str}] read=#{w['last_read_seq']} post=#{w['last_post_seq']}"
            f"{done_str}{land_str}{dep_str}{parent_str}{fork_str}"
        )


def cmd_channel(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    op = args.op

    if op == "list":
        for cname, ch in state["channels"].items():
            subs = [n for n, w in state["roster"].items() if w["state"] != "killed" and cname in w.get("channels", [])]
            arch = " [ARCHIVED]" if ch.get("archived") else ""
            print(f"  #{cname:<14} subs={len(subs)} ({', '.join(subs) or '-'}){arch} | {ch.get('topic', '')}")
        return

    cname = (args.channel or "").strip().lstrip("#")
    if not cname:
        die("--channel is required for this operation.")

    if op == "create":
        if not NAME_RE.match(cname):
            die(f"Invalid channel name '{cname}'.")
        if cname in state["channels"]:
            die(f"Channel '#{cname}' already exists.")
        state["channels"][cname] = {
            "topic": args.topic or "",
            "creator": args.by or "coordinator",
            "archived": False,
            "created_at": now_iso(),
        }
        save_state(run_dir, state)
        print(f"Created channel #{cname}")

    elif op == "archive":
        if cname == "main":
            die("Cannot archive #main.")
        if cname not in state["channels"]:
            die(f"Channel '#{cname}' not found.")
        state["channels"][cname]["archived"] = True
        save_state(run_dir, state)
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
        print(f"{op.capitalize()}d '{target}' -> #{cname} (channels={subs})")


def cmd_post(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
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
        state["roster"][sender]["mentions_only"] = (args.mentions_only == "true")
    save_state(run_dir, state)
    targets = ", ".join(entry["direct_mentions"]) or ("ALL" if entry["broadcast_all"] else ("coordinator" if entry["mentions_coordinator"] else "none"))
    print(f"Posted #{entry['seq']} in #{ch} from {sender} (wakes: {targets})")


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
        print(f"coordinator: last_read_seq=#{state['coordinator']['last_read_seq']} model={state['coordinator'].get('model','default')} done_posted={state.get('done_posted', False)}")
        return

    viewer = args.as_member or "coordinator"
    if args.seq:
        wanted = {int(s.strip().lstrip("#")) for s in args.seq.split(",") if s.strip()}
        posts = [p for p in state["board"] if p["seq"] in wanted]
    elif args.channel == "*":
        posts = [p for p in state["board"] if p["seq"] > args.since]
    elif args.channel:
        ch = args.channel.lstrip("#")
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
            state["coordinator"]["last_read_seq"] = max_seq
            save_state(run_dir, state)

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
    state = load_state(run_dir)
    if args.op == "list":
        if not state["pins"]:
            print("No pinned decisions.")
            return
        for p in state["pins"]:
            ref = f" (ref #{p['seq']})" if p.get("seq") else ""
            print(f"  [{p['id']}] {p['title']}{ref}: {p['text']} (by {p['by']})")
    elif args.op == "add":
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
        print(f"Pinned [{pid}] {args.title or f'Decision {pid}'}")
    elif args.op == "remove":
        before = len(state["pins"])
        state["pins"] = [p for p in state["pins"] if p["id"] != args.id]
        if len(state["pins"]) == before:
            die(f"Pin id {args.id} not found.")
        save_state(run_dir, state)
        print(f"Removed pin [{args.id}]")


def cmd_kv(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    if args.op == "list":
        if not state["kv"]:
            print("Blackboard KV is empty.")
            return
        for k, v in sorted(state["kv"].items()):
            print(f"  {k} = {v['value']} (by {v['by']} @ {v['ts']})")
    elif args.op == "get":
        if not args.key or args.key not in state["kv"]:
            die(f"KV key '{args.key}' not found.")
        print(state["kv"][args.key]["value"])
    elif args.op == "set":
        if not args.key:
            die("--key is required.")
        state["kv"][args.key] = {
            "value": args.value,
            "by": args.by or "coordinator",
            "ts": now_iso(),
        }
        save_state(run_dir, state)
        print(f"KV set: {args.key}")
    elif args.op == "delete":
        if not args.key or args.key not in state["kv"]:
            die(f"KV key '{args.key}' not found.")
        del state["kv"][args.key]
        save_state(run_dir, state)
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
    state = load_state(run_dir)
    wave_size = args.wave if args.wave is not None else int(state["config"]["wave"])
    if wave_size < 1:
        die("--wave must be >= 1.")

    pending = get_pending_wakeups(state)
    if args.agents:
        wanted = {a.strip() for a in args.agents.split(",") if a.strip()}
        pending = [(w, posts) for w, posts in pending if w["name"] in wanted]

    if not pending:
        blocked = [w["name"] for w in state["roster"].values() if w["state"] in ("waiting", "stopped") and unsatisfied_dependencies(state, w)]
        if blocked:
            print(f"No unblocked workers ready. Waiting on dependencies: {', '.join(blocked)}")
        else:
            print("No workers have pending briefs or unread wakeups.")
        return

    # TRUE WAVE-CAPPED DISPATCH: by default only dispatch up to `wave_size` workers so later
    # waves receive fresh board context after this wave finishes! Pass --all-waves to override.
    deferred_count = 0
    if not args.all_waves and len(pending) > wave_size:
        deferred_count = len(pending) - wave_size
        to_dispatch = pending[:wave_size]
    else:
        to_dispatch = pending

    state["wave_counter"] = int(state.get("wave_counter", 0)) + 1
    wave_id = state["wave_counter"]
    shared_ctx = _format_shared_context(state)

    dispatched: list[dict[str, Any]] = []
    for w, new_posts in to_dispatch:
        name = w["name"]
        turn_num = int(w.get("turns_run", 0)) + 1
        job_id = f"{name}:t{turn_num}"
        post_out = run_dir / "inbox" / f"{name}_t{turn_num}.json"
        prompt_path = run_dir / "prompts" / f"{name}_t{turn_num}.txt"

        since_seq = int(w.get("last_read_seq", 0))
        new_block = "\n".join(f"#{p['seq']} [#{p['channel']}] {p['from']}: {p['text']}" for p in new_posts)
        recent_view = visible_posts_for_member(state, name, since=0)[-25:]
        board_view = "\n".join(f"#{p['seq']} [#{p['channel']}] {p['from']}: {p['text']}" for p in recent_view) or "(Empty)"
        role_line = "worker" if w["parent"] == "coordinator" else f"helper added by {w['parent']}"
        fork_block = w.get("fork_summary") or "Forked Context: (fresh conversation)"
        eff_reasoning = resolve_reasoning(state, w)
        reasoning_block = REASONING_PROTOCOLS[eff_reasoning]

        rendered = render_template(
            "worker",
            {
                "agent": name,
                "swarm_title": state["title"],
                "role_line": role_line,
                "model_name": w.get("model", "default"),
                "reasoning_level": eff_reasoning,
                "reasoning_block": reasoning_block,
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
        w["turns_run"] = turn_num

        job = {
            "id": job_id,
            "wave_id": wave_id,
            "agent": name,
            "turn": turn_num,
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
    waves = [dispatched[i : i + wave_size] for i in range(0, len(dispatched), wave_size)]
    print(f"Wave #{wave_id}: Dispatching {len(dispatched)} worker(s) | Wave size: {wave_size} | Deferred to next wave: {deferred_count}")
    for idx, batch in enumerate(waves, 1):
        label = f"Wave #{wave_id}" if len(waves) == 1 else f"Wave #{wave_id}.{idx}/{len(waves)}"
        print(f"\n--- {label} ({len(batch)} parallel Gemini Tasks) ---")
        for j in batch:
            print(f"  [{j['id']}] agent={j['agent']} model={j['model']} reasoning={j.get('reasoning','medium')} | prompt={j['prompt_path']}")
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
            print(f"  [{j['id']}] agent={j['agent']} model={j.get('model','default')} | {tag}: {p}")
        else:
            raw = p.read_text(encoding="utf-8", errors="replace").strip()
            if raw == "NO OUTPUT" or read_json_lenient(p) is not None:
                print(f"  [{j['id']}] agent={j['agent']} model={j.get('model','default')} | READY")
            else:
                invalid += 1
                print(f"  [{j['id']}] agent={j['agent']} model={j.get('model','default')} | INVALID_JSON: {p}")
    print(f"Summary: total={len(dispatched)} ready={len(dispatched)-missing-invalid} missing={missing} invalid_json={invalid}")
    if missing or invalid:
        print("Tip: Run `recover --all-missing` (or `--job <id>`) to cleanly requeue stuck/invalid jobs.")


def cmd_recover(args: argparse.Namespace) -> None:
    """Requeue stuck, missing, or invalid-JSON jobs without losing worker cursors."""
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    dispatched = [j for j in state["jobs"].values() if j["status"] == "dispatched"]
    if not dispatched:
        print("No dispatched jobs to recover.")
        return

    stale_ids = {j["id"] for j in get_stale_jobs(state, stale_minutes=args.stale_minutes)}
    to_recover: list[dict[str, Any]] = []

    for j in dispatched:
        p = Path(j["post_out"])
        is_missing = not p.exists()
        is_invalid = p.exists() and p.read_text(encoding="utf-8", errors="replace").strip() != "NO OUTPUT" and read_json_lenient(p) is None
        if args.job and j["id"] == args.job:
            to_recover.append(j)
        elif args.stale and j["id"] in stale_ids:
            to_recover.append(j)
        elif args.all_missing and (is_missing or is_invalid):
            to_recover.append(j)

    if not to_recover:
        print("No jobs matched recovery criteria (use --job <id>, --stale, or --all-missing).")
        return

    recovered_agents: list[str] = []
    for j in to_recover:
        j["status"] = "recovered"
        p = Path(j["post_out"])
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass
        w = state["roster"].get(j["agent"])
        if w and w["state"] != "killed":
            w["state"] = "waiting"
            w["last_read_seq"] = int(j.get("prev_last_read_seq", 0))
            w["turns_run"] = max(0, int(w.get("turns_run", 1)) - 1)
            recovered_agents.append(j["agent"])

    save_state(run_dir, state)
    print(f"Recovered {len(to_recover)} job(s) -> reset to waiting: {', '.join(recovered_agents)}. Run `prompts` to re-dispatch.")


def cmd_collect(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    collected = 0
    awaiting = 0
    invalid = 0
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
            notes.append(f"{agent}: NO OUTPUT")
            collected += 1
            continue

        data = read_json_lenient(post_path)
        if not data:
            invalid += 1
            notes.append(f"{agent}: INVALID JSON at {post_path} (run `recover --job {job_id}`)")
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

        # 3. Spawn worker-added helpers (supports model, workspace, fork, channels, depends_on)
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
                while f"{base}-{suffix}" in state["roster"] or f"{base}-{suffix}" in state["groups"] or not NAME_RE.match(f"{base}-{suffix}"):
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
            add_single_worker(
                run_dir, state, hname, h_brief, h_channels, h_ws, h_fork, agent, True,
                model=h_model, reasoning=h_reasoning, depends_on=h_deps,
            )
            notes.append(f"{agent} added helper `{hname}` (model={h_model or 'default'})")

        # 4. Kill worker-owned helpers
        for k in data.get("kill_helpers") or []:
            kname = str(k.get("name") if isinstance(k, dict) else k).strip()
            kreason = str(k.get("reason") if isinstance(k, dict) else "Done by parent")
            hw = state["roster"].get(kname)
            if hw and hw.get("parent") == agent and hw["state"] != "killed":
                cleanup_workspace(hw)
                hw["state"] = "killed"
                hw["killed_reason"] = kreason
                notes.append(f"{agent} killed helper `{kname}`")

        # 5. Post worker message to board
        text = str(data.get("text") or "").strip()
        ch = str(data.get("channel") or (w["default_channel"] if w else "main")).strip().lstrip("#")
        if text:
            if ch not in state["channels"] or state["channels"][ch].get("archived"):
                ch = "main"
            text = re.sub(r"(?<![a-zA-Z0-9._-])@#main\b", "@all", text)
            entry = post_to_board(run_dir, state, agent, text, channel=ch)
            notes.append(f"#{entry['seq']} [#{ch}] {agent}{' [done]' if entry['is_done'] else ''}")

        if w and w["state"] != "killed":
            w["state"] = "waiting"
        job["status"] = "collected"
        job["collected_at"] = now_iso()
        collected += 1

    save_state(run_dir, state)
    print(f"Collected: {collected} | Still awaiting: {awaiting} | Invalid JSON: {invalid}")
    for n in notes:
        print(f"  - {n}")
    pending = get_pending_wakeups(state)
    if pending:
        print(f"Pending wakeups ({len(pending)}): {', '.join(w['name'] for w, _ in pending)} -> run `prompts`")
    else:
        tag, msg = run_monitor_diagnosis(state)
        print(f"Monitor ({tag}): {msg}")


def cmd_monitor(args: argparse.Namespace) -> None:
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    tag, msg = run_monitor_diagnosis(state, stale_minutes=args.stale_minutes, record_alert=True)
    if args.post and tag == "STALL":
        post_to_board(run_dir, state, "coordinator", msg, channel="main")
    save_state(run_dir, state)
    print(f"MONITOR {tag}: {msg}")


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


def cmd_dashboard(args: argparse.Namespace) -> None:
    """Render live OVERVIEW.md (goal, outcome threads, roster, screenshots)."""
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
        f"- **Run ID**: `{state['run_id']}` | **Posts**: `#{len(state['board'])}` | **Waves**: `{state.get('wave_counter', 0)}`",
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
            m_done = sum(1 for m in members if state["roster"].get(m, {}).get("done") or state["roster"].get(m, {}).get("state") == "killed")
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


def cmd_summary(args: argparse.Namespace) -> None:
    """Generate compaction-proof handoff & final report SUMMARY.md."""
    run_dir = get_run_dir(args.run)
    state = load_state(run_dir)
    tag, mon_msg = run_monitor_diagnosis(state)

    unlanded: list[str] = []
    for name, w in state["roster"].items():
        if w["state"] != "killed" and not w.get("landed"):
            ch = inspect_workspace_changes(w)
            if ch["has_git"] and (ch["dirty"] or ch["commits_ahead"] > 0):
                unlanded.append(f"{name} (commits={ch['commits_ahead']}, dirty={ch['dirty']})")

    lines = [
        f"# Swarm Summary — {state['title']} ({state['run_id']})",
        f"Generated: {now_iso()}",
        "",
        f"## State",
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
    p = argparse.ArgumentParser(prog="swarm.py", description="SwarminG: Multi-agent Swarm runtime for Gemini Skills + Gemini Tasks")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("init", help="Initialize a swarm run")
    pi.add_argument("--title", default="Swarm")
    pi.add_argument("--wave", type=int, default=10)
    pi.add_argument("--max-turns", type=int, default=25)
    pi.add_argument("--stale-minutes", type=int, default=20)
    pi.add_argument("--default-model", default="default")
    pi.add_argument("--default-reasoning", default="auto", choices=VALID_REASONING)
    pi.add_argument("--task-file", default="")
    pi.add_argument("--run-id", default="")

    pt = sub.add_parser("title", help="Rename the swarm")
    pt.add_argument("--run", default=None)
    pt.add_argument("--title", required=True)

    pms = sub.add_parser("models", help="List or register models")
    pms.add_argument("--run", default=None)
    pms.add_argument("--all", action="store_true")
    pms.add_argument("--add", default="")
    pms.add_argument("--label", default="")

    pmo = sub.add_parser("model", help="Switch model (and optionally reasoning) for a worker, group, all, or coordinator")
    pmo.add_argument("--run", default=None)
    pmo.add_argument("--name", default="coordinator")
    pmo.add_argument("--model", required=True)
    pmo.add_argument("--reasoning", default="", choices=("",) + VALID_REASONING)
    pmo.add_argument("--reason", default="")
    pmo.add_argument("--by", default="coordinator")
    pmo.add_argument("--notify", action="store_true", help="Post a board wakeup notice to switched workers")

    prs = sub.add_parser("reasoning", help="Set reasoning/effort level (auto|low|medium|high|xhigh) for worker, group, all, or coordinator")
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
    pa.add_argument("--by", default="coordinator")
    pa.add_argument("--all-posts", action="store_true", help="Set mentions_only=false for this worker")

    pba = sub.add_parser("batch-add", help="Add channels and multiple workers in one atomic call")
    pba.add_argument("--run", default=None)
    pba.add_argument("--file", default="")
    pba.add_argument("--json", default="")

    pdf = sub.add_parser("diff", help="Inspect git diff for a share/branch worker")
    pdf.add_argument("--run", default=None)
    pdf.add_argument("--name", required=True)
    pdf.add_argument("--stat", action="store_true")

    pld = sub.add_parser("land", help="Land (merge/cherry-pick/patch) a share/branch worker into coordinator repo")
    pld.add_argument("--run", default=None)
    pld.add_argument("--name", required=True)
    pld.add_argument("--strategy", default="merge", choices=("merge", "cherry-pick", "patch"))
    pld.add_argument("--dry-run", action="store_true")
    pld.add_argument("--no-autocommit", action="store_true")

    pk = sub.add_parser("kill", help="Permanently kill a worker or group")
    pk.add_argument("--run", default=None)
    pk.add_argument("--name", required=True)
    pk.add_argument("--reason", default="")
    pk.add_argument("--by", default="coordinator")
    pk.add_argument("--force", action="store_true", help="Discard unlanded workspace changes")
    pk.add_argument("--keep-branch", action="store_true", help="Keep git branch after removing worktree")

    pst = sub.add_parser("stop", help="Mark workers as stopped (revived on next @mention)")
    pst.add_argument("--run", default=None)
    pst.add_argument("--name", default="all")

    ps = sub.add_parser("status", help="Show swarm status and member states")
    ps.add_argument("--run", default=None)

    pc = sub.add_parser("channel", help="Manage board channels")
    pc.add_argument("op", choices=("create", "list", "subscribe", "unsubscribe", "archive"))
    pc.add_argument("--run", default=None)
    pc.add_argument("--channel", default="")
    pc.add_argument("--topic", default="")
    pc.add_argument("--name", default="")
    pc.add_argument("--by", default="coordinator")

    ppo = sub.add_parser("post", help="Post a message on the shared board")
    ppo.add_argument("--run", default=None)
    ppo.add_argument("--from", dest="sender", default="coordinator")
    ppo.add_argument("--to", default="", help="Optional @target(s) prepended to --text")
    ppo.add_argument("--channel", default="")
    ppo.add_argument("--text", required=True)
    ppo.add_argument("--mentions-only", choices=("true", "false"), default=None)

    prd = sub.add_parser("read", help="Read board messages or member status")
    prd.add_argument("--run", default=None)
    prd.add_argument("--since", type=int, default=0)
    prd.add_argument("--limit", type=int, default=200)
    prd.add_argument("--tail", type=int, default=0)
    prd.add_argument("--seq", default="", help="Comma-separated #seq numbers (e.g. 4,6)")
    prd.add_argument("--grep", default="", help="Regex filter on post text/sender")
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

    ppr = sub.add_parser("prompts", help="Generate next wave briefs for pending wakeups")
    ppr.add_argument("--run", default=None)
    ppr.add_argument("--wave", type=int, default=None)
    ppr.add_argument("--agents", default="", help="Optional comma-separated subset of agents")
    ppr.add_argument("--all-waves", action="store_true", help="Dispatch all pending workers at once instead of wave-capped")

    pck = sub.add_parser("check", help="Check outputs & staleness for dispatched workers")
    pck.add_argument("--run", default=None)
    pck.add_argument("--stale-minutes", type=int, default=None)

    prc = sub.add_parser("recover", aliases=["retry"], help="Requeue stuck, missing, or invalid-JSON jobs")
    prc.add_argument("--run", default=None)
    prc.add_argument("--job", default="")
    prc.add_argument("--stale", action="store_true")
    prc.add_argument("--all-missing", action="store_true")
    prc.add_argument("--stale-minutes", type=int, default=None)

    pcl = sub.add_parser("collect", help="Ingest completed worker posts and update states")
    pcl.add_argument("--run", default=None)

    pmn = sub.add_parser("monitor", help="Run stall monitor diagnostics")
    pmn.add_argument("--run", default=None)
    pmn.add_argument("--stale-minutes", type=int, default=None)
    pmn.add_argument("--post", action="store_true", help="Post [stall] alert onto the board")

    pnx = sub.add_parser("next", help="Determine next swarm step")
    pnx.add_argument("--run", default=None)

    ppl = sub.add_parser("plan", help="Write or view .swarm/<run>/plan.json")
    ppl.add_argument("--run", default=None)
    ppl.add_argument("--show", action="store_true")
    ppl.add_argument("--goal-title", default="")
    ppl.add_argument("--goal-line", default="")
    ppl.add_argument("--tasks-json", default="")
    ppl.add_argument("--threads-json", default="")

    pdb = sub.add_parser("dashboard", aliases=["overview"], help="Render live OVERVIEW.md (goal, threads, screenshots)")
    pdb.add_argument("--run", default=None)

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
        "batch-add": cmd_batch_add,
        "diff": cmd_diff,
        "land": cmd_land,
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
        "next": cmd_next,
        "plan": cmd_plan,
        "dashboard": cmd_dashboard,
        "overview": cmd_dashboard,
        "summary": cmd_summary,
    }
    dispatch[cmd](args)


if __name__ == "__main__":
    main()
