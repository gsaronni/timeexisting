# Phase 4 prompt for Claude Code

Paste this as the first message in a new Claude Code session at the repository root, with the venv active and `phase-3` tagged.

Written 10 December 2026; decisions settled on 17 December 2026 after step 0 (see its entry in `docs/logs.org`). Step 0 is done; the next session starts at step 1.

---

You are working on `timeexisting`. Read `CLAUDE.md`, `docs/logs.org` (every phase 3 entry, the post-tag releases v0.3.1 to v0.3.3 and the phase 4 step 0 entry in full) and `docs/timeexisting-roadmap.org` sections 2 to 9, 11, 12, 15, 16, 18 and 19 before doing anything. Then read the code this phase builds on: `ledger/replay.py`, `ledger/events.py`, `domain/schedule.py`, `domain/resolver.py`, `domain/week.py`, `domain/timeline_view.py`, `domain/day_start.py`, `config/models.py`, `config/loader.py`, the empty `calendar/` package, `cli.py` (the `--flag` handling) and `ui/panels/week.py`. Where spec and code disagree, the code and `logs.org` describe what exists and the spec is what you correct.

**Phase 4 scope: the 37h answer. A calendar of holidays and leave, day flags persisted in the ledger, credited time derived from the typed timeline, the week and lifetime balances, `projected_end` and drift, the recovery estimate, the absence classification rules of section 7, and the classification queue with its `c` key and the downtime prompt. No power actions, no countdown, no `z`, no Teams (phase 5). No `te stats` and no histograms (phase 6). No `te edit` (phase 7): a correction in this phase is a `classify` event written by the queue, nothing else. No notifications and no new grimdark content beyond the strings these features need (phase 8). No Fedora backend; issue #28 stays deferred. `te` never requires elevation.**

## Ground rules

- Work in small, reviewable steps. After each step run `ruff format .`, `ruff check .` and `pytest`, show me the result, and stop for review. One concrete step at a time. Full replacement files, not fragments. I commit between steps; you never commit and never run git.
- Every step ends with a number I can verify: a test count, a balance in `hh:mm:ss`, a credited minute count for a day I remember.
- The repository is public. No real hostname, username, path, ledger line, employer name or real calendar entry goes into any committed file. Fixtures are synthetic. `examples/calendar.toml` uses invented leave.
- `domain/` and replay stay pure: no I/O, no clock, no platform imports. Extend the architecture test to every new pure module (`domain/credit.py`, `domain/balance.py`, `domain/classify.py`, the pure half of `calendar/`).
- Aware UTC for storage and arithmetic; local dates only for deciding which day an instant belongs to, through `display.timezone`. A test proves that 25 October 2026 (DST end, a 25-hour Sunday) and 29 March 2026 (DST start) do not move a balance.
- The ledger is append-only and transition-only. New event kinds are additive at schema version 1 if the reader already tolerates them; if not, tell me before changing anything. Phase 2 and phase 3 shards must keep replaying to the same timeline.
- Governing rule, from section 8, now with money on it: the tracker may lose credit but never invents it. Unobserved time is not credited until the user answers for it.

## Decisions for this phase

Settled on 17 December 2026 from the step 0 figures.

1. **The lifetime balance's opening.** Section 9 says lifetime counts from 1 September 2026, but the ledger holds trustworthy presence only from the phase 3 install; phase 2 days replay as `unevidenced` and would credit nothing, a false deficit of weeks. A `[balance]` config table holds `opening_date` (the first day the ledger is trusted) and `opening` (a signed duration the user states for everything before it). Days before `opening_date` are never derived. On the work laptop `opening_date = 2026-10-29`, the first day from which every working day has observed presence and no legacy shape, and `opening = "+0h00m"`. Both values live in the user's `config.toml`, never in a committed file. `opening` is signed (`"+1h30m"`, `"-0h45m"`), so it needs a signed parser beside `parse_duration`, which takes no sign.
2. **Inferred presence credits.** `inferred` presence is reconstructed from the System and Winlogon logs or carried across a sub-micro restart, which is not invention. Only `downtime` while unlocked is withheld, queued as `unknown` until answered. This settles the section 18 row on restart strictness: the 53-minute inferred run after a restart credits. The viewer still renders inferred credit differently. Step 0: 210 inferred minutes against 13380 observed over seven weeks.
3. **Presence outside the credit window is asked about, once per day.** All presence on a working day outside `credit.earliest` to `credit.latest` (07:00 to 19:00), the night window included, stays uncredited until answered and makes one queue entry for that day. A "work" answer credits that day's presence outside the window; any other answer leaves it uncredited and takes it off the queue. This replaces the section 4 clamp table's "displayed, never accrued" for `earliest_credit` and `latest_credit` and its "asked about once" for the night window. Weekend presence credits nothing and is not asked about. Step 0: 11 working days from 29 October with presence outside the window, 1200 minutes after 19:00, 387 in the night window, 15 before 07:00.
4. **Classification runs on merged absences.** On the work laptop a lock is followed by sleep within about 31 seconds, so the raw `away` interval is almost never the absence: at step 0, 680 of 691 raw `away` intervals in the credit window were under 10 minutes. An absence is a maximal run of `away`, `asleep`, `off` and `unevidenced` intervals between two `present` intervals on the same local day, clipped to the credit window. `downtime` breaks a run and is classified on its own.
5. **No short-logon rule.** Step 0 found no day in prod where a presence under 15 minutes was followed by over 30 minutes of absence before 09:00; the 28 October 07:01 case came from the dev ledger, before prod ran phase 3. The section 18 row closes as "not observed in prod".

## Step 0: ledger evidence (read-only), done

Done on 17 December 2026; the aggregates and the decisions are in its `docs/logs.org` entry. For the record, what it asked:

Replay the prod ledger (read-only, from its platform directory; never the dev `.devstate`) from the first phase 3 `collector_start` to today. Report, per ISO week, aggregate tables only, no ledger lines:

- Working days covered, and the first day from which every working day has observed `present` time and no legacy shape. That is the candidate `opening_date`.
- Per working day: `present` observed and inferred, `away`, `downtime` while the last known session was unlocked, presence before 07:00, after 19:00 and in the night window, all in minutes.
- Every `away` interval inside the credit window, bucketed by section 7's thresholds (under 10m, 10 to 25, 25 to 35, 35 to 55, 55 to 65, over 65, first to overlap 11:00 to 11:30), so we see how many would reach the queue per week. Reported both raw and as merged absences (decision 4).
- The days where the start came from a short logon before the commute (the 28 October 07:01 shape: a presence interval under five minutes followed by an absence of over 30 minutes before 09:00). Count only.

## Step 1: spec amendments

Edit `docs/timeexisting-roadmap.org` and `CLAUDE.md` only. No code.

- `CLAUDE.md`: its section pointers are stale (phase order is section 16, conventions section 19). Fix them.
- Section 4: day flags are ledger events (step 3). The credit clamp table per decision 3.
- Section 7: merged absences (decision 4), the classification rules as built in step 7, the queue's storage as `classify` events, and decisions 2 and 3.
- Section 9: credited time defined (step 4), the balances with the opening (decision 1), `projected_end`.
- Section 11: where `calendar.toml` lives (beside `config.toml`, in the platform config directory), that it is optional, and that a missing file means base holidays only.
- Section 15: the `[balance]` table.
- Section 16: the phase 4 row matches this scope. Section 18: close the rows this phase answers (holiday exclusion in `{remaining_week}`, restart strictness by decision 2, the short-logon start as "not observed in prod" by decision 5).

## Step 2: the calendar

`calendar/` gets a pure resolver and a thin loader.

- Loader: reads `calendar.toml` with `tomllib` into frozen dataclasses. Tables `[holidays.add]`, `[holidays.remove]`, `[ferie]`, `[sygdom]`, `[afspadsering]`, `[fri]`. Values: a single date, a range `"2026-12-21..2026-12-23"`, or a partial day `{ date = "2026-12-04", hours = "3h42m" }`. Unknown keys and overlapping entries, within one leave table or between two, are an error, reported to stderr before any Rich surface, like the config. A day in `[holidays.add]` wins over leave exactly like a base holiday, so a range of leave may span it.
- Base holidays from `holidays`, `DK`. Check the installed version produces no Store Bededag after 2023; pin the floor in `pyproject.toml` if it does not.
- Pure `day_class(day) -> DayClass` (`working`, `weekend`, `helligdag`, `ferie`, `sygdom`, `afspadsering`, `fri`) and the partial-day hours.
- `remaining_week` gets its `excluded` from the calendar. That closes the section 18 row.
- `examples/calendar.toml` with invented entries; employer extra days (5 June, 24 and 31 December) shown commented out.
- Verifiable number: the count of `helligdag` days in 2026 and 2027 from base holidays alone, and with the three example extras.

## Step 3: day flags in the ledger

- `--flag` (and the `f` key, step 9) writes a `dayflag` event, source `user`, `data` `flag` and `day` (local ISO date). A later `dayflag` for the same day and flag supersedes; `data` `state` `off` clears it.
- Replay collects flags per local day; the schedule builder takes them from there instead of only from the command line. `--flag` still applies at once.
- Precedence when the calendar and a flag disagree: the flag wins, because it was typed later and on purpose. Tests pin it.

## Step 4: credited time (pure)

`domain/credit.py`: `(day timeline, plan, cfg, classifications) -> DayCredit`. Credited is `present` time inside the credit window (`credit.earliest` to `credit.latest`), observed and inferred per decision 2, plus every absence that section 7 counts as paid (all of them except the lunch deduction), plus `downtime` only where a `classify` answer says `work`, plus the day's presence outside the credit window only where a `classify` answer says `work` (decision 3). Minus the lunch deduction once if the day reached the lunch window.

`DayCredit` reports credited, withheld (downtime unanswered), off-hours (presence outside the window, unanswered or not work), and the inferred part of credited, each a `timedelta`. Leave and flagged days credit per section 11's table and section 4's flags, partial days by their hours.

Tests, each a named case: the plain working day from phase 3 step 3; a day with 29m of downtime while unlocked, before and after a `work` answer; a day with presence from 19:00 to 21:00, before and after a `work` answer; a half day; a sick flag set at 10:00; a partial `ferie` of 3h42m; a day crossing DST; a weekend with presence (credits nothing, shows off-hours, not queued).

## Step 5: balances

`domain/balance.py`: week balance (ISO week, accrued minus target for elapsed working days, today counted up to `now`), lifetime balance (opening plus every day from `opening_date`, decision 1), and `remaining_week` redefined as weekly target minus credited, which section 9 and `week.py`'s docstring already promise. Labels `deficit`, `surplus`, `level` through the pack loader.

`te balance` prints both figures plain text, plus one line per day of the current week. This is the step's verifiable number: I compare a week against my own memory.

## Step 6: projected end, drift, recovery estimate, lunch commentary

- `projected_end` is the moment the day's credit reaches its target if the user stays; `nominal_end` never moves. In the ordinary cases that is `nominal_end` plus withheld time plus any shortfall. Once it has passed with the target not reached, show how much the day is short instead of a time. When it lies after `credit.latest`, say that the time after it only counts once answered as work. Drift colours from `[drift]` in `theme.py`.
- Recovery estimate when the week balance is negative: deficit divided by remaining working days (calendar aware), minutes per day, rounded up. Today is a remaining day until its nominal end, Friday included.
- Lunch: observed start, end and length shown as commentary; the deduction stays 30m. The lunch is the absence of at least `lunch.min_minutes` that overlaps `lunch.observed_start` to `lunch.observed_end` (10:50 to 11:40) the most, the earlier one on a tie.

Amended on 30 December 2026 after review; the details are in roadmap sections 7 and 9.

## Step 7: classification rules (pure)

`domain/classify.py` builds the merged absences of decision 4 and maps each, and every `downtime` interval inside the credit window, to section 7's classes, with lunch taken first, by the rule built in step 6 (`observed_lunch`). Each band includes its lower bound; exactly 65 minutes is still `meeting`, and only over 65 is `unknown`. A `classify` event, referencing the absence by the event id of its first interval's start boundary, overrides the rule. Classification never changes credit except for `downtime` and presence outside the credit window (step 4). An `unevidenced` stretch inside a merged absence is paid like the rest of it. Tests: one per row of the section 7 table, plus the boundaries at exactly 10, 25, 35, 55 and 65 minutes, plus a lock followed by sleep within 31 seconds and a wake 15 minutes later, which is one `break`, not a `micro` and an unclassified sleep.

## Step 8: the queue

- The queue is derived, never stored: every `unknown` over `absence.ask_above`, every unanswered `downtime` while unlocked, and one entry per working day with unanswered presence outside the credit window. It shows as a single count in the viewer.
- `c` stops the live view, walks the queue oldest first with the section 8 prompt for downtime (`w` work, `a` away, `r` reboot, `?` no longer remember), the manual classes of section 7 for long absences, and a work or not-work question for a day's presence outside the window, writes one `classify` event per answer, source `user`, and resumes. `?` is an answer: it stays uncredited and leaves the queue.
- `te classify` does the same from the command line, without the dashboard.

## Step 9: viewer and keys

- Week panel: week balance and lifetime balance, `projected_end` with drift colour, recovery estimate, queue count.
- `f` sets a flag for today through a one-line chooser; `r` reloads config and calendar.
- `te collect timeline` gains the class and the credited minutes per interval.
- Strings through the pack loader, colours through `theme.py`. Update the section 12 key table.

## Step 10: live checks and the log

Give me the checklist as one block, then wait while I run it over a working week:

1. Monday morning, `te balance` shows last week's figure and a week balance of `level` before the first unlock.
2. A 15-minute coffee and a 45-minute meeting away from the laptop, each locked and left to sleep: classed `break` and `break_long`, both credited, no queue entry.
3. Kill the collector in Task Manager while locked, wait 20 minutes, unlock and start `te`: reconstructed, nothing queued. Repeat with the System log made unreadable is not possible unelevated, so a WTS-only run is checked through the tests only.
4. A real holiday or leave day in `calendar.toml`: credited 7h24m, no target, no presence expected.
5. `f` then `half-day`: target 3h42m, `nominal_end` moves, the flag survives a viewer relaunch.
6. Friday, in a week with a deficit: the recovery estimate is there until the nominal end and gone after it.
7. An evening on the laptop after 19:00: one queue entry for the day; answered `work`, the day's credit grows by that presence.
8. The lifetime balance after the week equals the opening plus the sum of `te balance`'s daily lines.

When I report the results, append a session entry to `docs/logs.org`, update its phase status table, and stop. Tagging `phase-4` and releasing v0.4.0 are mine.
