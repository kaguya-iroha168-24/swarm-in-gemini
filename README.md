![SwarminG](assets/banner.jpg)

# SwarminG

Multi-agent swarm orchestration built specifically for Gemini Skills and Gemini Tasks. Zero external dependencies. Unlimited workers. Real Git isolation.

Created by [kaguya-iroha168-24](https://github.com/kaguya-iroha168-24).

## Why the Name SwarminG

SwarminG combines two ideas into one word:

- **Swarmin**: Many specialized agents working together in parallel as a coordinated swarm, communicating through a shared message board, topic channels, and dependency graphs.
- **G**: Purpose-built from the ground up for **Gemini**, turning Gemini Skills and Gemini Tasks into a full multi-agent engineering runtime.

## Why SwarminG Exists

Single-agent prompts hit a ceiling fast on large refactors, multi-module features, and deep audits. SwarminG turns Gemini into a coordinator that delegates work to unlimited specialized workers across consecutive parallel waves, enforces file ownership, isolates edits in real Git worktrees or clones, and verifies every deliverable before landing changes back to your repository.

Everything runs on Python 3 standard library only (Python 3.9+ on Linux, macOS, and Windows). No pip installs, no external servers, no fragile setup.

## Core Capabilities

### Unlimited Parallel Workers with True Wave Scheduling
`swarm.py` dispatches up to `--wave` concurrent Gemini Tasks per wave (default 10, no upper cap on total workers). Unlike naive batching that freezes prompts upfront, SwarminG is truly wave-capped: Wave 2 workers stay in `waiting` until Wave 1 completes, so every subsequent wave receives fresh board messages, shared contracts, and newly spawned helpers.

### Reasoning Depth Control (`@swarming low|medium|high|xhigh|auto`)
Tag your prompt with `@swarming high` or `@swarming xhigh` (or pin per-worker with `--reasoning`) to control reasoning depth across the entire swarm or individual specialists. `auto` mode assigns `high` to high-priority architects and verifiers, `low` to fast scanners, and `medium` to standard builders. You can hot-switch reasoning or models mid-run without killing workers or losing context.

### DAG Dependencies and Priority Queues
Wire pipelines cleanly with `--depends-on`. Verifiers, integrators, or downstream builders stay cleanly blocked until every upstream worker or group posts `[done]`, then wake up automatically on the next wave ordered by `--priority` (`high`, `normal`, `low`).

### Real Git Workspaces with Safe Landing and Kill Guards
Give concurrent authors isolated working copies via `--workspace share` (`git worktree`) or `--workspace branch` (local `git clone`), while readers and verifiers stay lightweight on `inherit`. Inspect work with `diff`, merge safely with `land --strategy merge|cherry-pick|patch [--dry-run]`, and rely on `kill` to refuse deleting unlanded Git changes unless `--force` is explicitly passed.

### Shared Message Board, Topic Channels, Pins, and Blackboard KV
Workers collaborate through a sequential message board (`#1`, `#2`, ...) with `main` and dedicated area channels. Addressing supports `@name`, `@group`, `@#channel`, `@coordinator`, and `@all` with email-safe parsing so addresses like `user@example.com` never trigger false wakeups. Pin critical architecture decisions (`pin`) and share live interface contracts (`kv` / `set_kv`) that are automatically injected into every worker brief.

### Fault Tolerance, Context Forking, Dashboard, and Escalating Monitor
- **Fault recovery**: Lenient JSON extraction recovers prose-wrapped outputs, and `recover` / `retry` restores cursors and turn counts cleanly if a sub-agent crashes or times out.
- **Warm context forking (`--fork`)**: New workers can inherit a rich snapshot of any member's or coordinator's brief, visible channel history, workspace Git changes, scratch files, pins, and KV state.
- **Live Overview Dashboard (`dashboard`)**: Generates `OVERVIEW.md` with goal tracking, per-thread completion, roster status, and an auto-extracted Screenshot Timeline.
- **Compaction-proof handoff (`summary`)**: Generates `SUMMARY.md` so the coordinator resumes cleanly after long sessions or context compaction.
- **Escalating Stall Monitor (`monitor`)**: Detects timed-out working jobs, unaddressed posts, unread coordinator messages, dependency deadlocks, and escalates repeated unanswered `@mentions`.

## Quick Start (Gemini Skills)

1. Download [`SwarminG.zip`](https://github.com/kaguya-iroha168-24/SwarminG/raw/main/SwarminG.zip) from GitHub Releases or this repository (or build it locally with `python scripts/build_skill.py`).
2. Open **Gemini**, go to **Skills**, and upload `SwarminG.zip`.
3. Enable the `swarming` skill and start delegating directly in chat:

```text
@swarming high Split this refactor across all 8 modules in parallel git worktrees, assign 2 verifiers that auto-wake when builders finish, and land all verified changes cleanly.
```

```text
@swarming xhigh Audit the authentication and payment modules with 6 parallel researchers and 2 adversarial reviewers, then produce a consolidated report.
```

## Quick Start (Local CLI)

Try a complete multi-channel DAG swarm in two commands using the included example roster:

```bash
python swarm.py init --title "Backend Refactor" --wave 10 --default-reasoning auto
python swarm.py batch-add --file examples/roster-refactor.json
python swarm.py status
python swarm.py prompts
```

## Architecture Overview

```text
User Chat
  |
  v
Coordinator (SKILL.md + swarm.py)
  |
  +-- .swarm/<run>/swarm.json      (roster, channels, DAG deps, pins, KV, jobs)
  +-- .swarm/<run>/board.md        (append-only sequential board #1, #2, ...)
  +-- .swarm/<run>/OVERVIEW.md     (live goal, outcome threads, screenshot timeline)
  +-- .swarm/<run>/SUMMARY.md      (compaction-proof handoff summary)
  +-- .swarm/<run>/worktrees/      (git worktree workspaces for --workspace share)
  +-- .swarm/<run>/clones/         (local git clones for --workspace branch)
  |
  v
Parallel Gemini Tasks Waves (default 10 per wave, unlimited total workers)
  |-- Architect (high reasoning) -> writes contract to set_kv -> [done]
  |-- Builders 1..N (git worktrees) -> auto-wake -> implement -> [done]
  +-- Verifiers (inherit) -> auto-wake -> test & review -> @coordinator [done]
```

## CLI Command Reference

### Lifecycle and Dispatch
- `swarm.py init --title "..." [--wave 10] [--max-turns 25] [--stale-minutes 20] [--default-model default] [--default-reasoning auto]`
- `swarm.py title --title "..."`
- `swarm.py add --name <name> --brief "..." [--n K | --tasks ...] [--channels c1] [--workspace inherit|share|branch] [--fork <member|coordinator>] [--model <m>] [--reasoning auto|low|medium|high|xhigh] [--priority high|normal|low] [--depends-on a,b]`
- `swarm.py batch-add --file roster.json | --json '{...}'`
- `swarm.py status`
- `swarm.py next`
- `swarm.py prompts [--wave N] [--agents a,b] [--all-waves]`
- `swarm.py check [--stale-minutes N]`
- `swarm.py recover --all-missing | --stale | --job <id>` (alias: `retry`)
- `swarm.py collect`
- `swarm.py stop [--name <worker|group|all>]`
- `swarm.py kill --name <name|group> [--by <actor>] [--reason "..."] [--force] [--keep-branch]`

### Models and Reasoning
- `swarm.py models [--all] [--add <id> --label "..."]`
- `swarm.py model --name <worker|group|all|coordinator> --model <id> [--reasoning <lvl>] [--reason "..."] [--notify]`
- `swarm.py reasoning --name <worker|group|all|coordinator> --level <auto|low|medium|high|xhigh> [--reason "..."] [--notify]`

### Git Workspaces
- `swarm.py diff --name <worker> [--stat]`
- `swarm.py land --name <worker> [--strategy merge|cherry-pick|patch] [--dry-run] [--no-autocommit]`

### Board, Channels, Pins, and Shared KV
- `swarm.py channel create|list|subscribe|unsubscribe|archive ...`
- `swarm.py post [--from <member>] [--to @target] [--channel <ch>] --text "..."`
- `swarm.py read [--since 0] [--tail N] [--seq 4,6] [--grep pat] [--channel "*"|<ch>] [--as <member>] [--status] [--json]`
- `swarm.py pin add|list|remove ...`
- `swarm.py kv set|get|list|delete ...`

### Monitoring, Planning, and Dashboards
- `swarm.py monitor [--stale-minutes N] [--post]`
- `swarm.py plan --goal-title "..." --goal-line "..." --tasks-json '...' --threads-json '...' [--show]`
- `swarm.py dashboard` (alias: `overview`)
- `swarm.py summary`

## Repository Layout

- `SKILL.md`: Coordinator playbook and embedded worker prompt template for Gemini Skills.
- `swarm.py`: Zero-dependency Python 3 runtime powering all swarm state, Git workspaces, DAG scheduling, and monitoring.
- `monitor.md`: Stall detection, timeout, and repeat-escalation specification.
- `README.txt`: Compact reference packaged inside `SwarminG.zip`.
- `SwarminG.zip`: Pre-built skill bundle ready for direct upload to Gemini Skills.
- `examples/roster-refactor.json`: Sample multi-channel DAG swarm configuration for `batch-add`.
- `scripts/build_skill.py`: Reproducible packager that builds `SwarminG.zip`.
- `tests/test_swarm.py`: End-to-end automated test suite covering real Git worktrees, clones, DAG wakeups, recovery, and monitor escalation.

## Running Tests and Building the Skill Bundle

```bash
python tests/test_swarm.py
python scripts/build_skill.py
```

## Contributing and Extending SwarminG

SwarminG is designed to be hacked on, extended, and improved by the community. Because the entire runtime lives in a single zero-dependency Python file paired with clear markdown specs, you can contribute new capabilities in minutes.

Great areas for contributors right now:
- **Custom Roster Presets**: Add ready-to-use `examples/*.json` templates (security audit swarm, full-stack feature swarm, documentation swarm, migration swarm).
- **Web UI / TUI Visualizer**: Build an optional terminal or local HTML viewer that reads `.swarm/<run>/swarm.json` and `OVERVIEW.md` live.
- **Additional Workspace Backends**: Add Jujutsu (`jj`) or container-isolated workspace adapters alongside `git worktree` and `git clone`.
- **Reasoning Profiles**: Propose domain-specific reasoning protocols (for example security red-team, formal verification, or performance profiling).
- **Integrations**: Build adapters connecting `swarm.py` to other Gemini CLI runners or CI pipelines.

Read [CONTRIBUTING.md](CONTRIBUTING.md) to get started, open an issue, or submit a pull request. If SwarminG helps your workflow, star the repository and share your custom swarm rosters with the community.

## License

MIT License. Copyright (c) 2026 [kaguya-iroha168-24](https://github.com/kaguya-iroha168-24). See [LICENSE](LICENSE) for full terms.
