![swarm-in-gemini](assets/banner.jpg)

# swarm-in-gemini

Production multi-agent swarm orchestration built specifically for Gemini Skills and Gemini Tasks. Zero external runtime dependencies. Unlimited workers. Real Git isolation with virtual conflict checks, verification gates, fenced leases, bisecting batch merges, and SHA-256 audit trails.

Created by [kaguya-iroha168-24](https://github.com/kaguya-iroha168-24). Unofficial community project; not affiliated with or endorsed by Google.

## Why swarm-in-gemini Exists

Single-agent prompts hit a hard ceiling on multi-module refactors, full-stack features, and deep security audits. `swarm-in-gemini` turns Gemini into a deterministic coordinator that orchestrates unlimited specialized workers across consecutive parallel waves, enforces strict file ownership, isolates concurrent edits in real Git worktrees or local clones, verifies every deliverable with automated pre-land gates, and lands healthy branches safely back to your repository.

The entire runtime lives in one pure Python 3.9+ standard-library file (`swarm.py`) that runs on Linux, macOS, and Windows with zero `pip install`, zero background daemons, and zero external servers.

## Core Capabilities (v1.1.0)

### Hybrid Per-Worker Specialist Skills (`--skills` and `--skills-dir`)
Mount specialist `SKILL.md` playbooks directly onto individual subagents so `frontend-dev` gets UI/UX guidelines, `backend-dev` gets API contract rules, and `researcher` gets academic citation discipline without bloating other workers' prompts. Compatible with standard `SKILL.md` folders via `--skills-dir` and includes 4 lean built-in skills (`ui-ux`, `backend-api`, `academic-research`, `security-audit`) packaged inside `swarm-in-gemini.zip`.

### Strict Anti-Hallucination Evidence and Citation Gates (`--require-evidence`)
Attach `--require-evidence code|research|any` (enabled automatically on built-in presets including `academic-paper`, `deep-research`, `security-audit`, and `fullstack`). Before accepting `[done]`, `collect` verifies concrete `file:line` references, command evidence, or real URLs/DOIs/arXiv citations and rejects placeholder/fabricated references — automatically injecting the rejection reason into `attempt=2` and escalating reasoning depth.

### Transparent Clickable Subagent Inspector and Windows Wave Heartbeat
`dashboard --html` generates a standalone zero-CDN dark-mode `OVERVIEW.html` where clicking any SVG DAG node or worker card opens a slide-over **Subagent Inspector Drawer** displaying the worker's brief, mounted skills, owned paths, step-by-step `activity_log`, workspace Git changes, verified `evidence`, `#seq` posts, SHA-256 audit badge, and a 5-second auto-refresh toggle. `SKILL.md` also enforces compact per-wave progress updates in chat to prevent desktop streaming stalls on Windows.

### Cross-OS Exclusive State Locking and Fenced Leases
Every state mutation runs inside a cross-OS exclusive `state_lock()` (`fcntl.flock` on POSIX, `msvcrt.locking` on Windows, `O_EXCL` fallback) paired with atomic temp-file replacement, eliminating read-modify-write race conditions under parallel posts or collects. Every dispatched worker turn receives a unique `lease_id` and attempt-versioned output path (`inbox/<name>_t<turn>_a<attempt>.json`) so late outputs from timed-out or retried sub-agents are rejected as `stale_ignored` and never overwrite active turns.

### Virtual Merge Checks, Pre-Land Gates, and Bisecting `land-queue`
- **Non-destructive dry-run**: `land --dry-run` runs `git merge-tree --write-tree` with zero working-tree mutation on your coordinator repository.
- **Deterministic pre-land gates**: Clean-base guard, sensitive-path deny-list (`.env`, `.env.*`, `*.pem`, `*.key`, `id_rsa*`, `credentials*`, `secrets.y*ml`), conflict-marker scan (`<<<<<<<`), `--check-ast` (`ast.parse()` on changed `.py` files), `--verify-cmd "<cmd>"` (must exit `0`), and empty-diff guard.
- **Post-land kill guard**: Stores `repo_root` and per-worker `landed_commit` SHA. Any edit or commit made after landing blocks `kill` (and blocks parent `kill_helpers`) until re-landed or explicitly overridden with `--force`.
- **Bisecting batch landing (`land-queue --bisect`)**: Stacks multiple ready worker branches in an isolated integration worktree, runs verification gates (optionally parallel via `--parallel-gates`), and binary-bisects failing batches so broken branches are isolated while healthy branches still land cleanly.

### Wave-Capped Scheduler, DFS Cycle Detection, and Loop-Breakers
- **True wave-capped dispatch**: Dispatches up to `--wave` (default 10) unblocked workers per wave ordered by `--priority` (`high`, `normal`, `low`). Remaining workers stay in `waiting` so Wave 2+ receives fresh board posts, pins, and KV state from Wave 1.
- **DFS DAG cycle detection**: Circular `--depends-on` graphs are rejected immediately at `add` and `batch-add` with the exact cycle path before touching disk.
- **Loop-breaker and budget circuit breaker**: Automatically pauses pairs that ping-pong beyond `max_pair_exchanges` (default 8), halts workers after `max_identical_failures` (default 3), and enforces `max_total_turns` and `max_waves` limits (overridable via `--override-budget`).

### Reasoning Depth Control (`@swarm-in-gemini low|medium|high|xhigh|auto`)
Tag your prompt with `@swarm-in-gemini high` or `@swarm-in-gemini xhigh` (or pin per-worker with `--reasoning`) to control reasoning depth across the entire swarm or individual specialists. `auto` mode assigns `high` to high-priority architects and verifiers, `low` to fast scanners, and `medium` to standard builders. Hot-switch models or reasoning mid-run without killing workers, or probe installed CLIs via `models --discover`.

### Built-In Presets, Hard File Ownership (`--owns`), Executable `[done]` Postconditions, and Interactive HTML Swarm Pane
- **1-Command Swarm Presets (`preset list` / `preset apply`)**: Launch battle-tested topologies (`refactor`, `security-audit`, `fullstack`, `deep-research`, `academic-paper`, `docs`) directly from Gemini chat in a single command, each pre-wired with matching specialist `--skills` and `--require-evidence` gates.
- **Hard File Ownership (`--owns` / `claim`)**: Rejects overlapping file/directory claims across live workers before dispatch AND enforces scope during `land` / `land-queue` so no worker can silently modify files outside its assigned ownership.
- **Executable `[done]` Postconditions & Auto-Escalation (`--expect-files`, `--check-cmd`)**: `collect` verifies expected files exist (non-empty) and `--check-cmd` exits `0` before accepting `[done]`. On failure or `recover`, error context is injected directly into `attempt=2` and reasoning auto-escalates (`low` -> `medium` -> `high` -> `xhigh`).
- **Interactive Zero-Dep HTML Swarm Pane (`dashboard --html`)**: Renders a standalone dark-mode `OVERVIEW.html` (zero CDN) featuring an SVG DAG dependency graph, worker cards, live searchable message board, SHA-256 audit verification badge, and Screenshot Timeline.

### Blind-Review Channels, Mention ACLs, Shared Blackboard, and SHA-256 Audit Ledger
- **Blind-review channels**: Create channels with `channel create --channel audit --blind` so sibling reviewers cannot see each other's drafts until `channel reveal --channel audit`, eliminating anchoring bias.
- **Mention ACL (`--allow-mentions`)**: Optionally restrict which peers a worker may wake on the board.
- **Shared Blackboard (`kv`) and Pinned Decisions (`pin`)**: Share live API contracts and architectural decisions automatically in every worker brief.
- **Append-only SHA-256 audit ledger (`audit.jsonl`)**: Every critical mutation and gate result is chained from `GENESIS_HASH` and verifiable anytime with `swarm.py audit --verify`.
- **Live Overview Dashboard (`dashboard`) and Compaction Summary (`summary`)**: Generates `OVERVIEW.md` (goal, outcome threads, roster states, Screenshot Timeline) and `SUMMARY.md` for seamless resume after context compaction.

## Quick Start (Gemini Skills)

1. Download [`swarm-in-gemini.zip`](https://github.com/kaguya-iroha168-24/swarm-in-gemini/releases/latest) from GitHub Releases or the repository root (or build it locally with `python scripts/build_skill.py`).
2. Open **Gemini**, go to **Skills**, and upload `swarm-in-gemini.zip`.
3. Enable the `swarm-in-gemini` skill and start delegating directly in chat:

```text
@swarm-in-gemini high Split this refactor across all 8 modules in parallel git worktrees, assign 2 verifiers that auto-wake when builders finish, and land all verified changes cleanly with land-queue --bisect.
```

```text
@swarm-in-gemini xhigh Run a blind security audit across auth and billing with 4 independent reviewers in a --blind channel, reveal findings once all finish, and produce a consolidated report.
```

## Quick Start (Local CLI)

Try a complete multi-channel DAG swarm in two commands using the included example roster:

```bash
python swarm.py init --title "Backend Refactor" --wave 10 --default-reasoning auto
python swarm.py batch-add --file examples/roster-refactor.json
python swarm.py status
python swarm.py prompts
python swarm.py audit --verify
```

## Architecture Overview

```text
User Chat (@swarm-in-gemini high|xhigh|medium|low|auto)
  |
  v
Coordinator (SKILL.md + swarm.py v1.1.0 + skills/)
  |
  +-- .swarm/<run>/.swarm.lock     (cross-OS exclusive fcntl / msvcrt / O_EXCL lock)
  +-- .swarm/<run>/swarm.json      (roster, DAG deps, fenced leases, pins, KV, budgets)
  +-- .swarm/<run>/audit.jsonl     (append-only SHA-256 hash-chained audit ledger)
  +-- .swarm/<run>/board.md        (sequential message board #1, #2, ...)
  +-- .swarm/<run>/OVERVIEW.md     (live goal, outcome threads, screenshot timeline)
  +-- .swarm/<run>/worktrees/      (git worktrees for --workspace share)
  +-- .swarm/<run>/clones/         (local git clones for --workspace branch)
  |
  v
Wave-Capped Gemini Tasks (fenced lease_id + attempt-versioned inbox)
  |-- Architect (high reasoning) -> writes contract to set_kv -> [done]
  |-- Builders 1..N (git worktrees) -> auto-wake -> implement -> [done]
  |-- Verifiers (blind channel / inherit) -> review -> [done]
  +-- land / land-queue --bisect -> merge-tree + AST + verify-cmd -> clean merge
```

## CLI Command Reference

### Lifecycle, Locking, and Fenced Dispatch
- `swarm.py init --title "..." [--wave 10] [--max-turns 25] [--stale-minutes 20] [--default-model default] [--default-reasoning auto] [--default-evidence off|any|code|research] [--skills-dir <dir>] [--max-pair-exchanges 8] [--max-identical-failures 3] [--max-total-turns 100] [--max-waves 20]`
- `swarm.py title --title "..."`
- `swarm.py skills list [--skills-dir <dir>]`
- `swarm.py add --name <name> --brief "..." [--n K | --tasks ...] [--channels c1] [--workspace inherit|share|branch] [--fork <member|coordinator>] [--model <m>] [--reasoning auto|low|medium|high|xhigh] [--priority high|normal|low] [--depends-on a,b] [--skills ui-ux,backend-api] [--require-evidence off|any|code|research] [--owns a.py,src/] [--expect-files out.txt] [--check-cmd "<cmd>"] [--allow-mentions a,b]`
- `swarm.py claim --name <worker> --owns <paths> [--replace]`
- `swarm.py preset list | apply --name <refactor|security-audit|fullstack|deep-research|academic-paper|docs> [--goal "..."]`
- `swarm.py batch-add --file roster.json | --json '{...}'`
- `swarm.py status`
- `swarm.py next`
- `swarm.py prompts [--wave N] [--agents a,b] [--all-waves] [--override-budget]`
- `swarm.py check [--stale-minutes N]`
- `swarm.py recover --all-missing | --stale | --job <id>` (alias: `retry`)
- `swarm.py collect`
- `swarm.py stop [--name <worker|group|all>]`
- `swarm.py kill --name <name|group> [--by <actor>] [--reason "..."] [--force] [--keep-branch]`

### Models and Reasoning
- `swarm.py models [--all] [--discover] [--add <id> --label "..."]`
- `swarm.py model --name <worker|group|all|coordinator> --model <id> [--reasoning <lvl>] [--reason "..."] [--notify]`
- `swarm.py reasoning --name <worker|group|all|coordinator> --level <auto|low|medium|high|xhigh> [--reason "..."] [--notify]`

### Git Workspaces, Pre-Land Gates, and Bisecting Queue
- `swarm.py diff --name <worker> [--stat]`
- `swarm.py land --name <worker> [--strategy merge|cherry-pick|patch] [--dry-run] [--verify-cmd "<cmd>"] [--check-ast] [--no-check-conflicts] [--allow-empty] [--allow-sensitive] [--no-autocommit]`
- `swarm.py land-queue --names a,b,c [--verify-cmd "<cmd>"] [--check-ast] [--bisect] [--parallel-gates] [--no-check-conflicts] [--allow-empty] [--allow-sensitive]`

### Board, Channels, Blind Review, Pins, and Shared KV
- `swarm.py channel create|list|subscribe|unsubscribe|archive|reveal [--channel ch] [--blind]`
- `swarm.py post [--from <member>] [--to @target] [--channel <ch>] --text "..."`
- `swarm.py read [--since 0] [--tail N] [--seq 4,6] [--grep pat] [--channel "*"|<ch>] [--as <member>] [--status] [--json]`
- `swarm.py pin add|list|remove ...`
- `swarm.py kv set|get|list|delete ...`

### Audit, Monitoring, Planning, and Dashboards
- `swarm.py audit [--verify] [--tail 20]`
- `swarm.py monitor [--stale-minutes N] [--post]`
- `swarm.py plan --goal-title "..." --goal-line "..." --tasks-json '...' --threads-json '...' [--show]`
- `swarm.py dashboard [--html]` (alias: `overview` — writes `OVERVIEW.md` and optional interactive `OVERVIEW.html`)
- `swarm.py summary`

## Repository Layout

- `SKILL.md`: Coordinator playbook and embedded worker prompt template (`name: swarm-in-gemini`).
- `swarm.py`: Zero-dependency Python 3.9+ runtime (`v1.1.0`).
- `skills/`: Built-in specialist `SKILL.md` playbooks (`ui-ux`, `backend-api`, `academic-research`, `security-audit`) packaged into `swarm-in-gemini.zip`.
- `monitor.md`: Stall detection, loop-guard, timeout, and repeat-escalation specification.
- `README.txt`: Compact reference packaged inside `swarm-in-gemini.zip`.
- `swarm-in-gemini.zip`: Pre-built skill bundle ready for direct upload to Gemini Skills.
- `assets/banner.jpg` and `assets/icon.jpg`: Project hero banner and square icon.
- `examples/roster-refactor.json`: Sample multi-channel DAG swarm configuration for `batch-add`.
- `scripts/build_skill.py`: Reproducible packager that builds `swarm-in-gemini.zip`.
- `tests/test_swarm.py`: End-to-end automated test suite covering concurrency locks, virtual merge-tree dry-run, pre-land gates, fenced leases, post-land kill guards, DFS cycle detection, loop-breakers, bisecting `land-queue`, SHA-256 audit verification, blind channels, and mention ACLs.

## Troubleshooting (Gemini Desktop for Windows)

When running multi-wave subagents in Gemini Desktop for Windows, the desktop client may occasionally display a stuck "Thinking..." spinner after "All sub-agents finished" even though the backend synthesis has already completed (and is already visible in the Gemini mobile app).

This is a client-side stream re-sync bug in the Windows app rather than a `swarm.py` hang. Recommended steps:
1. Do not click the Stop button right away while the server may still be finalizing.
2. Click any other conversation in the left sidebar and then click back into your swarm conversation (or close and reopen Gemini Desktop) to force a clean state fetch from the server.
3. Open the local `.swarm/<run>/OVERVIEW.html` generated by `dashboard --html` to monitor live worker status, activity logs, and verified citations independently of the desktop spinner.

## Running Tests and Building the Skill Bundle

```bash
python tests/test_swarm.py
python scripts/build_skill.py
```

## Contributing and Extending swarm-in-gemini

`swarm-in-gemini` is built to be hacked on, extended, and improved by the community. Because the entire runtime lives in one zero-dependency Python file paired with clear markdown specifications, you can add presets, visualizers, or new backends in minutes.

Open contribution ideas (see the [Issues tab](https://github.com/kaguya-iroha168-24/swarm-in-gemini/issues) for labeled `good first issue` tasks):
- Preset swarm rosters in `examples/` (security audit, full-stack feature, documentation audit).
- Optional zero-dependency local HTML/TUI visualizer reading `.swarm/<run>/swarm.json` and `OVERVIEW.md`.
- Domain-specific reasoning profile presets in `swarm.py`.
- Additional workspace adapters (such as Jujutsu `jj` or container sandboxes) and optional SQLite WAL storage for ultra-high-concurrency runs.

Read [CONTRIBUTING.md](CONTRIBUTING.md) to get started. If `swarm-in-gemini` accelerates your workflow, star the repository and share your swarm rosters with the community.

## License

MIT License. Copyright (c) 2026 [kaguya-iroha168-24](https://github.com/kaguya-iroha168-24). See [LICENSE](LICENSE) for full terms.
