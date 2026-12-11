import pytest

from roles import (
    BASE_SIZE,
    LANE_EDGE,
    MAP_MAX,
    MID_HALF_WIDTH,
    NEAR_SUPPORT,
    SAMPLE_STEP,
    WINDOW_START,
    GameSamples,
    settle_roles,
    zone,
)


@pytest.mark.parametrize(
    ("point", "expected"),
    [
        ((BASE_SIZE / 2, BASE_SIZE / 2), "base"),
        ((LANE_EDGE / 2, MAP_MAX / 2), "top"),
        ((MAP_MAX - LANE_EDGE / 2, MAP_MAX / 2), "bot"),
        ((MAP_MAX / 2, MAP_MAX / 2), "mid"),
        ((MAP_MAX / 2, MAP_MAX / 2 + MID_HALF_WIDTH * 2), "jungle"),
    ],
)
def test_zone(point, expected):
    assert zone(*point) == expected


def test_infer_roles_from_game_samples():
    support_x = MAP_MAX - LANE_EDGE / 2
    support_y = MAP_MAX / 2
    game_state = {
        "teams": [
            {
                "id": "blue",
                "players": [
                    {"id": "support", "position": {"x": support_x, "y": support_y}},
                    {
                        "id": "jungle",
                        "position": {
                            "x": MAP_MAX / 2,
                            "y": MAP_MAX / 2 + MID_HALF_WIDTH * 2,
                        },
                    },
                    {
                        "id": "bot",
                        "position": {
                            "x": support_x - NEAR_SUPPORT / 2,
                            "y": support_y,
                        },
                    },
                    {
                        "id": "mid",
                        "position": {"x": MAP_MAX / 2, "y": MAP_MAX / 2},
                    },
                    {
                        "id": "top",
                        "position": {"x": LANE_EDGE / 2, "y": MAP_MAX / 2},
                    },
                ],
            }
        ]
    }
    samples = GameSamples()
    samples.add_purchase("support", "World Atlas")

    for sample_index in range(3):
        samples.add_state(game_state, WINDOW_START + sample_index * SAMPLE_STEP)

    assert samples.infer() == {
        "support": "SUP",
        "jungle": "JNG",
        "bot": "BOT",
        "mid": "MID",
        "top": "TOP",
    }


def test_settle_roles_uses_most_frequent_role():
    per_game = {
        (f"game-{game_number}", "player"): role
        for game_number, role in enumerate(["MID", "MID", "MID", "MID", "TOP"])
    }

    assert set(settle_roles(per_game).values()) == {"MID"}