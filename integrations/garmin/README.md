# Garmin → training briefs

Uses Garmin's Personal API (opened 21 Oct 2026) to tell you each morning whether to **push, hold, or go easy** in the strength session this app runs. It also nudges you when strength work lapses and sends a weekly recap.

## Why this is worth doing

- **The two data sources fill each other's gaps.** The PWA knows *what you lifted*: deadlift working weight, sets done, the "12 reps → +2.5kg" rule. Garmin knows *how recovered you are*: overnight HRV against your baseline, sleep, Body Battery. Garmin's own strength tracking is weak, and the PWA knows nothing about recovery. Put together, the progression rule becomes recovery-aware: add the 2.5kg on a good day and hold it on a bad one.
- **The cost is close to zero.** The Personal tier is free and self-serve, and Garmin ships an official Python client. Hermes no-agent cron jobs run a script and deliver its stdout with no LLM in the loop, so a daily message costs nothing to run and behaves the same every day.
- **Your private data stays private.** Everything is pull-only and runs on your own machine. The key lives in a `0600` file and is never placed in a prompt.

**Honest gaps (what to fix next):**
1. **The PWA keeps no history.** `localStorage` holds only the current weights and ticks. There are no dates and no reps, so nothing outside the phone can see what you lifted. An "export session" button is the highest-leverage next change (see the Executor `training-log` app below).
2. **The "12 reps" rule can't be checked.** The app records whether each set was ticked off, not how many reps you did. The readiness brief can only say "if you hit 12".
3. **Response shapes are unverified.** Garmin's client doesn't document its JSON. The parsers search for fields defensively and are unit-tested against assumed shapes. Run `garmin_brief.py dump` once and adjust if a field comes back empty.
4. **Strength detection relies on the watch.** The nudge only sees sessions you start on the watch as a *Strength* activity.

## Setup (on the machine running Hermes)

```bash
python3 -m venv ~/.venvs/garmin
~/.venvs/garmin/bin/pip install garmin-connect-personal-api-python   # needs Python 3.12+

# Key from https://connect.garmin.com/app/settings/personalApiToken (shown once)
mkdir -p ~/.config/garmin && umask 077
pbpaste > ~/.config/garmin/connect-personal-api-key   # or paste with an editor

~/.venvs/garmin/bin/python garmin_brief.py dump        # check the data shapes
~/.venvs/garmin/bin/python garmin_brief.py readiness
```

Run the tests with `python3 -m unittest` (offline, no key needed).

Keys expire after 30 days to 1 year. Pick 1 year, and set a calendar reminder to rotate it.

## Hermes cron jobs

Hermes runs `--script` files from `~/.hermes/scripts/`. In no-agent mode an empty stdout sends no message, so every command here stays silent unless it has something to say. Create one wrapper per command:

```bash
REPO=~/code/ewans-exercises/integrations/garmin
for cmd in readiness nudge weekly; do
  printf '#!/bin/sh\nexec ~/.venvs/garmin/bin/python %s/garmin_brief.py %s\n' "$REPO" "$cmd" \
    > ~/.hermes/scripts/garmin-$cmd.sh
  chmod +x ~/.hermes/scripts/garmin-$cmd.sh
done
```

| Job | Schedule | Mode | What it sends |
|---|---|---|---|
| `garmin-readiness` | daily 6:45am | no-agent | `PUSH` / `HOLD` / `EASY` plus the three signals behind it |
| `garmin-nudge` | daily 6pm | no-agent | Only if it's been 4+ days since a strength session |
| `garmin-weekly` | Sun 7pm | no-agent | Sessions done, average HRV, average sleep, whether you hit 2–3 sessions |
| `garmin-coach` | Sun 7:30pm | **agent** | LLM review: reads `dump` plus 4 weeks of activities, then proposes next week's weights and session days |

```bash
hermes cron create "45 6 * * *" --no-agent --script garmin-readiness.sh --deliver telegram --name garmin-readiness
hermes cron create "0 18 * * *" --no-agent --script garmin-nudge.sh     --deliver telegram --name garmin-nudge
hermes cron create "0 19 * * 0" --no-agent --script garmin-weekly.sh    --deliver telegram --name garmin-weekly
```

For `garmin-coach`, use `/cron` in chat. Agent-mode jobs start with no memory, so the prompt has to carry everything:

> Every Sunday 7:30pm: run `~/.venvs/garmin/bin/python ~/code/ewans-exercises/integrations/garmin/garmin_brief.py dump` and `gc-personal activities --limit 30`. I do a strength programme: deadlift 4×8-12 (target 65kg), reverse lunges and step-ups 4×8-12 with 2×10kg, push-ups 3×8-12. The rule is to add 2.5kg after hitting 12 reps. Using HRV trend, sleep and how many strength sessions happened, recommend this week's 2–3 session days and whether to progress each lift. Keep it under 120 words.

*These `hermes cron` flags come from Hermes' docs as summarised by search results; I couldn't open the docs from the build sandbox. Check them with `hermes cron --help` before relying on them.*

## Executor apps (executor.sh)

Executor turns accounts into tools any MCP agent can call (Claude Code, Hermes, Cursor) without the agent ever seeing the credential. Apps are small TypeScript programs that can store data, serve a UI, run in the background, and ask for approval. Four apps would compound with the cron jobs above:

1. **`garmin-personal`.** Wraps the Personal API. The key is saved once as an Executor account and agents never see it. Tools: `readiness(date)` (the same logic as `garmin_brief.py`), `hrv(range)`, `sleep(range)`, `activities(range)`, `fitFile(id)`. Any agent could then answer "did my HRV dip before I got ill last month?" without a key in its environment.
2. **`training-log`.** Fixes the PWA's no-history gap. It stores each session (date, exercise, weight, reps per set) and exposes a small POST endpoint the PWA can call from an "export session" button. Agents get `history(exercise)` and `lastSession()`, so "did I hit 12 reps last time?" finally has an answer.
3. **`progression-coach`.** Joins `training-log` with `garmin-personal` and proposes next session's weights. Set the tool to *always ask* before it writes a new target back to the log, so a human approves every weight increase.
4. **`session-scheduler`.** Reads readiness for the coming days and the calendar, then places 2–3 strength sessions as Google Calendar events. Moving an event is approval-gated.

Build order: start with `garmin-personal` (thin, and reuses this script's logic), then `training-log` (needs the PWA export button), then the other two. Connect Claude Code with `claude mcp add --transport http --scope user executor https://mcp.executor.sh/mcp`.
