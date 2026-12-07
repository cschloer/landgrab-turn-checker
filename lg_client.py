"""Thin client for landgrab.net's JSON API (the one the React site uses).

Endpoints and argument shapes were read from the site's JS bundle
(/react/assets/index-*.js). Auth is stateless: every request carries
`token`, `authUser` and `authPassword` (MD5 hex of the password) as query
params. GETs are retried on 5xx/network errors; POSTs are never retried,
since a failed POST may still have been applied server-side.
"""

from __future__ import annotations

import hashlib
import time
from typing import Any

import httpx

BASE_URL = "https://landgrab.net/landgrab/api"
# The React web client's built-in API token (from the site's JS bundle).
# Use OK'd by the site admin, 2026-12-07. LG_API_TOKEN overrides it.
WEB_CLIENT_TOKEN = "DT9B42CU9TU8DH9587WGFH2947GHX93HFD"
USER_AGENT = "landgrab-bots/0.1 (private-game AI players)"


class LandgrabError(Exception):
    def __init__(self, message: str, status: int = 0, may_have_applied: bool = False):
        super().__init__(message)
        self.status = status
        self.may_have_applied = may_have_applied


def password_hash(password: str) -> str:
    return hashlib.md5(password.encode()).hexdigest()


class LandgrabClient:
    def __init__(
        self,
        username: str,
        password: str,
        token: str = WEB_CLIENT_TOKEN,
        base_url: str = BASE_URL,
        timeout: float = 20.0,
        get_retries: int = 3,
    ):
        self.username = username
        self._pw_hash = password_hash(password)
        self._token = token
        self._get_retries = get_retries
        self._http = httpx.Client(
            base_url=base_url, timeout=timeout, headers={"User-Agent": USER_AGENT}
        )

    # ---- plumbing -------------------------------------------------------

    def _params(self, extra: dict[str, Any] | None) -> dict[str, Any]:
        p: dict[str, Any] = {
            "token": self._token,
            "authUser": self.username,
            "authPassword": self._pw_hash,
        }
        for k, v in (extra or {}).items():
            p[k] = ("true" if v else "false") if isinstance(v, bool) else v
        return p

    @staticmethod
    def _error(resp: httpx.Response, may_have_applied: bool = False) -> LandgrabError:
        try:
            msg = resp.json().get("error") or resp.text[:300]
        except ValueError:
            msg = resp.text[:300]
        return LandgrabError(f"{resp.status_code}: {msg}", resp.status_code, may_have_applied)

    def get(self, path: str, **params: Any) -> Any:
        last: Exception | None = None
        for attempt in range(1, self._get_retries + 1):
            try:
                r = self._http.get(path, params=self._params(params))
            except httpx.TransportError as e:
                last = e
            else:
                if r.is_success:
                    return r.json()
                if r.status_code < 500:
                    raise self._error(r)
                last = self._error(r)
            time.sleep(0.25 * attempt)
        raise LandgrabError(f"GET {path} failed: {last}")

    def post(self, path: str, body: Any = None, **params: Any) -> Any:
        try:
            r = self._http.post(path, params=self._params(params), json=body)
        except httpx.TransportError as e:
            raise LandgrabError(f"POST {path} network error: {e}", may_have_applied=True) from e
        if not r.is_success:
            raise self._error(r, may_have_applied=r.status_code >= 500)
        data = r.json() if r.content else None
        # Some actions return 200 with {"success": false, "message": ...}.
        if isinstance(data, dict) and data.get("success") is False:
            raise LandgrabError(data.get("message") or data.get("error") or "action rejected", 200)
        return data

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "LandgrabClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- account / games (read) ----------------------------------------

    def my_games(self) -> list[dict]:
        return [g for g in self.get("/GameListService/getUsersGames", details=True) if g]

    def game_invites(self) -> list[dict]:
        return [g for g in self.get("/GameListService/getUserGameInvites") if g]

    def game_details(self, game: int) -> dict:
        return self.get("/GameListService/gameDetails", gameNumber=game)

    def poll_status(self) -> dict:
        return self.get("/UserStatService/pollStatus")

    # ---- board state (read) --------------------------------------------

    def turn_status(self, game: int) -> dict:
        return self.get("/TurnService/turnStatus", gameNumber=game)

    def territories(self, game: int) -> Any:
        return self.get("/BoardService/getTerritories", gameNumber=game)

    def continents(self, game: int) -> Any:
        return self.get("/BoardService/getContinents", gameNumber=game)

    def missions(self, game: int) -> Any:
        return self.get("/BoardService/getMissions", gameNumber=game)

    def cards(self, game: int, include_teammates: bool = False) -> Any:
        return self.get(
            "/CardService/getCardsForUser", gameNumber=game, includeTeammates=include_teammates
        )

    def messages(self, game: int) -> dict:
        return self.get("/MessageService/getMessages", gameNumber=game)

    def logs(self, game: int, page: int = 0, page_size: int = 50) -> Any:
        return self.get(
            "/LogService/getLogsPaginated", gameNumber=game, page=page, pageSize=page_size
        )

    def logs_since(self, game: int, since_id: int) -> list:
        res = self.get("/LogService/getLogsSinceID", gameNumber=game, sinceID=since_id)
        return res if isinstance(res, list) else []

    def max_turn(self, game: int) -> int:
        return self.get("/HistoryService/getMaxTurnNumber", gameNumber=game)["maxTurnNumber"]

    # ---- turn actions (write) ------------------------------------------

    def join_game(self, game: int, nickname: str, color: str, background: str,
                  team: int | None = None, invite_key: str | None = None) -> Any:
        body: dict[str, Any] = {"nickname": nickname, "color": color, "background": background}
        if team is not None and team >= 0:
            body["team"] = team
        if invite_key:
            body["inviteKey"] = invite_key
        return self.post("/GameListService/joinGame", body, gameNumber=game)

    def claim_territories(self, game: int, territory_ids: list[int]) -> Any:
        return self.post("/TurnService/claimTerritories", {"territoryIds": territory_ids}, gameNumber=game)

    def place_capitol(self, game: int, territory: int) -> Any:
        return self.post("/TurnService/placeCapitol", {"territory": territory}, gameNumber=game)

    def place_leader(self, game: int, territory: int) -> Any:
        return self.post("/TurnService/placeLeader", {"territory": territory}, gameNumber=game)

    def turn_in_cards(self, game: int, card_ids: list[int]) -> Any:
        return self.post("/CardService/turnInCards", {"cardIDs": card_ids}, gameNumber=game)

    def place_reinforcements(self, game: int, placements: dict[int, int],
                             donations: dict[int, int] | None = None) -> Any:
        """placements / donations: {territory_id: armies}."""
        def as_list(d: dict[int, int] | None) -> list[dict]:
            return [{"territory": t, "amount": n} for t, n in (d or {}).items() if n > 0]
        return self.post(
            "/TurnService/placeReinforcements",
            {"placements": as_list(placements), "donations": as_list(donations)},
            gameNumber=game,
        )

    def attack(self, game: int, from_territory: int, to_territory: int, armies: int,
               continuous: bool = False, max_loss: int = 0) -> Any:
        return self.post(
            "/TurnService/attack",
            {"fromTerritory": from_territory, "toTerritory": to_territory,
             "attackArmyCount": armies, "continuous": continuous, "maxLoss": max_loss},
            gameNumber=game,
        )

    def march(self, game: int, armies: int) -> Any:
        """Move armies into a just-conquered territory."""
        return self.post("/TurnService/march", {"marchArmyCount": armies}, gameNumber=game)

    def done_attacking(self, game: int) -> Any:
        return self.post("/TurnService/doneAttacking", gameNumber=game)

    def return_to_attack(self, game: int) -> Any:
        return self.post("/TurnService/returnToAttack", gameNumber=game)

    def fortify(self, game: int, from_territory: int, to_territory: int, armies: int,
                fortify_leader: bool = False) -> Any:
        return self.post(
            "/TurnService/fortify",
            {"from": from_territory, "to": to_territory, "armyCount": armies,
             "fortifyLeader": fortify_leader},
            gameNumber=game,
        )

    def end_fortifications(self, game: int) -> Any:
        return self.post("/TurnService/endFortifications", gameNumber=game)

    def end_turn(self, game: int) -> Any:
        return self.post("/TurnService/endTurn", gameNumber=game)

    # ---- team: borg takeover (body from the site bundle; see playbook/rules.md §11) ----

    def commandeer(self, game: int, borg_code: int) -> Any:
        """Take over a borged (AI-replaced) teammate's seat."""
        return self.post("/TurnService/commandeer", {"borgCode": borg_code}, gameNumber=game)

    def give_cards(self, game: int, card_ids: list[int], to_player_code: int) -> Any:
        return self.post(
            "/CardService/giveCards", {"cardIDs": card_ids, "toPlayerCode": to_player_code},
            gameNumber=game,
        )

    def donate_territory(self, game: int, territory_id: int, to_player_code: int) -> Any:
        return self.post(
            "/TurnService/donateTerritory",
            {"territoryID": territory_id, "toPlayerCode": to_player_code}, gameNumber=game,
        )
