"""Cheap turn checker: fire the Claude scheduled task only when one of our bots is up.

Runs on a GitHub Actions cron with no LLM involved. For every game in $GAMES and
every bot with LG_BOT<n>_USER / LG_BOT<n>_PASSWORD set, it asks landgrab.net
whether that bot must act now. If so, and we haven't already fired for that
(game, bot, turn) recently, it POSTs the task's API trigger once and records it
in state.json, which the workflow commits back.

Env:
  GAMES               space/comma separated game numbers
  LG_BOT<n>_USER / LG_BOT<n>_PASSWORD   bot logins (n = 1..12)
  ROUTINE_FIRE_URL    https://api.anthropic.com/v1/claude_code/routines/<id>/fire
  ROUTINE_TOKEN       bearer token for that trigger
  REFIRE_MINUTES      re-fire for the same turn after this long if the bot is still up (default 30)
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import httpx

from lg_client import LandgrabClient, LandgrabError

STATE = Path(__file__).with_name("state.json")


def bots_from_env() -> dict[int, tuple[str, str]]:
    out = {}
    for n in range(1, 13):
        u, p = os.environ.get(f"LG_BOT{n}_USER"), os.environ.get(f"LG_BOT{n}_PASSWORD")
        if u and p:
            out[n] = (u.strip(), p)
    return out


def who_is_up(games: list[int], bots: dict[int, tuple[str, str]]) -> list[tuple[int, int, str]]:
    up = []
    for g in games:
        for n, (u, p) in bots.items():
            try:
                with LandgrabClient(u, p) as c:
                    s = c.turn_status(g)
            except LandgrabError as e:
                print(f"game {g} bot{n}: {e}")
                continue
            status = s.get("gameStatus")
            if status in ("STATUS_GAME_OVER", "STATUS_REGISTRATION"):
                continue
            initial = (status == "STATUS_INITIAL_ARMY_PLACEMENT"
                       and (s.get("initialPlacementArmiesRemaining") or 0) > 0)
            if s.get("usersTurn") or initial or s.get("playerNeedsFirstLeader"):
                up.append((g, n, f"t{s.get('turnNumber')}"))
    return up


def fire(text: str) -> None:
    url, token = os.environ.get("ROUTINE_FIRE_URL"), os.environ.get("ROUTINE_TOKEN")
    if not (url and token):
        print("ROUTINE_FIRE_URL / ROUTINE_TOKEN not set; would fire:", text)
        return
    r = httpx.post(url, timeout=30, json={"text": text}, headers={
        "Authorization": f"Bearer {token}",
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "experimental-cc-routine-2026-04-01",
        "content-type": "application/json",
    })
    print("fire ->", r.status_code, r.text[:300])
    r.raise_for_status()


def main() -> int:
    games = [int(x) for x in re.split(r"[,\s]+", os.environ.get("GAMES", "").strip()) if x]
    bots = bots_from_env()
    if not games or not bots:
        print("GAMES or bot logins missing")
        return 0
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    up = who_is_up(games, bots)
    print("up:", up or "nobody")
    now = time.time()
    refire = float(os.environ.get("REFIRE_MINUTES", "30")) * 60
    fresh = [k for k in (f"{g}:{n}:{t}" for g, n, t in up) if now - state.get(k, 0) > refire]
    if fresh:
        fire("Bots up: " + ", ".join(f"game {k.split(':')[0]} bot{k.split(':')[1]}" for k in fresh))
        for k in fresh:
            state[k] = now
        # keep the file small
        state = dict(sorted(state.items(), key=lambda kv: kv[1])[-200:])
        STATE.write_text(json.dumps(state, indent=0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
