SwarminG (v2.0)
Multi-Agent Swarm Skill for Gemini Skills and Gemini Tasks
Author: kaguya-iroha168-24
Repository: https://github.com/kaguya-iroha168-24/SwarminG
License: MIT

About the Name
SwarminG stands for Swarmin (many autonomous agents working together in
parallel) plus G (purpose-built for Gemini).

Installation in Gemini (Skills)
1. Open Gemini -> Skills -> Create / Upload skill.
2. Upload SwarminG.zip (contains SKILL.md, swarm.py, monitor.md, README.txt
   at the zip root).
3. Enable the swarming skill.

Usage in Gemini Chat
Trigger SwarminG whenever a task splits into parallel pieces, requires
multi-stage DAG pipelines, or benefits from independent verification:
- "@swarming high Refactor all 8 modules in parallel worktrees with 2 verifiers."
- "@swarming xhigh Audit auth and billing modules with 6 researchers and 2 reviewers."

Key Capabilities
- True wave-capped scheduler: prompts dispatches up to --wave (default 10)
  unblocked workers per wave in priority order (high -> normal -> low),
  leaving remaining workers waiting so Wave 2+ receives fresh board and KV
  context from Wave 1 (pass --all-waves to override).
- DAG dependencies (--depends-on a,b): downstream workers and verifiers
  auto-wake the moment upstream workers or groups post [done].
- Model pinning, reasoning levels, and hot-switching (models, model,
  reasoning): pin models and reasoning depth (auto, low, medium, high,
  xhigh), trigger via @swarming high / @swarming xhigh, and switch without
  killing or losing context.
- Safe Git workspaces (diff, land, kill): inspect diffs for share
  (git worktree) and branch (local git clone) workers, land via merge,
  cherry-pick, or patch (with --dry-run), and guard kill against
  discarding unlanded changes (unless --force).
- Rich context forking (--fork <member|coordinator>): snapshots brief,
  visible channel history, Git changes, scratch files, pins, and KV.
- Shared Blackboard (kv) and Pinned Decisions (pin): share contracts and
  key decisions cleanly without board bloat.
- Fault tolerance (check, recover/retry, stop): lenient JSON extraction,
  stale-job timeout detection, and cursor-preserving recovery.
- Atomic batch-add: create channels and a full DAG roster in one call.
- Live Overview Dashboard (dashboard/overview -> OVERVIEW.md) with
  outcome threads and auto-extracted Screenshot Timeline, plus
  compaction-proof summary (SUMMARY.md).
- Escalating Stall Monitor (monitor [--post]): detects timeouts, unread
  posts, unaddressed posts, deadlocks, and escalates unanswered @mentions.

CLI Reference (swarm.py)
Core Lifecycle:
- swarm.py init --title "..." [--wave 10] [--max-turns 25] [--stale-minutes 20] [--default-model default] [--default-reasoning auto]
- swarm.py title --title "..."
- swarm.py add --name <name> --brief "..." [--n K | --tasks ...] [--channels c1] [--workspace inherit|share|branch] [--fork <member|coordinator>] [--model <m>] [--reasoning auto|low|medium|high|xhigh] [--priority high|normal|low] [--depends-on a,b]
- swarm.py batch-add --file roster.json | --json '{...}'
- swarm.py status
- swarm.py next
- swarm.py prompts [--wave N] [--agents a,b] [--all-waves]
- swarm.py check [--stale-minutes N]
- swarm.py recover --all-missing | --stale | --job <id> (alias: retry)
- swarm.py collect
- swarm.py stop [--name <worker|group|all>]
- swarm.py kill --name <name|group> [--by <actor>] [--reason "..."] [--force] [--keep-branch]

Models and Reasoning:
- swarm.py models [--all] [--add <id> --label "..."]
- swarm.py model --name <worker|group|all|coordinator> --model <id> [--reasoning <lvl>] [--reason "..."] [--notify]
- swarm.py reasoning --name <worker|group|all|coordinator> --level <auto|low|medium|high|xhigh> [--reason "..."] [--notify]

Git Workspaces:
- swarm.py diff --name <worker> [--stat]
- swarm.py land --name <worker> [--strategy merge|cherry-pick|patch] [--dry-run] [--no-autocommit]

Board, Channels, Pins, and Shared KV:
- swarm.py channel create|list|subscribe|unsubscribe|archive ...
- swarm.py post [--from <member>] [--to @target] [--channel <ch>] --text "..."
- swarm.py read [--since 0] [--tail N] [--seq 4,6] [--grep pat] [--channel "*"|<ch>] [--as <member>] [--status] [--json]
- swarm.py pin add|list|remove ...
- swarm.py kv set|get|list|delete ...

Monitoring, Planning, and Visibility:
- swarm.py monitor [--stale-minutes N] [--post]
- swarm.py plan --goal-title "..." --goal-line "..." --tasks-json '...' --threads-json '...' [--show]
- swarm.py dashboard (alias: overview -> writes OVERVIEW.md)
- swarm.py summary (writes compaction-proof SUMMARY.md)
