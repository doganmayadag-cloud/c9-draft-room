"""Match plan: compare my team with the next opponent and turn the gaps into suggestions.

Each suggestion carries the numbers it rests on and a strength label that depends on the
sample size, so a coach can see at a glance how much weight it deserves.
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass, field
from statistics import median

import pandas as pd

import review as rv
from config import ROLES

DRAKE_PIT = (9866.0, 4414.0)
BARON_PIT = (5007.0, 10471.0)
PIT_RADIUS = 3000.0

NEAR = 2200.0        # within this distance of the first kill = in the fight
ARRIVED = 2500.0     # within this distance of the last kill = arrived during the fight
CONTEST_BEFORE = 20  # objective window around a fight, seconds
CONTEST_AFTER = 90

ANTI_HEAL = {"Executioner's Calling", "Mortal Reminder", "Bramble Vest", "Thornmail",
             "Oblivion Orb", "Morellonomicon", "Chempunk Chainsword", "Chemtech Putrifier"}
HEALERS = {"Aatrox", "Vladimir", "Soraka", "Yuumi", "Sona", "Nami", "Milio", "Swain", "Sylas",
           "Dr. Mundo", "Warwick", "Briar", "Fiddlesticks", "Illaoi", "Gwen", "Viego", "Volibear",
           "Renata Glasc", "Seraphine", "Senna", "Maokai", "Trundle", "Olaf", "Darius", "Samira"}
# Champions whose R is a form swap or a constant buff: "used ult" says little about fights.
SKIP_ULT = {"elise", "jayce", "nidalee", "udyr", "karma", "hwei"}


def _dist(ax, ay, bx, by) -> float:
    if any(v is None or (isinstance(v, float) and math.isnan(v)) for v in (ax, ay, bx, by)):
        return float("inf")
    return math.hypot(ax - bx, ay - by)


def strength(n: int) -> str:
    return "strong" if n >= 12 else "medium" if n >= 6 else "weak"


def mmss(seconds: float | None) -> str:
    if seconds is None or (isinstance(seconds, float) and math.isnan(seconds)):
        return "–"
    s = int(round(seconds))
    return f"{s // 60}:{s % 60:02d}"


# --------------------------------------------------------------------------- #
# Team bundle: everything we need about one team over its recent games
# --------------------------------------------------------------------------- #

@dataclass
class TeamData:
    team_id: str
    name: str
    games: pd.DataFrame
    fights: list
    roster: pd.DataFrame          # game_id, team_id, player_id, player_name, role, champion
    objectives: pd.DataFrame      # game_id, team_id, kind, detail, game_seconds
    snaps: pd.DataFrame           # kill_snap rows for these games
    abilities: pd.DataFrame
    purchases: pd.DataFrame
    extra: dict = field(default_factory=dict)


def load_team(conn: sqlite3.Connection, team_id: str, name: str, games: pd.DataFrame) -> TeamData:
    ids = games["game_id"].tolist()
    kills = rv._load(conn, "kills", ids)
    objs = rv._load(conn, "objectives", ids, "game_id, team_id, kind, detail, game_seconds")
    fights = rv.find_fights(kills, objs, team_id)
    return TeamData(
        team_id=team_id, name=name, games=games, fights=fights,
        roster=rv._load(conn, "roster", ids, "game_id, team_id, player_id, player_name, role, champion"),
        objectives=objs,
        snaps=rv._load(conn, "kill_snap", ids),
        abilities=rv._load(conn, "abilities", ids),
        purchases=rv._load(conn, "purchases", ids),
    )


# --------------------------------------------------------------------------- #
# 1. Objective race and objective fights
# --------------------------------------------------------------------------- #

def first_take_times(td: TeamData, kind: str) -> list[float]:
    """Seconds at which the team took its first objective of this kind, one value per game."""
    o = td.objectives[(td.objectives["team_id"] == td.team_id) & (td.objectives["kind"] == kind)]
    return o.groupby("game_id")["game_seconds"].min().tolist()


def first_rate(td: TeamData, kind: str) -> tuple[int, int]:
    o = td.objectives[td.objectives["kind"] == kind].sort_values("game_seconds")
    firsts = o.groupby("game_id").head(1)
    return int((firsts["team_id"] == td.team_id).sum()), len(td.games)


def fight_kind(f, objs_game: pd.DataFrame | None) -> str:
    """What a fight was about: the objective taken around it, or the pit it happened next to."""
    if objs_game is not None and not objs_game.empty:
        near = objs_game[(objs_game["game_seconds"] >= f.start - CONTEST_BEFORE)
                         & (objs_game["game_seconds"] <= f.end + CONTEST_AFTER)
                         & objs_game["kind"].isin(["drake", "elder", "baron", "herald", "voidgrub", "atakhan"])]
        if not near.empty:
            k = near.iloc[0]["kind"]
            return {"elder": "drake", "voidgrub": "grubs/herald", "herald": "grubs/herald"}.get(k, k)
    if _dist(f.x, f.y, *DRAKE_PIT) <= PIT_RADIUS:
        return "drake"
    if _dist(f.x, f.y, *BARON_PIT) <= PIT_RADIUS:
        return "grubs/herald" if f.start < 20 * 60 else "baron"
    return "other"


def objective_fights(td: TeamData) -> pd.DataFrame:
    """One row per fight with its objective type, result and who took the objective."""
    rows = []
    by_game = {g: o for g, o in td.objectives.groupby("game_id")}
    for f in td.fights:
        og = by_game.get(f.game_id)
        kind = fight_kind(f, og)
        took = None
        if og is not None and kind != "other":
            kinds = {"drake": ["drake", "elder"], "baron": ["baron"], "grubs/herald": ["voidgrub", "herald"],
                     "atakhan": ["atakhan"]}[kind]
            near = og[(og["game_seconds"] >= f.start - CONTEST_BEFORE)
                      & (og["game_seconds"] <= f.end + CONTEST_AFTER) & og["kind"].isin(kinds)]
            if not near.empty:
                took = "us" if near.iloc[0]["team_id"] == td.team_id else "them"
        rows.append({"game_id": f.game_id, "start": f.start, "kind": kind, "result": f.result,
                     "took": took, "fight": f})
    return pd.DataFrame(rows)


def objective_race(me: TeamData, opp: TeamData) -> pd.DataFrame:
    """Side-by-side objective timings and first-take rates."""
    rows = []
    for kind, label in (("voidgrub", "Void grubs"), ("drake", "Drake"), ("herald", "Rift Herald"),
                        ("tower", "Tower"), ("baron", "Baron"), ("atakhan", "Atakhan")):
        mt, ot = first_take_times(me, kind), first_take_times(opp, kind)
        mh, mn = first_rate(me, kind)
        oh, on = first_rate(opp, kind)
        rows.append({
            "objective": label, "kind": kind,
            "us_first": f"{mh}/{mn}", "us_rate": mh / mn if mn else None,
            "us_time": median(mt) if mt else None, "us_n": len(mt),
            "them_first": f"{oh}/{on}", "them_rate": oh / on if on else None,
            "them_time": median(ot) if ot else None, "them_n": len(ot),
        })
    return pd.DataFrame(rows)


def contest_table(td: TeamData) -> pd.DataFrame:
    of = objective_fights(td)
    if of.empty:
        return pd.DataFrame(columns=["kind", "fights", "won", "objective_taken"])
    of = of[of["kind"] != "other"]
    out = []
    for kind, g in of.groupby("kind"):
        out.append({"kind": kind, "fights": len(g), "won": int((g["result"] == "won").sum()),
                    "objective_taken": int((g["took"] == "us").sum()),
                    "objective_lost": int((g["took"] == "them").sum())})
    return pd.DataFrame(out)


# --------------------------------------------------------------------------- #
# 2. Teamfight presence
# --------------------------------------------------------------------------- #

def presence_rows(td: TeamData) -> pd.DataFrame:
    """For every fight and every player of the team alive at its start:
    in = near the first kill, late = far at the start but there by the last kill, absent = far throughout."""
    if not td.fights or td.snaps.empty:
        return pd.DataFrame()
    snaps = td.snaps[td.snaps["team_id"] == td.team_id]
    key = {k: g for k, g in snaps.groupby(["game_id", "game_seconds", "victim_id"])}
    roles = td.roster[td.roster["team_id"] == td.team_id].set_index(["game_id", "player_id"])
    rows = []
    for f in td.fights:
        first, last = f.kills[0], f.kills[-1]
        s0 = key.get((f.game_id, first[0], first[3]))
        s1 = key.get((f.game_id, last[0], last[3]))
        if s0 is None:
            continue
        end_pos = {r.player_id: (r.x, r.y) for r in s1.itertuples()} if s1 is not None else {}
        for r in s0.itertuples():
            if not r.alive:
                continue
            d0 = _dist(r.x, r.y, first[5], first[6])
            ex, ey = end_pos.get(r.player_id, (None, None))
            d1 = _dist(ex, ey, last[5], last[6])
            status = "in" if d0 <= NEAR else "late" if d1 <= ARRIVED else "absent"
            try:
                meta = roles.loc[(f.game_id, r.player_id)]
                role, name = meta["role"], str(meta["player_name"]).strip()
            except KeyError:
                role, name = "UNKNOWN", r.player_id
            rows.append({"game_id": f.game_id, "start": f.start, "player_id": r.player_id, "player": name,
                         "role": role, "distance": d0, "status": status, "result": f.result})
    return pd.DataFrame(rows)


def presence_by_role(pres: pd.DataFrame) -> pd.DataFrame:
    if pres.empty:
        return pd.DataFrame()
    out = []
    for role in ROLES:
        g = pres[pres["role"] == role]
        if g.empty:
            continue
        n = len(g)
        out.append({"role": role, "player": g["player"].mode().iloc[0], "fights": n,
                    "in": (g["status"] == "in").sum() / n, "late": (g["status"] == "late").sum() / n,
                    "absent": (g["status"] == "absent").sum() / n,
                    "won_when_absent": f"{int(((g['status'] == 'absent') & (g['result'] == 'won')).sum())}/"
                                       f"{int((g['status'] == 'absent').sum())}"})
    return pd.DataFrame(out)


def league_presence(conn: sqlite3.Connection) -> pd.DataFrame:
    """Presence rates by role over every team in the dataset."""
    games = pd.read_sql_query("SELECT game_id, blue_team_id, red_team_id FROM games", conn)
    kills = pd.read_sql_query("SELECT * FROM kills", conn)
    snaps = pd.read_sql_query("SELECT * FROM kill_snap", conn)
    roster = pd.read_sql_query("SELECT game_id, team_id, player_id, player_name, role, champion FROM roster", conn)
    rows = []
    for side in ("blue_team_id", "red_team_id"):
        for team_id, g in games.groupby(side):
            ids = set(g["game_id"])
            td = TeamData(team_id=team_id, name="", games=g, fights=rv.find_fights(
                kills[kills["game_id"].isin(ids)], pd.DataFrame(), team_id),
                roster=roster[roster["game_id"].isin(ids)], objectives=pd.DataFrame(),
                snaps=snaps[snaps["game_id"].isin(ids)], abilities=pd.DataFrame(), purchases=pd.DataFrame())
            rows.append(presence_rows(td))
    allp = pd.concat([r for r in rows if not r.empty])
    out = allp.groupby("role")["status"].value_counts(normalize=True).unstack(fill_value=0)
    return out.reindex(ROLES)


# --------------------------------------------------------------------------- #
# 3. Ultimates in fights
# --------------------------------------------------------------------------- #

def ult_rows(td: TeamData, pres: pd.DataFrame) -> pd.DataFrame:
    """For every player who was in or arrived at a fight: did they use their R, and did they die without it."""
    if pres.empty or td.abilities.empty:
        return pd.DataFrame()
    ab = td.abilities[td.abilities["ability"].fillna("").str.endswith("-r")].copy()
    ab["champ"] = ab["ability"].str[:-2]
    ab = ab[~ab["champ"].isin(SKIP_ULT)]
    ab_by = {k: g["game_seconds"].tolist() for k, g in ab.groupby(["game_id", "player_id"])}
    skip_players = set(td.abilities[td.abilities["ability"].fillna("").str[:-2].isin(SKIP_ULT)]
                       .apply(lambda r: (r["game_id"], r["player_id"]), axis=1)) if not td.abilities.empty else set()
    fights = {(f.game_id, f.start): f for f in td.fights}
    rows = []
    for r in pres[pres["status"] != "absent"].itertuples():
        if (r.game_id, r.player_id) in skip_players:
            continue
        f = fights.get((r.game_id, r.start))
        if f is None:
            continue
        times = ab_by.get((r.game_id, r.player_id), [])
        used = any(f.start - 5 <= t <= f.end + 3 for t in times)
        death = next((k[0] for k in f.kills if k[3] == r.player_id), None)
        died_without = death is not None and not any(f.start - 10 <= t <= death for t in times)
        rows.append({"role": r.role, "player": r.player, "used": used, "died": death is not None,
                     "died_without_ult": died_without})
    return pd.DataFrame(rows)


def ult_by_role(u: pd.DataFrame) -> pd.DataFrame:
    if u.empty:
        return pd.DataFrame()
    out = []
    for role in ROLES:
        g = u[u["role"] == role]
        if g.empty:
            continue
        died = int(g["died"].sum())
        out.append({"role": role, "player": g["player"].mode().iloc[0], "fights": len(g),
                    "used_rate": g["used"].mean(), "deaths": died,
                    "died_without_ult": int(g["died_without_ult"].sum())})
    return pd.DataFrame(out)


# --------------------------------------------------------------------------- #
# 4. Anti-heal
# --------------------------------------------------------------------------- #

def anti_heal(td: TeamData) -> dict:
    """In games where the enemy drafted 2+ healing champions: did the team buy anti-heal, and when."""
    enemy = td.roster[td.roster["team_id"] != td.team_id]
    healers = enemy[enemy["champion"].isin(HEALERS)].groupby("game_id")["champion"].apply(list)
    heal_games = healers[healers.apply(len) >= 2]
    buys = td.purchases[(td.purchases["team_id"] == td.team_id) & td.purchases["item"].isin(ANTI_HEAL)]
    first_buy = buys.groupby("game_id")["game_seconds"].min()
    bought = [first_buy[g] for g in heal_games.index if g in first_buy.index]
    own = td.roster[td.roster["team_id"] == td.team_id]
    own_heal = own[own["champion"].isin(HEALERS)].groupby("game_id").size()
    enemy_buys = td.purchases[(td.purchases["team_id"] != td.team_id) & td.purchases["item"].isin(ANTI_HEAL)]
    enemy_first = enemy_buys.groupby("game_id")["game_seconds"].min()
    own_heal_games = own_heal[own_heal >= 2].index
    return {
        "heal_games": len(heal_games), "bought": len(bought),
        "median_minute": median(bought) / 60 if bought else None,
        "examples": heal_games.head(3).tolist(),
        "own_heal_games": len(own_heal_games), "games": len(td.games),
        "enemy_answered": int(sum(1 for g in own_heal_games if g in enemy_first.index)),
        "top_healers": own[own["champion"].isin(HEALERS)]["champion"].value_counts().head(3).to_dict(),
    }


# --------------------------------------------------------------------------- #
# 5. Leads
# --------------------------------------------------------------------------- #

def lead_followup(conn: sqlite3.Connection, td: TeamData) -> dict:
    """What happened after the team first went 2,500 gold ahead."""
    curves = rv.gold_curves(conn, td.team_id, td.games)
    kills = rv._load(conn, "kills", td.games["game_id"].tolist())
    roles = td.roster[td.roster["team_id"] == td.team_id].set_index(["game_id", "player_id"])["role"]
    won = dict(zip(td.games["game_id"], td.games["won"]))
    lead_games, lost, deaths_by_role, obj_us, obj_them = 0, 0, {}, 0, 0
    for gid, c in curves.groupby("game_id"):
        ahead = c[c["diff"] >= rv.LEAD_GOLD]
        if ahead.empty:
            continue
        lead_games += 1
        lost += int(not won.get(gid, True))
        t = int(ahead["minute"].iloc[0]) * 60
        d = kills[(kills["game_id"] == gid) & (kills["victim_team"] == td.team_id) & (kills["game_seconds"] >= t)]
        for v in d["victim_id"]:
            role = roles.get((gid, v), "UNKNOWN")
            deaths_by_role[role] = deaths_by_role.get(role, 0) + 1
        o = td.objectives[(td.objectives["game_id"] == gid) & (td.objectives["game_seconds"] >= t)
                          & td.objectives["kind"].isin(["drake", "baron", "herald", "atakhan", "elder"])]
        obj_us += int((o["team_id"] == td.team_id).sum())
        obj_them += int((o["team_id"] != td.team_id).sum())
    return {"lead_games": lead_games, "lost": lost, "deaths_by_role": deaths_by_role,
            "objectives_us": obj_us, "objectives_them": obj_them}


# --------------------------------------------------------------------------- #
# Suggestions
# --------------------------------------------------------------------------- #

@dataclass
class Suggestion:
    area: str
    finding: str
    action: str
    n: int

    @property
    def strength(self) -> str:
        return strength(self.n)


def suggestions(me: TeamData, opp: TeamData, race: pd.DataFrame,
                my_contest: pd.DataFrame, opp_contest: pd.DataFrame,
                my_pres: pd.DataFrame, opp_pres: pd.DataFrame, league_pres: pd.DataFrame,
                my_ult: pd.DataFrame, my_heal: dict, opp_heal: dict,
                my_lead: dict, my_fsum: dict, opp_fsum: dict) -> list[Suggestion]:
    out: list[Suggestion] = []
    r = race.set_index("kind")

    # Objective timing
    for kind, label, side in (("drake", "first drake", "bot side"), ("voidgrub", "void grubs", "top side"),
                              ("herald", "Rift Herald", "top side")):
        row = r.loc[kind]
        if row["them_time"] is not None and row["us_time"] is not None and row["them_n"] >= 3 \
                and row["us_time"] - row["them_time"] >= 45:
            out.append(Suggestion(
                "Objectives",
                f"{opp.name} take their {label} at a median {mmss(row['them_time'])}; "
                f"we take ours at {mmss(row['us_time'])}. First {label}: them {row['them_first']}, us {row['us_first']}.",
                f"Have {side} priority and vision set before {mmss(row['them_time'] - 45)}. "
                f"If we can't contest it, trade it on the other side of the map instead of arriving late.",
                int(row["them_n"])))

    # Objective fights
    def contest(df, kind):
        g = df[df["kind"] == kind] if not df.empty else df
        return (int(g["won"].iloc[0]), int(g["fights"].iloc[0]), int(g["objective_taken"].iloc[0])) \
            if not g.empty else (0, 0, 0)

    for kind, label in (("drake", "Drake"), ("baron", "Baron"), ("grubs/herald", "Grubs and Herald")):
        w, n, took = contest(my_contest, kind)
        ow, on_, otook = contest(opp_contest, kind)
        if n >= 3 and w / n < 0.45:
            extra = f" {opp.name} win {ow}/{on_} of theirs." if on_ else ""
            out.append(Suggestion(
                "Objective fights",
                f"We won {w}/{n} fights around {label} and secured the objective in {took} of them.{extra}",
                f"Don't take 5v5s at {label} on even terms: arrive first, clear their vision and make them "
                f"walk in, or give it up for a tower or a cross-map objective.",
                n))
        elif n >= 3 and on_ >= 3 and ow / on_ >= 0.6:
            out.append(Suggestion(
                "Objective fights",
                f"{opp.name} win {ow}/{on_} fights around {label} (we win {w}/{n}).",
                f"Expect them to fight for {label}. Set up earlier rather than racing them to it.",
                on_))

    # Presence: our players versus league and their counterpart
    if not my_pres.empty and league_pres is not None and not league_pres.empty:
        for row in my_pres.itertuples():
            lg = league_pres.loc[row.role] if row.role in league_pres.index else None
            if lg is None or row.fights < 8:
                continue
            ours = row.late + row.absent
            base = lg.get("late", 0) + lg.get("absent", 0)
            if ours - base >= 0.08:
                opp_row = opp_pres[opp_pres["role"] == row.role] if not opp_pres.empty else pd.DataFrame()
                opp_txt = (f" Their {row.role} ({opp_row['player'].iloc[0]}): "
                           f"{opp_row['late'].iloc[0] + opp_row['absent'].iloc[0]:.0%}.") if not opp_row.empty else ""
                out.append(Suggestion(
                    "Teamfight presence",
                    f"{row.player} ({row.role}) was not at the first kill in {ours:.0%} of fights "
                    f"(late {row.late:.0%}, absent {row.absent:.0%}); league {row.role}s: {base:.0%}.{opp_txt}",
                    f"Start {row.role}'s move to the objective earlier: shove the wave and walk 30–40 s before "
                    f"the timer. Use the Teamfight replay below to show the moments where the gap opened.",
                    row.fights))

    # Presence: opponent weaknesses to exploit
    if not opp_pres.empty and league_pres is not None and not league_pres.empty:
        for row in opp_pres.itertuples():
            lg = league_pres.loc[row.role] if row.role in league_pres.index else None
            if lg is None or row.fights < 8:
                continue
            theirs = row.late + row.absent
            base = lg.get("late", 0) + lg.get("absent", 0)
            if theirs - base >= 0.08:
                out.append(Suggestion(
                    "Opponent habit",
                    f"{opp.name}'s {row.role} {row.player} misses the first kill in {theirs:.0%} of their fights; "
                    f"league {row.role}s: {base:.0%}.",
                    f"Force fights when their {row.role} is shown on the far side of the map; "
                    f"their fights start a player short more often than most teams.",
                    row.fights))

    # Opponent objective habits we can use
    for kind, label in (("drake", "drake"), ("voidgrub", "void grubs"), ("herald", "Rift Herald")):
        row = r.loc[kind]
        if row["them_rate"] is not None and row["them_rate"] <= 0.35 and (row["us_rate"] or 0) >= 0.5:
            out.append(Suggestion(
                "Opponent habit",
                f"{opp.name} got the first {label} in only {row['them_first']} games; we did in {row['us_first']}.",
                f"Plan the early game around a free {label}: they tend to give it up and play elsewhere, "
                f"so set up the trade they want (usually the other side of the map) in advance.",
                len(opp.games)))
    for kind, label in (("drake", "Drake"), ("baron", "Baron"), ("grubs/herald", "Grubs and Herald")):
        ow, on_, _ = contest(opp_contest, kind)
        if on_ >= 4 and ow / on_ <= 0.4:
            out.append(Suggestion(
                "Opponent habit",
                f"{opp.name} won only {ow}/{on_} of their fights around {label}.",
                f"Look for the fight at {label} rather than avoiding it.",
                on_))
    odf, odt = opp_fsum["died_first"]
    if odt >= 8 and odf / odt >= 0.45:
        owd, otd = opp_fsum["won_when_died_first"]
        out.append(Suggestion(
            "Opponent habit",
            f"{opp.name} lost the first player in {odf}/{odt} of their fights and won {owd} of those.",
            "Set up picks before objectives: deep wards on their jungle entrances, and fight only after the catch.",
            odt))

    # Giving the first death
    df_, dt = my_fsum["died_first"]
    wd, td_ = my_fsum["won_when_died_first"]
    if dt >= 8 and df_ / dt >= 0.45:
        out.append(Suggestion(
            "Teamfights",
            f"We lost the first player in {df_}/{dt} fights and won only {wd} of those {td_}.",
            "Treat the first pick as the fight: no face-checks before an objective, sweep with a "
            "control ward first, and back off when someone is caught instead of fighting 4v5.",
            dt))

    # Ultimates
    if not my_ult.empty:
        for row in my_ult.itertuples():
            if row.deaths >= 4 and row.died_without_ult / row.deaths >= 0.45:
                out.append(Suggestion(
                    "Ultimates",
                    f"{row.player} ({row.role}) died in {row.died_without_ult} of {row.deaths} fight deaths "
                    f"without using R.",
                    f"Review those fights with {row.player}: was R on cooldown from an earlier skirmish, "
                    f"or held too long? Track ult timers before objective fights.",
                    row.deaths))

    # Anti-heal
    oh = opp_heal
    if oh["games"] and oh["own_heal_games"] / oh["games"] >= 0.35:
        champs = ", ".join(oh["top_healers"])
        mh = my_heal
        bought_txt = (f" When enemies had 2+ healers we bought anti-heal in {mh['bought']}/{mh['heal_games']} games"
                      + (f", first at a median {mh['median_minute']:.0f} min." if mh["median_minute"] else ".")) \
            if mh["heal_games"] else ""
        out.append(Suggestion(
            "Itemisation",
            f"{opp.name} drafted 2+ healing champions in {oh['own_heal_games']}/{oh['games']} games "
            f"(most often {champs}).{bought_txt}",
            "Plan an early anti-heal item (Executioner's Calling, Bramble Vest or Oblivion Orb) "
            "and finish it before the second drake.",
            oh["games"]))
    elif my_heal["heal_games"] >= 3 and my_heal["bought"] / my_heal["heal_games"] < 0.6:
        out.append(Suggestion(
            "Itemisation",
            f"When the enemy had 2+ healing champions we bought anti-heal in only "
            f"{my_heal['bought']}/{my_heal['heal_games']} games.",
            "Make anti-heal a draft-time decision, not a mid-game one.",
            my_heal["heal_games"]))

    # Leads
    lg = my_lead
    if lg["lead_games"] >= 3 and lg["lost"] >= 2:
        role, deaths = max(lg["deaths_by_role"].items(), key=lambda kv: kv[1]) if lg["deaths_by_role"] else ("?", 0)
        out.append(Suggestion(
            "Closing games",
            f"We lost {lg['lost']}/{lg['lead_games']} games after going {rv.LEAD_GOLD:,} gold ahead. "
            f"After the lead, objectives were {lg['objectives_us']}–{lg['objectives_them']} (us–them) and "
            f"{role} died most ({deaths} deaths).",
            f"With a lead, play around vision and objective timers; {role} should not be the one "
            f"walking into fog without a ward.",
            lg["lead_games"]))

    order = {"strong": 0, "medium": 1, "weak": 2}
    return sorted(out, key=lambda s: (order[s.strength], -s.n))


# --------------------------------------------------------------------------- #
# Replay data
# --------------------------------------------------------------------------- #

def replay_payload(conn: sqlite3.Connection, td: TeamData, fight, pres: pd.DataFrame,
                   names: dict[str, str]) -> dict:
    """Everything the map replay needs for one fight."""
    t0, t1 = fight.start - 15, fight.end + 6
    pos = pd.read_sql_query(
        "SELECT t, player_id, team_id, x, y, alive FROM positions WHERE game_id = ? AND t BETWEEN ? AND ? "
        "ORDER BY t", conn, params=(fight.game_id, t0, t1))
    roles = td.roster[td.roster["game_id"] == fight.game_id].set_index("player_id")
    frames = []
    for t, g in pos.groupby("t"):
        frames.append({"t": int(t), "p": [
            {"id": r.player_id, "x": r.x, "y": r.y, "alive": int(r.alive)} for r in g.itertuples()]})
    players = []
    for pid, row in roles.iterrows():
        players.append({"id": pid, "name": str(row["player_name"]).strip(), "role": row["role"],
                        "champ": row["champion"], "us": row["team_id"] == td.team_id})
    p = pres[(pres["game_id"] == fight.game_id) & (pres["start"] == fight.start)] if not pres.empty else pres
    flags = {r.player_id: {"status": r.status, "distance": round(r.distance) if r.distance != float("inf") else 0}
             for r in p.itertuples()}
    ab = td.abilities[(td.abilities["game_id"] == fight.game_id)
                      & td.abilities["ability"].fillna("").str.endswith("-r")]
    for k in fight.kills:
        victim, death_t = k[3], k[0]
        if k[4] != td.team_id:
            continue
        mine = ab[ab["player_id"] == victim]
        if not mine.empty and mine["ability"].iloc[0][:-2] in SKIP_ULT:
            continue
        used = ((mine["game_seconds"] >= fight.start - 10) & (mine["game_seconds"] <= death_t)).any()
        if not used:
            flags.setdefault(victim, {"status": "in", "distance": 0})
            flags[victim].update({"no_ult": True, "death_t": death_t})
    objs = td.objectives[(td.objectives["game_id"] == fight.game_id)
                         & (td.objectives["game_seconds"].between(t0, fight.end + CONTEST_AFTER))
                         & td.objectives["kind"].isin(["drake", "baron", "herald", "atakhan", "elder", "voidgrub",
                                                       "tower"])]
    return {
        "start": fight.start, "end": fight.end, "t0": t0, "t1": t1,
        "frames": frames, "players": players, "flags": flags,
        "kills": [{"t": k[0], "killer": k[1], "victim": k[3], "x": k[5], "y": k[6],
                   "our_death": k[4] == td.team_id} for k in fight.kills],
        "objectives": [{"t": int(o.game_seconds), "kind": o.kind, "us": o.team_id == td.team_id}
                       for o in objs.itertuples()],
        "first_victim": fight.first_victim, "first_death_us": fight.first_death_team == td.team_id,
        "score": f"{fight.kills_for}–{fight.kills_against}", "result": fight.result,
    }
