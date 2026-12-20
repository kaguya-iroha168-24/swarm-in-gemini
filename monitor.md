# Swarm Stall Monitor Rules (v1.1.0)

This specification defines how `swarm.py monitor` detects stalls, loop-breaker halts, stuck jobs, deadlocks, and repeat escalations across the board and roster.

## When Is a Swarm Stalled?

The swarm is stalled when:
1. The coordinator has **not** posted a `[done] ...` completion line (with no `@mentions`), AND
2. Live non-system workers remain (not all killed), AND
3. One of the following holds:
   - Any live worker has been halted by the loop-breaker (`max_identical_failures`), OR
   - One or more `working` jobs have exceeded `stale_minutes` (default `20` min) with no output file (**stuck job timeout**), OR
   - Nobody is currently `working` AND no unblocked pending wakeups are waiting for `prompts`.

If active non-stale workers are `working`, or unblocked workers have pending wakeups ready for `prompts`, `monitor` reports `OK`.

## Stall Causes & Diagnostic Messages (Ranked)

0. **Loop-breaker halted worker(s)**
   - A worker hit `max_identical_failures` (default `3`) repeated failures.
   - Output: `@coordinator [stall] loop-breaker halted worker(s): <name> (<reason>).`

1. **Stuck working job timed out**
   - A dispatched job has no output file after `stale_minutes` (override with `--stale-minutes N`).
   - Output: `@coordinator [stall] working job(s) timed out with no output: <job_id> (<agent>). Run \`recover --stale\`.`

2. **Loop-guard paused ping-pong pair(s)**
   - Two workers exchanged `>= max_pair_exchanges` (default `8`) consecutive non-`[done]` posts without resolving.
   - Output: `@coordinator [stall] loop-guard paused pair(s): <a><-><b>.`

3. **A result went to nobody**
   - A non-coordinator post arrived after `coordinator.last_read_seq` with **no** `@mention` targets at all (not even `@coordinator`).
   - Output: `@coordinator [stall] #<seq> (<member>) addressed to nobody; everyone is waiting.`

4. **The coordinator ended its turn with unread posts**
   - Worker posts (including `@coordinator` posts) exist after `coordinator.last_read_seq`.
   - Output: `@coordinator [stall] unread post(s) #<seq1>, #<seq2> since your last read.`

5. **An `@mention` went unanswered (with automatic repeat escalation)**
   - An unblocked `waiting` or `stopped` member was named after its `last_post_seq` and has not posted since.
   - First alert: `@<member> [stall] #<seq> is for you (unanswered).`
   - Repeat alert: `@coordinator [stall] @<member> has not answered #<seq> (escalated after <N> checks).`

6. **Dependency deadlock / unsatisfied `--depends-on`**
   - Live workers remain blocked on `--depends-on` targets while nobody is active.
   - Output: `@coordinator [stall] dependency deadlock/wait: <worker> blocked by <deps>.`

7. **Stalled non-main channel**
   - A non-archived area channel has posts and live subscribers who have not posted `[done]`, yet nobody is active.
   - Output: `@coordinator [stall] channel #<channel> (<undone_subs>) waiting since #<seq>.`

8. **All live workers `[done]`, awaiting coordinator closure**
   - Every live worker posted `[done]` and coordinator has not yet posted final `[done] <summary>`.

9. **Waiting with no active work**
   - Fallback stall message citing the latest `#seq`.

## Auto-Posting Alerts & Dormancy

Pass `--post` to `swarm.py monitor --post` to post a `[stall]` alert onto `#main`.
The monitor reports `DORMANT` when the coordinator posted `[done] <summary>` (with no `@mentions`), or when no live workers remain.
