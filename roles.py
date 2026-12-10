"""Infer each player's role (TOP/JNG/MID/BOT/SUP) from where they are on the map early in the game.

GRID feeds do not label roles, and rosters are not in role order, so we infer them:

1. SUP: the player who bought a support item (World Atlas and its upgrades).
   Fallback: the lowest gold earned by the end of the laning window.
2. JNG: the most time spent outside the three lanes and the bases.
3. BOT: of the rest, the most time close to the support. This survives early lane swaps,
   because the bot laner moves together with the support.
4. MID: of the last two, the most time near the middle diagonal.
5. TOP: the last one.

Finally each player's most frequent role across all games wins, because pro players
almost always keep one role. A per-game guess is kept only for players with few games.
"""

import math
from collections import Counter, defaultdict

SUPPORT_ITEMS = {
    "World Atlas", "Runic Compass", "Bounty of Worlds", "Celestial Opposition", "Solstice Sleigh",
    "Bloodsong", "Dream Maker", "Zaz'Zak's Realmspike",
}

# Laning window and sampling step, in game seconds.
WINDOW_START, WINDOW_END, SAMPLE_STEP = 120, 840, 15

MAP_MAX = 14900.0
LANE_EDGE = 2800.0      # width of the top/left and bottom/right lane strips
MID_HALF_WIDTH = 1800.0  # distance from the diagonal that still counts as mid
BASE_SIZE = 3200.0
NEAR_SUPPORT = 2000.0


def zone(x: float, y: float) -> str:
    """Rough zone of a point on Summoner's Rift (blue base bottom-left, red base top-right)."""
    if (x < BASE_SIZE and y < BASE_SIZE) or (x > MAP_MAX - BASE_SIZE and y > MAP_MAX - BASE_SIZE):
        return "base"
    if abs(x - y) < MID_HALF_WIDTH * math.sqrt(2):
        return "mid"
    if x < LANE_EDGE or y > MAP_MAX - LANE_EDGE:
        return "top"
    if y < LANE_EDGE or x > MAP_MAX - LANE_EDGE:
        return "bot"
    return "jungle"


class GameSamples:
    """Collects position samples and support-item purchases for one game."""

    def __init__(self):
        self.last_sample = -SAMPLE_STEP
        self.zones = defaultdict(Counter)          # player_id -> Counter(zone)
        self.near_by_pair = defaultdict(int)       # (a, b) -> samples within NEAR_SUPPORT
        self.samples = defaultdict(int)            # player_id -> sample count
        self.team_of = {}                          # player_id -> team_id
        self.money = {}                            # player_id -> latest totalMoneyEarned in window
        self.support_buyers = set()

    def add_state(self, game_state: dict, seconds):
        if seconds is None or not (WINDOW_START <= seconds <= WINDOW_END):
            return
        if seconds - self.last_sample < SAMPLE_STEP:
            return
        self.last_sample = seconds
        for team in game_state.get("teams") or []:
            pts = []
            for p in team.get("players") or []:
                pos = p.get("position")
                pid = p.get("id")
                if not pos or pid is None:
                    continue
                x, y = pos.get("x", 0.0), pos.get("y", 0.0)
                self.team_of[pid] = team.get("id")
                self.zones[pid][zone(x, y)] += 1
                self.samples[pid] += 1
                if p.get("totalMoneyEarned") is not None:
                    self.money[pid] = p["totalMoneyEarned"]
                pts.append((pid, x, y))
            for i, (a, ax, ay) in enumerate(pts):
                for b, bx, by in pts[i + 1:]:
                    if math.hypot(ax - bx, ay - by) < NEAR_SUPPORT:
                        self.near_by_pair[(a, b)] += 1
                        self.near_by_pair[(b, a)] += 1

    def add_purchase(self, player_id, item_name):
        if item_name in SUPPORT_ITEMS:
            self.support_buyers.add(player_id)

    def infer(self) -> dict:
        """Return {player_id: role} for every player with samples."""
        roles = {}
        by_team = defaultdict(list)
        for pid, team_id in self.team_of.items():
            by_team[team_id].append(pid)

        for team_id, players in by_team.items():
            left = list(players)
            frac = lambda pid, z: self.zones[pid][z] / max(self.samples[pid], 1)

            buyers = [p for p in left if p in self.support_buyers]
            if len(buyers) == 1:
                sup = buyers[0]
            else:
                pool = buyers or left
                sup = min(pool, key=lambda p: self.money.get(p, float("inf")))
            roles[sup] = "SUP"
            left.remove(sup)
            if not left:
                continue

            jng = max(left, key=lambda p: frac(p, "jungle"))
            roles[jng] = "JNG"
            left.remove(jng)
            if not left:
                continue

            bot = max(left, key=lambda p: self.near_by_pair[(p, sup)] / max(self.samples[p], 1))
            roles[bot] = "BOT"
            left.remove(bot)
            if not left:
                continue

            mid = max(left, key=lambda p: frac(p, "mid"))
            roles[mid] = "MID"
            left.remove(mid)
            for p in left:
                roles[p] = "TOP"
        return roles


def settle_roles(per_game: dict, min_games: int = 3) -> dict:
    """per_game: {(game_id, player_id): role}. Returns the same keys with each player's usual role."""
    votes = defaultdict(Counter)
    for (_, pid), role in per_game.items():
        votes[pid][role] += 1
    usual = {pid: c.most_common(1)[0][0] for pid, c in votes.items() if sum(c.values()) >= min_games}
    return {key: usual.get(key[1], role) for key, role in per_game.items()}
