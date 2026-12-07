# landgrab-turn-checker

A GitHub Actions cron that runs every 5 minutes. It checks, without any LLM, whether one of our
LandGrab bot accounts has a turn waiting. If one does, it fires a Claude Code scheduled task
(through the task's API trigger) to play it. The bot logic, playbook and game data live in a
private repo; this repo holds only the checker.

## Configure

**Variables:** `GAMES` holds the game number(s) to watch, space or comma separated.

**Secrets** (they're never printed):

- `LG_BOT1_USER` / `LG_BOT1_PASSWORD` … `LG_BOT8_*`: the bot logins.
- `ROUTINE_FIRE_URL`: `https://api.anthropic.com/v1/claude_code/routines/<id>/fire`.
- `ROUTINE_TOKEN`: the trigger's bearer token.

`state.json` records which (game, bot, turn) has already been fired, so a slow run isn't fired
twice. If the bot is still up after `REFIRE_MINUTES` (default 75), it fires again.

## External trigger (GitHub's cron is unreliable)
GitHub's `schedule:` trigger is kept, but it may not fire. An external cron service (e.g. cron-job.org)
also starts the workflow every 5 minutes through the API:

- `POST https://api.github.com/repos/cschloer/landgrab-turn-checker/actions/workflows/turn-check.yml/dispatches`
- Headers: `Authorization: Bearer <fine-grained token>`, `Accept: application/vnd.github+json`,
  `X-GitHub-Api-Version: 2022-11-28`, `Content-Type: application/json`
- Body: `{"ref":"main"}`. Success is HTTP 204.
- Token: a fine-grained PAT for this repo only, with **Actions: Read and write** and nothing else.

Both triggers can run safely side by side, because `state.json` stops a turn from being fired twice.
