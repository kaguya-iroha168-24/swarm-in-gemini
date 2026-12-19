# Swarm Stall Monitor Rules (v2.0)

This specification defines how `swarm.py monitor` detects stalls, stuck jobs, deadlocks, and repeat escalations across the board and roster.

## When Is a Swarm Stalled?

The swarm is stalled when:
1. The coordinator has **not** posted a `[done] ...` completion line (with no `@mentions`), AND
2. Live non-system workers remain (not all killed), AND
3. Either:
   - One or more `working` jobs have exceeded `stale_minutes` (default `20` min) with no output file (**stuck job timeout**), OR
   - Nobody is currently `working`, AND no unblocked pending wakeups are waiting to be dispatched via `prompts`.

If active non-stale workers are `working`, or unblocked workers have pending wakeups ready for `prompts`, `monitor` reports `OK`.

## Stall Causes & Diagnostic Messages (Ranked)

When stalled, identify the root cause and cite exact `#seq` numbers, job IDs, and member names:

0. **Stuck working job timed out**
   - A dispatched job has no output file after `stale_minutes` (override with `--stale-minutes N`).
   - Output: `@coordinator [stall] working job(s) timed out with no output: <job_id> (<agent>). Run \`recover --stale\`.`

1. **A result went to nobody**
   - A non-coordinator post arrived after `coordinator.last_read_seq` with **no** `@mention` targets at all (no worker, no group, no `@#channel`, no `@all`, and **not** `@coordinator`).
   - Output: `@coordinator [stall] #<seq> (<member>) addressed to nobody; everyone is waiting.`

2. **The coordinator ended its turn with unread posts**
   - Posts from workers (including `@coordinator` posts) exist after `coordinator.last_read_seq` that have not been read/acted upon.
   - Output: `@coordinator [stall] unread post(s) #<seq1>, #<seq2> since your last read.`

3. **An `@mention` went unanswered (with automatic repeat escalation)**
   - An unblocked `waiting` or `stopped` member was named (`@name`, `@prefix`, `@#channel`, or `@all`) in a post with `#seq` greater than its `last_post_seq`, and has not posted since.
   - First alert: `@<member> [stall] #<seq> is for you (unanswered).`
   - Repeat alert (if already alerted for that same `#seq` with no movement): `@coordinator [stall] @<member> has not answered #<seq> (escalated after <N> checks).`

4. **Dependency deadlock / unsatisfied `--depends-on`**
   - Live workers remain blocked on `--depends-on` targets while nobody is working and no wakeups are pending.
   - Output: `@coordinator [stall] dependency deadlock/wait: <worker> blocked by <deps>.`

5. **Stalled non-main channel**
   - A non-archived area channel has posts and live subscribers who have **not** posted `[done]`, yet nobody is active.
   - Output: `@coordinator [stall] channel #<channel> (<undone_subs>) waiting since #<seq>.`

6. **All live workers `[done]`, awaiting coordinator closure**
   - Every live worker has posted `[done]`, and the coordinator has not yet posted final `[done] <summary>`.
   - Output: `@coordinator [stall] all <N> live worker(s) posted [done]; ready for coordinator \`[done]\` or follow-up (last post #<seq>).`

7. **Waiting with no active work**
   - Every live worker is `waiting` and none of the above match.
   - Output: `@coordinator [stall] all workers waiting with no active work; last post #<seq>.`

## Auto-Posting Alerts

Pass `--post` to `swarm.py monitor --post` to automatically post a detected `[stall]` diagnostic onto `#main` (which immediately wakes the named worker or coordinator on the next turn).

## Dormancy Conditions

The monitor reports `DORMANT` (no stall alert) when:
- The coordinator posted `[done] <summary>` (with no `@mentions`), OR
- No live workers remain in the roster.
