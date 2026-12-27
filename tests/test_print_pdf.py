"""The print-and-play PDF (print/make_print_pdf.py): its cards match the game's,
and the home page's download link points at the file."""

import importlib.util
import re
from collections import Counter
from pathlib import Path

import pytest

from app.card import build_deck, build_order_deck
from app.cocktails import _RECIPES

ROOT = Path(__file__).parent.parent
_spec = importlib.util.spec_from_file_location(
    "make_print_pdf", ROOT / "print" / "make_print_pdf.py"
)
pdf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pdf)


def _key(ingredient) -> str:
    return {"WHISKEY": "WHISKY"}.get(ingredient.name, ingredient.name)


def test_the_printed_ability_cards_are_the_deck():
    printed = Counter(
        (c["type"].lower().replace(" ", "_"), c["name"]) for c in pdf.ability_cards()
    )
    assert printed == Counter((c.card_type, c.name) for c in build_deck())


def test_the_printed_orders_are_the_deck_with_their_bonuses():
    printed = Counter((c["name"], c["bonus"]) for c in pdf.order_cards())
    assert printed == Counter((c.name, c.bonus) for c in build_order_deck())


def test_the_printed_cocktails_follow_the_recipes():
    printed = {
        name: (Counter(dict(spirits)), Counter(dict(mixers)), Counter(specials), pts)
        for name, spirits, mixers, specials, pts in pdf.COCKTAILS
    }
    recipes = {
        name: (
            *(
                Counter({_key(k): n for k, n in part.items()})
                for part in (spirits, mixers, specials)
            ),
            pts,
        )
        for spirits, mixers, specials, pts, name in _RECIPES
    }
    assert printed == recipes


def test_the_home_page_links_to_the_pdf():
    html = (ROOT / "static" / "index.html").read_text()
    href = re.search(r'href="/(static/print/[^"]+\.pdf)"', html).group(1)
    assert (ROOT / href).read_bytes().startswith(b"%PDF-")


def test_every_font_is_embedded():
    """A font the PDF only names is swapped for whatever the phone or printer has."""
    data = pdf.OUT.read_bytes()
    fonts = re.findall(rb"/BaseFont\s*/([^\s/]+)", data)
    assert len(set(fonts)) == len(pdf.FONTS)
    # "ABCDEF+Name" is a font with the letters it needs stored in the file
    assert all(re.match(rb"[A-Z]{6}\+", f) for f in fonts), fonts
    assert data.count(b"/FontFile2") == len(pdf.FONTS)


def test_a_changed_design_must_be_rendered_again(tmp_path):
    """The committed PDF is what the script draws now."""
    out = tmp_path / "out.pdf"
    pdf.main(out)
    if out.read_bytes() != pdf.OUT.read_bytes():
        pytest.fail("Run `uv run python print/make_print_pdf.py` and commit the PDF")
