"""The rules page, and the bag counts printed in the rules."""

import re
from pathlib import Path

import pytest

from app.GameState import create_initial_bag
from app.Ingredient import Ingredient

ROOT = Path(__file__).parent.parent
SPIRITS = ("WHISKEY", "GIN", "RUM", "TEQUILA", "VODKA")
MIXERS = ("COLA", "SODA", "TONIC", "CRANBERRY")


def _bag_row(players: int) -> list[int]:
    """Players, each spirit, each mixer, all spirits, all mixers."""
    bag = create_initial_bag(players)
    spirits = [bag.count(Ingredient[s]) for s in SPIRITS]
    mixers = [bag.count(Ingredient[m]) for m in MIXERS]
    assert len(set(spirits)) == len(set(mixers)) == 1
    return [players, spirits[0], mixers[0], sum(spirits), sum(mixers)]


@pytest.mark.parametrize(
    "file, row",
    [
        ("Game Rules.md", r"^\| (\d+) \| (\d+) \| (\d+) \| (\d+) \| (\d+) \|$"),
        ("static/bar/data.js", r"^\s*\[(\d+), (\d+), (\d+), (\d+), (\d+)\],$"),
    ],
)
def test_the_rules_give_the_bag_for_each_number_of_players(file, row):
    found = re.findall(row, (ROOT / file).read_text(), re.M)
    assert [[int(n) for n in r] for r in found] == [_bag_row(n) for n in (2, 3, 4)]


def test_the_home_page_links_to_the_rules():
    """tests/ui/test_home_page.py follows the link in a browser."""
    assert 'href="/rules"' in (ROOT / "static" / "index.html").read_text()
    assert "rulebook.js" in (ROOT / "static" / "rules.html").read_text()
