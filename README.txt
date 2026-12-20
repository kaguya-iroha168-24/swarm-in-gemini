swarm-in-gemini (v1.1.0)
Multi-Agent Swarm Skill for Gemini Skills and Gemini Tasks
Author: kaguya-iroha168-24
Repository: https://github.com/kaguya-iroha168-24/swarm-in-gemini
License: MIT
Disclaimer: Unofficial community project; not affiliated with or endorsed by Google.

Installation in Gemini (Skills)
1. Open Gemini -> Skills -> Create / Upload skill.
2. Upload swarm-in-gemini.zip (contains SKILL.md, swarm.py, monitor.md, README.txt at the zip root).
3. Enable the swarm-in-gemini skill.

Usage in Gemini Chat
Trigger swarm-in-gemini whenever work splits into parallel pieces, requires multi-stage DAG pipelines, or benefits from independent blind verification:
- "@swarm-in-gemini high Refactor all 8 modules in parallel worktrees with 2 verifiers."
- "@swarm-in-gemini xhigh Run a blind security audit with 4 reviewers and synthesize findings."

Key Capabilities (v1.1.0, Python 3.9+ stdlib only)
- Hybrid per-worker specialist skills (--skills / --skills-dir / skills list) compatible with standard SKILL.md folders plus 4 built-in skills (ui-ux, backend-api, academic-research, security-audit).
- Strict anti-hallucination evidence/citation gates (--require-evidence off|any|code|research) rejecting unverified or placeholder citations and auto-escalating reasoning on retry.
- Cross-OS exclusive state_lock() (fcntl / msvcrt / O_EXCL) + atomic replace.
- Non-destructive land --dry-run via git merge-tree --write-tree and pre-land gates (clean-base guard, sensitive-path deny-list, conflict-marker scan, --check-ast, --verify-cmd, empty-diff guard).
- Fenced lease_id and attempt-versioned worker outputs (inbox/<name>_t<turn>_a<attempt>.json).
- Post-land kill guard tracking stored repo_root and landed_commit (including helper-kill guard in collect).
- DFS DAG cycle detection at add / batch-add.
- Loop-breaker (max_pair_exchanges, max_identical_failures) and run budget circuit breaker (max_total_turns, max_waves).
- Bors/Refinery-style bisecting land-queue --bisect [--parallel-gates].
- Append-only SHA-256 audit ledger (audit.jsonl + audit --verify).
- Built-in 1-command presets (preset list / preset apply: refactor, security-audit, fullstack, deep-research, academic-paper, docs).
- Hard file-ownership guard (--owns / claim) enforced on dispatch and land, executable [done] postconditions (--expect-files, --check-cmd) with error injection and reasoning auto-escalation, and clickable Subagent Inspector Drawer in OVERVIEW.html (dashboard --html) with 5s auto-refresh.
- Blind-review channels (channel create --blind / channel reveal), optional allow_mentions ACL, and live model discovery (models --discover).
- Model pinning, reasoning effort levels (auto, low, medium, high, xhigh), warm context forking, shared KV & pins, live Overview dashboard, and escalating stall monitor.

CLI Reference (swarm.py)
- swarm.py init --title "..." [--wave 10] [--default-model default] [--default-reasoning auto]
- swarm.py add --name <name> --brief "..." [--n K | --tasks ...] [--channels c1] [--workspace inherit|share|branch] [--fork <member|coordinator>] [--model <m>] [--reasoning auto|low|medium|high|xhigh] [--priority high|normal|low] [--depends-on a,b] [--allow-mentions a,b]
- swarm.py batch-add --file roster.json | --json '{...}'
- swarm.py status | next | prompts [--override-budget] | check | recover | collect | stop | kill [--force]
- swarm.py diff --name <worker> [--stat]
- swarm.py land --name <worker> [--dry-run] [--verify-cmd "<cmd>"] [--check-ast]
- swarm.py land-queue --names a,b,c [--verify-cmd "<cmd>"] [--check-ast] [--bisect] [--parallel-gates]
- swarm.py channel create [--blind] | reveal | list | subscribe | unsubscribe | archive
- swarm.py post | read | pin | kv | models [--discover] | model | reasoning
- swarm.py audit [--verify] | monitor [--post] | plan | dashboard | summary
