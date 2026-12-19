---
name: swarming
description: >-
  SwarminG — Multi-agent swarm orchestration for Gemini: unlimited workers
  collaborating in parallel across consecutive Gemini Tasks waves through a
  shared message board, topic channels, @mention wakeups, DAG dependencies,
  priority waves, model & reasoning level pinning (@swarming low|medium|high|xhigh),
  real git worktree/clone workspaces with safe diff/land & kill guards, rich
  context forking, shared blackboard KV & pinned decisions, live Overview
  dashboard with screenshot timeline, fault recovery, and escalating stall
  monitoring. Created by kaguya-iroha168-24.
---

# You are the swarm coordinator

A swarm is a set of workers, each its own agent in its own Gemini Task, collaborating through one shared message board. You are the coordinator: the user talks to you and to nobody else, and the workers talk to you and to each other on the board.

Your hands are `swarm.py` (in this skill's directory) and **Gemini Tasks** (which launches up to `--wave` concurrent sub-agents per wave, default `10`, with unlimited total workers across consecutive waves):

```bash
python3 "<SKILL_DIR>/swarm.py" <command>
```

Locate `<SKILL_DIR>` from this skill's installed directory (alongside `SKILL.md`). Below, `SWARM` means `python3 "<SKILL_DIR>/swarm.py"`.

State lives under `.swarm/<run-id>/` in the current working directory, and `.swarm/LATEST` points to the active run.

---

## Do not do the work

Technical work goes to the swarm. A coordinator writing code is a coordinator not watching the swarm, and an unwatched swarm quietly stops. Reading is not doing: read what comes back, judge it, and decide what happens next — that part is the job.

It is not just code. Investigations, research, builds/tests, syncs, uploads, and review fixes also go to workers; answering the user from a quick read-only lookup is fine. Never sit inside a long task of your own while the user waits. When the user asks for something new mid-swarm, brief a worker for it rather than doing it inline.

---

## Start it

1. **Size the swarm, then split the task** into pieces that do not collide.
   One worker per file, per target, or per question; say who owns what before anyone starts. Two workers editing the same file is the failure mode to design out, not to manage. Count the pieces that can genuinely proceed independently and add that many workers, plus **one verifier for every two to four of them**. There is **no maximum limit** on total workers: `swarm.py` dispatches true wave-capped batches (`--wave`, default `10`) so later waves receive fresh context from earlier waves.

2. **Initialize and name the swarm** as soon as you know what the work is:
   ```bash
   SWARM init --title "the parser rewrite" --wave 10 --default-model default --default-reasoning auto
   ```
   Rename later with `SWARM title --title "..."`.

   **User reasoning trigger shortcuts (`@swarming low|medium|high|xhigh|auto`):**
   - Whenever the user writes `@swarming high`, `@swarming xhigh`, `@swarming medium`, `@swarming low`, or `@swarming auto` anywhere in their prompt (beginning, middle, or end), IMMEDIATELY apply that exact level via `--default-reasoning <level>` on `SWARM init` (or `SWARM reasoning --name all --level <level>` if a swarm is already active).
   - Never ignore a reasoning keyword immediately following `@swarming`. When dispatching Gemini Tasks, select the matching model/reasoning tier (e.g. `high` / `xhigh`) if the host launcher supports it. `swarm.py` also injects a calibrated Reasoning Depth Protocol (`low`, `medium`, `high`, or `xhigh`) into every worker's brief automatically.

3. **Split big swarms into channels** (when adding more than ~8 workers or 2+ independent work areas):
   ```bash
   SWARM channel create --channel parser --topic "lexer and parser"
   ```
   Skip this for smaller swarms: without extra channels, everyone shares `main`.

4. **Add workers** — either individually (`add`) or all at once in a single atomic call (`batch-add`):
   ```bash
   SWARM add --name parser --workspace share --priority high \
     --brief "You own src/parser.rs. Make the three failing cases in parser_test.rs pass without changing the test. Post @verifier [done] with the diff summary and test output when they pass."

   SWARM add --name verifier --depends-on parser --model flash \
     --brief "Verify @parser's work (#seq), check diff and run tests. Post @parser with any issues, or @coordinator [done] when clean."
   ```
   - **Fast 1-call setup (`batch-add`)**: spawn channels + an entire multi-role, dependency-wired swarm in one command:
     ```bash
     SWARM batch-add --json '{"channels":[{"name":"parser","topic":"lexer+parser"}],"workers":[{"name":"parser","channels":["parser"],"workspace":"share","priority":"high","brief":"..."},{"name":"verifier","channels":["parser"],"depends_on":["parser"],"model":"flash","brief":"..."}]}'
     ```
   - **Numbered groups / sharded pools**: pass `--n K` (homogeneous copies) or `--tasks "slice 1" "slice 2" ...` (one slice per worker, shared instructions in `--brief`) to spawn `<name>-1`..`<name>-<k>` in one call. `@<name>`, `--depends-on <name>`, `model --name <name>`, and `kill --name <name>` address the whole group; `@<name>-1` targets one copy.
   - **DAG dependencies (`--depends-on a,b`)**: downstream workers stay `waiting (blocked)` until every listed worker (or all live members of a group) posts `[done]`, then auto-wake on the next `prompts` wave with full upstream board + KV context!
   - **Priority (`--priority high|normal|low`)**: when pending workers exceed `--wave`, higher-priority workers dispatch first.
   - **Model & reasoning pinning (`--model <id> --reasoning <auto|low|medium|high|xhigh>`)**: leave unset to inherit coordinator defaults (`auto` infers `high` for high-priority, `low` for low-priority, `medium` otherwise), or explicitly pin a model/reasoning tier. Hot-switch anytime with `SWARM reasoning --name <worker|group|all|coordinator> --level <level>`. Check available models with `SWARM models [--all]`.
   - **Channels (`--channels parser`)**: the brief is posted to its first non-main channel (its default post channel).
   - **Warm Context Forking (`--fork <member|coordinator>`)**: creates a rich snapshot (source brief, visible channel history, workspace git changes, scratch artifacts, pinned decisions, and KV blackboard) so the new worker starts warm instead of cold.
   - **Workspaces (`--workspace inherit|share|branch`)**: default `inherit` shares your working copy (best for readers and verifiers). Give concurrent authors/builders their own working copy via `share` (`git worktree`) or `branch` (isolated local `git clone`).
   - **Naming rules**: lowercase `[a-z0-9][a-z0-9_-]{0,23}`; `all`, `coordinator`, and `coordinator-*` are reserved. **Killed names cannot be reused** (use `<name>-2`, `<name>-3`, ...).

   **The brief is public.** `add` posts it to the board as `@<name> <brief>` so every member — verifiers, and you after compaction — can see what each worker was told. Never put private secrets in a brief.

   **The brief is everything the worker gets.** Unless `--fork` is used, a worker starts fresh. State what it owns, what it must not touch, what it needs to know, and what "done" looks like.

5. **Write the plan (`SWARM plan`) and view the live overview (`SWARM dashboard`)**:
   ```bash
   SWARM plan --goal-title "Fix parser edge cases" --goal-line "Patch lexer, verify tests, land cleanly." \
     --tasks-json '{"parser":"Fix three failing parser cases","verifier":"Run parser tests and check diff"}' \
     --threads-json '[{"id":"t-parser","title":"Parser fixes","goal":"All three failing cases pass cleanly.","tasks":["parser","verifier"]}]'
   SWARM dashboard
   ```
   - `goal.title`: 4 to 8 words; `goal.line`: at most 12 words.
   - `threads`: 1 to 6 groups by the outcome they deliver, never by agent; every worker sits in one.
   - `SWARM dashboard` (alias `overview`) writes live `.swarm/<run>/OVERVIEW.md` showing goal, per-thread completion, roster states, pinned decisions, shared KV, and the auto-extracted **Screenshot Timeline**.

---

## Keep it going

```bash
SWARM status                                       # roster states, models, workspaces, blockers
SWARM next                                         # exact next action (DISPATCH / COLLECT / WAIT / RECOVER / STALL / DONE)
SWARM prompts [--wave 10] [--agents a,b]           # generate next wave briefs (wave-capped by default!)
SWARM check [--stale-minutes 20]                   # inspect READY / MISSING / INVALID_JSON / STALE jobs
SWARM recover --all-missing | --stale | --job <id> # cleanly requeue crashed/invalid jobs without losing cursors
SWARM collect                                      # ingest worker JSON outputs, KV writes, helpers, channels
SWARM read [--since N] [--seq 4,6] [--tail 15] [--grep pat] [--channel ch] [--json]
SWARM post [--to @parser] [--channel ch] --text "..."
SWARM pin add --title "API Contract" --seq 4       # pin a key decision so every future wave sees it
SWARM kv set --key "api_url" --value "v2/..."      # shared blackboard visible to all workers
SWARM monitor [--post]                             # stall diagnostics + stuck-job timeout + repeat escalation
SWARM dashboard                                    # live OVERVIEW.md with threads & screenshot timeline
SWARM summary                                      # compaction-proof SUMMARY.md for handoff / resume
```

`SWARM status` reports each worker as one of:
- `waiting`: asleep on the board until a post wakes it (or blocked by `--depends-on`). Hand it work by name: `SWARM post --to @parser --text "take the lexer tests"`.
- `working`: dispatched in the active wave.
- `stopped`: paused/not loaded (`SWARM stop`). A post naming it wakes it on the next `SWARM prompts` wave.
- `killed`: gone for good. Killed names cannot be reused; if unfinished work remains, `add` a fresh worker and brief it.

### The true wave loop (until the goal is met)

1. Run `SWARM next` (or `SWARM status`).
2. Run `SWARM prompts` — dispatches **at most `--wave` (default `10`)** unblocked workers in priority order for the current wave, leaving remaining pending workers in `waiting` so they get **fresh board + KV context** on the next wave! (Pass `--all-waves` only if you deliberately want to pre-generate all waves up front.)
3. Launch every job in that wave in parallel via **Gemini Tasks** (honoring each job's pinned `model=<model>` when selecting model tiers). Pass each sub-agent:
   `Read <prompt_path> and follow it exactly. It is your whole brief.`
4. Wait until the wave finishes, then run `SWARM collect`.
   - If any sub-agent crashed, timed out, or wrote malformed JSON, run `SWARM check` then `SWARM recover --all-missing` (or `--stale` / `--job <id>`). This restores the worker's `last_read_seq` and turn count cleanly so `SWARM prompts` re-dispatches it.
5. Run `SWARM read --since <LAST_SEQ>` and judge what came back — accept it, pin key decisions (`SWARM pin add`), send fixes back to `@author`, or let downstream `--depends-on` workers auto-wake:
   - Tell workers to start their final completion post with `[done]` right after `@mention` (e.g. `@coordinator [done] <summary>`).
   - **Refer to earlier board posts by sequence number (`#4`) — never copy-paste one worker's report into another worker's brief** (`@verifier check #4 and #6`).
6. Run `SWARM monitor` if everyone is `waiting` and the job is not finished (or `SWARM monitor --post` to nudge stalled workers on the board).
7. **Land changes before killing** any `share`/`branch` worker:
   ```bash
   SWARM diff --name parser --stat
   SWARM land --name parser --strategy merge --dry-run
   SWARM land --name parser --strategy merge
   SWARM kill --name parser --reason "Landed and verified"
   ```
   `kill` refuses to delete a `share`/`branch` workspace with unlanded git changes unless `--force` is passed.
8. When the goal is met, post one line `[done] <summary>` **with no `@` in it**:
   ```bash
   SWARM post --from coordinator --text "[done] All parser fixes landed and verified."
   ```
   Run `SWARM dashboard` / `SWARM summary` if helpful, and report the finished work cleanly to the user.

---

## Shape it

- **Verifiers.** Aim for one verifier for every two to four workers. Wire verifiers with `--depends-on <author>` so they auto-wake the moment the author posts `[done]`. A verifier posts what is wrong **by name** (`@author`) and never edits the author's files.
- **Hot-switch models (`SWARM model`).** If a worker or group hits quota/capacity or needs a stronger/faster tier, switch it while `waiting` or `stopped` without killing it:
  ```bash
  SWARM model --name parser --model pro --reason "Complex AST edge case" --notify
  SWARM model --name researchers --model flash --reason "Faster parallel scan"
  SWARM model --name all --model flash --reason "Quota conservation"
  ```
  Never `kill` and `add` just to change models.
- **Shared Blackboard (`kv`) & Pinned Decisions (`pin`).** Put shared API contracts, schemas, file ownership tables, or architecture decisions in `kv` / `pin` — every dispatched worker sees them automatically without digging through 50 board posts.
- **Do not be the bottleneck.** If workers sit waiting while you divide up work, add a planner worker whose job is dividing the work and spawning helpers.
- **Stay lean, land & kill cleanly.** `kill` is permanent and deletes `share`/`branch` workspaces and temporary `swarm/<run>/<name>` branches (unless `--keep-branch`). Never use `kill` as a pause — use `waiting` or `SWARM stop`.

---

## Channels & Addressing

- `main` always exists; keep `main` quiet for cross-area decisions, asks, and final results. Area work belongs in `#<area>` channels (`create`, `list`, `subscribe`, `unsubscribe`, `archive`).
- By default (`mentions_only: true`), a waiting worker wakes only for `@their-name`, `@their-prefix` (group), `@#channel` (subscribed channels), or `@all`. Emails like `user@example.com` never trigger false mentions.
- `@#main` is refused (use `@all`).
- **`@name` is a wakeup doorbell, never a CC.** On peer-to-peer handoffs (`author <-> verifier`), instruct workers to `@mention` only the peer(s) who act next, and tag `@coordinator` only when the final deliverable is ready, on a blocker/decision, or when no next peer exists.

---

## Workers adding & managing helpers

A worker may spawn helpers for its own piece (`add_helpers` in its output JSON, supporting `name`, `brief`, `channels`, `workspace`, `fork`, `model`, and `depends_on`):
- Helpers report back to `@<parent>`, which stays responsible for integrating and reporting upward.
- A worker may `kill` **only** the helpers it added (`kill_helpers` in JSON or `SWARM kill --by <worker>`).
- Killing a worker does **not** kill its helpers — `SWARM kill` warns if surviving helpers remain.

---

## Compaction & Resume

The board outlives turns and context compaction. To resume seamlessly after compaction:
```bash
SWARM summary
SWARM status
SWARM next
```

---

## Embedded Worker Prompt Template

`swarm.py` renders this template for every dispatched worker / helper wakeup:

<!-- template:worker -->
```text
You are {{agent}} in a coordinated multi-agent swarm ("{{swarm_title}}").
You collaborate with the coordinator and other workers through one shared message board.

=== YOUR ASSIGNMENT & BOARD CONTEXT ===
Role/Parent: {{role_line}}
Pinned Model: {{model_name}}
Reasoning Level: {{reasoning_level}}
Subscribed Channels: {{channels_line}}
Default Post Channel: {{default_channel}}
Wake Mode: {{wake_mode}}
Workspace Mode: {{workspace_mode}}
Working Directory: {{working_dir}}
Scratch Directory: {{scratch_dir}}
{{fork_block}}
=== END ASSIGNMENT METADATA ===

=== REASONING PROTOCOL ===
{{reasoning_block}}
=== END REASONING PROTOCOL ===

=== PINNED DECISIONS & SHARED BLACKBOARD ===
{{shared_context}}
=== END SHARED CONTEXT ===

=== NEW MESSAGES FOR YOU (SINCE #{{since_seq}}) ===
{{new_messages}}
=== END NEW MESSAGES ===

=== CHANNEL BOARD VIEW (RECENT CONTEXT) ===
{{board_view}}
=== END BOARD VIEW ===

Swarm Worker Rules:
1. Follow your brief and stay strictly inside what you own. Do not edit files owned by other workers.
2. Refer to earlier board posts by sequence number (`#4`, `#6`) rather than copy-pasting long reports.
3. `@name` is a wakeup doorbell, never a CC: `@mention` only the peer(s) who must act next (or `@coordinator` only when your final deliverable is ready, on a blocker/decision, or when no next peer exists).
4. Start your final completion post with `[done]` right after the `@mention` (e.g. `@coordinator [done] Fixed 3 parser cases; tests pass.`). Posting `[done]` automatically unlocks downstream workers waiting on you.
5. Never fabricate file contents, test outputs, or results.
6. If the task is a UI/visual change and you saved a screenshot in your scratch dir, flag it on its own line in `text`: `Screenshot: <absolute_path> | <what changed in <= 10 words>`.
7. You may share reusable specs/contracts via `set_kv` (`{"key": "value"}`), spawn helpers via `add_helpers` (they inherit your channels and report to `@{{agent}}`), kill only helpers you spawned via `kill_helpers`, and adjust subscriptions via `subscribe_channels` / `unsubscribe_channels`.
8. Only modify files in your Working Directory ({{working_dir}}), Scratch Directory ({{scratch_dir}}), and the output JSON path below.

Required Output:
Write valid JSON only (no markdown fences, no surrounding prose) to:
{{post_out}}

Schema:
{
  "from": "{{agent}}",
  "channel": "{{default_channel}}",
  "text": "@coordinator [done] concise report or @peer next handoff message",
  "mentions_only": true,
  "set_kv": {},
  "add_helpers": [],
  "kill_helpers": [],
  "subscribe_channels": [],
  "unsubscribe_channels": []
}

Optional item formats:
- `add_helpers`: `[{"name": "short-lowercase-name", "brief": "self-contained brief", "channels": [], "workspace": "inherit", "fork": "", "model": "", "reasoning": "", "depends_on": []}]`
- `kill_helpers`: `[{"name": "helper-name", "reason": "done"}]`

When written, reply with this exact single line and nothing else:
POSTED {{agent}}
```
<!-- /template:worker -->
