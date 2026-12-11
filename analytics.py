"""Scouting analytics on top of the local SQLite cache.

Every metric is returned together with the counts it is based on, so the UI can
always show "the numbers behind it" (for example 78/142 games).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from statistics import median

import pandas as pd

from config import CACHE_DB, ROLES

LANES = ("top", "mid", "bot")


# --------------------------------------------------------------------------- #
# Basics
# --------------------------------------------------------------------------- #

def connect(path=CACHE_DB) -> sqlite3.Connection:
    if not path.exists():
        raise FileNotFoundError(
            f"Cache not found at {path}. Run `python build_cache.py` first."
        )
    # Read-only, and wait a little instead of failing if the file is busy.
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30, check_same_thread=False)


def team_options(conn: sqlite3.Connection) -> pd.DataFrame:
    """Teams with game counts, most active first."""
    return pd.read_sql_query(
        """
        SELECT t.team_id, t.name, COUNT(DISTINCT r.game_id) AS games, t.last_seen
        FROM teams t
        JOIN roster r ON r.team_id = t.team_id
        GROUP BY t.team_id
        ORDER BY games DESC, t.name
        """,
        conn,
    )


def team_games(conn: sqlite3.Connection, team_id: str, last_n: int | None = None) -> pd.DataFrame:
    """One row per game the team played, newest first."""
    df = pd.read_sql_query(
        """
        SELECT g.game_id, g.series_id, g.game_number, g.started_at, g.patch,
               g.duration_s, g.winner_team_id,
               g.blue_team_id, g.blue_team_name, g.red_team_id, g.red_team_name,
               s.event, s.stage
        FROM games g
        JOIN series s ON s.series_id = g.series_id
        WHERE g.blue_team_id = ? OR g.red_team_id = ?
        ORDER BY g.started_at DESC
        """,
        conn,
        params=(team_id, team_id),
    )
    if df.empty:
        return df
    is_blue = df["blue_team_id"] == team_id
    df["side"] = is_blue.map({True: "blue", False: "red"})
    df["opponent_id"] = df["red_team_id"].where(is_blue, df["blue_team_id"])
    df["opponent"] = df["red_team_name"].where(is_blue, df["blue_team_name"])
    df["won"] = df["winner_team_id"] == team_id
    df["duration_min"] = df["duration_s"] / 60.0
    df["date"] = df["started_at"].str[:10]
    if last_n:
        df = df.head(last_n)
    return df.reset_index(drop=True)


# --------------------------------------------------------------------------- #
# Stat container
# --------------------------------------------------------------------------- #

@dataclass
class Stat:
    """A number plus the counts behind it."""
    label: str
    value: float | None          # rate (0-1), count or minutes depending on kind
    hits: int | None = None      # e.g. 78 games with first drake
    total: int | None = None     # e.g. 142 games
    kind: str = "rate"           # rate | minutes | count
    league: float | None = None  # same metric over every team, for comparison
    unit: str = "games"          # what hits/total count

    def text(self) -> str:
        if self.value is None:
            return "–"
        if self.kind == "rate":
            return f"{self.value:.0%}"
        if self.kind == "minutes":
            return f"{self.value:.1f} min"
        return f"{self.value:.1f}"

    def basis(self) -> str:
        if self.hits is not None and self.total:
            return f"{self.hits}/{self.total} {self.unit}"
        if self.total:
            return f"{self.total} {self.unit}"
        return ""

    def league_text(self) -> str:
        if self.league is None:
            return ""
        if self.kind == "rate":
            return f"league {self.league:.0%}"
        if self.kind == "minutes":
            return f"league {self.league:.1f} min"
        return f"league {self.league:.1f}"


def _rate(hits: int, total: int) -> float | None:
    return hits / total if total else None


def _med(values: list[float]) -> float | None:
    return median(values) if values else None


# --------------------------------------------------------------------------- #
# Overview
# --------------------------------------------------------------------------- #

def overview(games: pd.DataFrame) -> dict[str, Stat]:
    n = len(games)
    wins = int(games["won"].sum()) if n else 0
    blue = games[games["side"] == "blue"]
    red = games[games["side"] == "red"]
    win_d = games.loc[games["won"], "duration_min"].dropna().tolist()
    loss_d = games.loc[~games["won"], "duration_min"].dropna().tolist()
    return {
        "winrate": Stat("Win rate", _rate(wins, n), wins, n),
        "blue": Stat("Blue side win rate", _rate(int(blue["won"].sum()), len(blue)),
                     int(blue["won"].sum()), len(blue)),
        "red": Stat("Red side win rate", _rate(int(red["won"].sum()), len(red)),
                    int(red["won"].sum()), len(red)),
        "win_len": Stat("Game length in wins", _med(win_d), total=len(win_d), kind="minutes"),
        "loss_len": Stat("Game length in losses", _med(loss_d), total=len(loss_d), kind="minutes"),
    }


# --------------------------------------------------------------------------- #
# Objectives
# --------------------------------------------------------------------------- #

def _objectives(conn: sqlite3.Connection, game_ids: list[str]) -> pd.DataFrame:
    if not game_ids:
        return pd.DataFrame(columns=["game_id", "team_id", "kind", "detail", "game_seconds"])
    marks = ",".join("?" * len(game_ids))
    return pd.read_sql_query(
        f"""
        SELECT game_id, team_id, kind, detail, game_seconds
        FROM objectives
        WHERE game_id IN ({marks})
        ORDER BY game_id, game_seconds
        """,
        conn,
        params=game_ids,
    )


def tower_lane(detail: str) -> str | None:
    """'red-turret-top-1' -> 'top'. Base/nexus turrets return None."""
    parts = (detail or "").split("-")
    if len(parts) >= 3 and parts[2] in LANES:
        return parts[2]
    return None


def _objective_stats(obj: pd.DataFrame, team_ids: dict[str, str]) -> dict:
    """Raw counts for the team that `team_ids[game_id]` names in each game."""
    out = {
        "games": 0,
        "first_blood": 0,
        "first_drake": 0, "first_drake_times": [],
        "drakes": 0, "drake_types": {},
        "grubs": 0, "grubs_all": 0,
        "first_herald": 0,
        "first_tower": 0, "first_tower_times": [], "first_tower_lane": {l: 0 for l in LANES},
        "baron_games": 0, "first_baron": 0, "first_baron_times": [],
        "atakhan_games": 0,
    }
    # Plain Python grouping: much faster than pandas filtering per game.
    by_game: dict[str, list[tuple]] = {}
    for row in obj[["game_id", "team_id", "kind", "detail", "game_seconds"]].itertuples(index=False):
        by_game.setdefault(row[0], []).append(row[1:])  # rows are already sorted by time

    for gid, tid in team_ids.items():
        out["games"] += 1
        events = by_game.get(gid)
        if not events:
            continue
        firsts: dict[str, tuple] = {}
        mine_drakes: list[tuple] = []
        mine_baron = mine_atakhan = False
        for ev in events:
            team, kind, detail, secs = ev
            firsts.setdefault(kind, ev)
            if kind == "voidgrub":
                out["grubs_all"] += 1
                if team == tid:
                    out["grubs"] += 1
            if team != tid:
                continue
            if kind == "drake":
                mine_drakes.append(ev)
            elif kind == "baron":
                mine_baron = True
            elif kind == "atakhan":
                mine_atakhan = True

        def took_first(kind: str) -> tuple | None:
            ev = firsts.get(kind)
            return ev if ev is not None and ev[0] == tid else None

        if took_first("first_blood"):
            out["first_blood"] += 1
        if took_first("drake"):
            out["first_drake"] += 1
        if mine_drakes:
            out["first_drake_times"].append(mine_drakes[0][3] / 60)
        out["drakes"] += len(mine_drakes)
        for ev in mine_drakes:
            out["drake_types"][ev[2]] = out["drake_types"].get(ev[2], 0) + 1
        if took_first("herald"):
            out["first_herald"] += 1
        ft = took_first("tower")
        if ft:
            out["first_tower"] += 1
            out["first_tower_times"].append(ft[3] / 60)
            lane = tower_lane(ft[2])
            if lane:
                out["first_tower_lane"][lane] += 1
        if mine_baron:
            out["baron_games"] += 1
        fbn = took_first("baron")
        if fbn:
            out["first_baron"] += 1
            out["first_baron_times"].append(fbn[3] / 60)
        if mine_atakhan:
            out["atakhan_games"] += 1
    return out


def _league_raw(conn: sqlite3.Connection) -> dict:
    """Objective counts over every team in every game (each game counted twice, once per side)."""
    games = pd.read_sql_query("SELECT game_id, blue_team_id, red_team_id FROM games", conn)
    obj = _objectives(conn, games["game_id"].tolist())
    blue = _objective_stats(obj, dict(zip(games["game_id"], games["blue_team_id"])))
    red = _objective_stats(obj, dict(zip(games["game_id"], games["red_team_id"])))
    merged = {}
    for k, v in blue.items():
        w = red[k]
        if isinstance(v, list):
            merged[k] = v + w
        elif isinstance(v, dict):
            merged[k] = {kk: v.get(kk, 0) + w.get(kk, 0) for kk in set(v) | set(w)}
        else:
            merged[k] = v + w
    return merged


def _stats_from_raw(raw: dict) -> dict[str, Stat]:
    n = raw["games"]
    return {
        "first_blood": Stat("First blood", _rate(raw["first_blood"], n), raw["first_blood"], n),
        "first_drake": Stat("First drake", _rate(raw["first_drake"], n), raw["first_drake"], n),
        "first_drake_time": Stat("Their first drake at", _med(raw["first_drake_times"]),
                                 total=len(raw["first_drake_times"]), kind="minutes"),
        "drakes": Stat("Drakes per game", raw["drakes"] / n if n else None, total=n, kind="count"),
        "grubs": Stat("Void grubs per game", raw["grubs"] / n if n else None, total=n, kind="count"),
        "grub_share": Stat("Share of all void grubs", _rate(raw["grubs"], raw["grubs_all"]),
                           raw["grubs"], raw["grubs_all"], unit="grubs"),
        "first_herald": Stat("First Rift Herald", _rate(raw["first_herald"], n), raw["first_herald"], n),
        "first_tower": Stat("First tower", _rate(raw["first_tower"], n), raw["first_tower"], n),
        "first_tower_time": Stat("First tower at (when they take it)", _med(raw["first_tower_times"]),
                                 total=len(raw["first_tower_times"]), kind="minutes"),
        "baron": Stat("Took at least one Baron", _rate(raw["baron_games"], n), raw["baron_games"], n),
        "first_baron": Stat("First Baron", _rate(raw["first_baron"], n), raw["first_baron"], n),
        "first_baron_time": Stat("First Baron at (when they take it)", _med(raw["first_baron_times"]),
                                 total=len(raw["first_baron_times"]), kind="minutes"),
        "atakhan": Stat("Took Atakhan", _rate(raw["atakhan_games"], n), raw["atakhan_games"], n),
    }


def league_objectives(conn: sqlite3.Connection) -> dict[str, Stat]:
    return _stats_from_raw(_league_raw(conn))


def objective_profile(
    conn: sqlite3.Connection,
    team_id: str,
    games: pd.DataFrame,
    league: dict[str, Stat] | None = None,
) -> tuple[dict[str, Stat], dict]:
    """Objective stats for the team over the given games.

    Returns (stats, extras) where extras holds the first-tower lane split and drake types.
    """
    ids = games["game_id"].tolist()
    raw = _objective_stats(_objectives(conn, ids), {gid: team_id for gid in ids})
    stats = _stats_from_raw(raw)
    if league:
        for k, s in stats.items():
            if k in league:
                s.league = league[k].value
    extras = {
        "first_tower_lane": raw["first_tower_lane"],
        "drake_types": dict(sorted(raw["drake_types"].items(), key=lambda kv: -kv[1])),
    }
    return stats, extras


# --------------------------------------------------------------------------- #
# Champion pools and draft
# --------------------------------------------------------------------------- #

def _in(ids: list[str]) -> tuple[str, list[str]]:
    return ",".join("?" * len(ids)), ids


def champion_pools(conn: sqlite3.Connection, team_id: str, games: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Per role: champion, games, wins, win rate. Sorted by games."""
    ids = games["game_id"].tolist()
    if not ids:
        return {r: pd.DataFrame(columns=["champion", "games", "wins", "winrate"]) for r in ROLES}
    marks, params = _in(ids)
    df = pd.read_sql_query(
        f"""
        SELECT r.game_id, r.role, r.champion, r.player_name
        FROM roster r
        WHERE r.team_id = ? AND r.game_id IN ({marks})
        """,
        conn,
        params=[team_id, *params],
    )
    df = df.merge(games[["game_id", "won", "started_at"]], on="game_id")
    pools = {}
    for role in ROLES:
        sub = df[df["role"] == role]
        t = (sub.groupby("champion")
                .agg(games=("game_id", "count"), wins=("won", "sum"))
                .reset_index())
        t["wins"] = t["wins"].astype(int)
        t["winrate"] = t["wins"] / t["games"]
        pools[role] = t.sort_values(["games", "wins"], ascending=False).reset_index(drop=True)
    return pools


def current_lineup(conn: sqlite3.Connection, team_id: str, games: pd.DataFrame) -> dict[str, str]:
    """Most frequent player per role across the given games (ties go to the most recent)."""
    ids = games["game_id"].tolist()
    if not ids:
        return {}
    marks, params = _in(ids)
    df = pd.read_sql_query(
        f"""
        SELECT r.role, r.player_name, g.started_at
        FROM roster r JOIN games g ON g.game_id = r.game_id
        WHERE r.team_id = ? AND r.game_id IN ({marks})
        """,
        conn,
        params=[team_id, *params],
    )
    lineup = {}
    for role in ROLES:
        sub = df[df["role"] == role]
        if sub.empty:
            continue
        counts = sub.groupby("player_name").agg(n=("started_at", "count"), last=("started_at", "max"))
        lineup[role] = str(counts.sort_values(["n", "last"], ascending=False).index[0]).strip()
    return lineup


def draft_tendencies(conn: sqlite3.Connection, team_id: str, games: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Bans by the team, bans against the team, and first-pick priorities."""
    ids = games["game_id"].tolist()
    empty = pd.DataFrame(columns=["champion", "count", "share"])
    if not ids:
        return {"bans_by": empty, "bans_against": empty, "first_picks": empty, "phase1_bans": empty}
    marks, params = _in(ids)
    d = pd.read_sql_query(
        f"""
        SELECT game_id, seq, team_id, side, action, champion
        FROM draft WHERE game_id IN ({marks})
        ORDER BY game_id, seq
        """,
        conn,
        params=params,
    )
    n = len(ids)

    def table(rows: pd.DataFrame) -> pd.DataFrame:
        t = rows["champion"].value_counts().rename_axis("champion").reset_index(name="count")
        t["share"] = t["count"] / n
        return t

    mine = d[d["team_id"] == team_id]
    theirs = d[d["team_id"] != team_id]
    first_picks = (mine[mine["action"] == "pick"]
                   .sort_values("seq")
                   .groupby("game_id").head(1))
    return {
        "bans_by": table(mine[mine["action"] == "ban"]),
        "phase1_bans": table(mine[(mine["action"] == "ban") & (mine["seq"] <= 6)]),
        "bans_against": table(theirs[theirs["action"] == "ban"]),
        "first_picks": table(first_picks),
    }


# --------------------------------------------------------------------------- #
# Plain-language takeaways
# --------------------------------------------------------------------------- #

def takeaways(
    team: str,
    over: dict[str, Stat],
    obj: dict[str, Stat],
    extras: dict,
    pools: dict[str, pd.DataFrame],
    draft: dict[str, pd.DataFrame],
    lineup: dict[str, str],
) -> list[str]:
    """The figures that stand out most from the league average, stated as plain facts.

    No advice and no judgement: the coach decides what a number means for their plan.
    """
    out: list[str] = []
    n = over["winrate"].total or 0
    if not n:
        return out

    b, r = over["blue"], over["red"]
    if b.value is not None and r.value is not None and b.total >= 3 and r.total >= 3 \
            and abs(b.value - r.value) >= 0.15:
        out.append(f"Blue side {b.hits}/{b.total} wins ({b.text()}) · red side {r.hits}/{r.total} ({r.text()}).")

    for key, word in (("first_drake", "First drake"), ("first_tower", "First tower"),
                      ("first_herald", "First Rift Herald"), ("first_blood", "First blood")):
        s = obj[key]
        if s.value is not None and s.league is not None and abs(s.value - s.league) >= 0.12:
            out.append(f"{word} in {s.hits}/{s.total} games ({s.text()}) · league {s.league:.0%}.")

    g = obj["grubs"]
    if g.value is not None and g.league is not None and abs(g.value - g.league) >= 0.5:
        out.append(f"Void grubs: {g.value:.1f} per game · league {g.league:.1f}.")

    lanes = extras.get("first_tower_lane", {})
    total_ft = sum(lanes.values())
    if total_ft >= 4:
        lane, cnt = max(lanes.items(), key=lambda kv: kv[1])
        if cnt / total_ft >= 0.5:
            split = " · ".join(f"{k} {v}" for k, v in lanes.items())
            out.append(f"First towers they took, by lane: {split}.")

    t = obj["first_tower_time"]
    if t.value is not None and t.league is not None and t.total >= 4 and abs(t.value - t.league) >= 1.5:
        out.append(f"First tower (when they take it): median {t.value:.1f} min · league {t.league:.1f} min.")

    for role in ROLES:
        p = pools.get(role)
        if p is None or p.empty:
            continue
        top = p.iloc[0]
        if top["games"] >= 3 and top["games"] / n >= 0.25:
            who = f"{lineup[role]}, " if role in lineup else ""
            out.append(f"Most played {role} ({who}{top['champion']}): {int(top['games'])}/{n} games, "
                       f"{int(top['wins'])} wins.")

    ba = draft.get("bans_against")
    if ba is not None and not ba.empty and ba.iloc[0]["count"] >= 3:
        row = ba.iloc[0]
        out.append(f"Most banned against them: {row['champion']}, {int(row['count'])}/{n} games.")
    fp = draft.get("first_picks")
    if fp is not None and not fp.empty and fp.iloc[0]["count"] >= 3:
        row = fp.iloc[0]
        out.append(f"Most common first pick: {row['champion']}, {int(row['count'])}/{n} games.")
    return out
