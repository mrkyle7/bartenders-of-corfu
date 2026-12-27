"""Printable Bartenders of Corfu cards and boards (A4, print at 100%).

Cards are 62 x 87 mm: 1 mm under a standard 63 x 88 mm playing card, to stick
onto one. Mostly black line art; colour marks the spirit, mixer or special.

    uv run python print/make_print_pdf.py [out.pdf]

Writes static/print/bartenders-print-and-play.pdf by default, which the home
page offers as a download. Run it again after changing a card, a recipe or a
rule printed here (tests/test_print_pdf.py checks the cards match the game).
"""

import math
import sys
from pathlib import Path

from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

OUT = (
    Path(__file__).parent.parent / "static" / "print" / "bartenders-print-and-play.pdf"
)

# Embedded in the PDF. The built-in Helvetica and Times only name a font, so each
# phone or printer would swap in one of its own and the text would look different.
FONTS = {
    "Sans": "LiberationSans-Regular",
    "Sans-Bold": "LiberationSans-Bold",
    "Sans-Italic": "LiberationSans-Italic",
    "Serif": "LiberationSerif-Regular",
    "Serif-Bold": "LiberationSerif-Bold",
    "Serif-Italic": "LiberationSerif-Italic",
    "Serif-BoldItalic": "LiberationSerif-BoldItalic",
}
for _name, _file in FONTS.items():
    pdfmetrics.registerFont(
        TTFont(_name, Path(__file__).parent / "fonts" / f"{_file}.ttf")
    )

CW, CH = 62, 87  # card size, mm
GREY = HexColor("#9a9a9a")
LIGHT = HexColor("#cfcfcf")

# Ingredient colours (from the game's tokens; gin and whisky darkened so they
# show on white paper and stand apart from tequila).
ING = {
    "WHISKY": ("Whisky", "Wh", HexColor("#9c6a12"), white),
    "RUM": ("Rum", "Ru", HexColor("#8d2226"), white),
    "VODKA": ("Vodka", "Vo", HexColor("#6c6f72"), white),
    "GIN": ("Gin", "Gi", HexColor("#2f8a6a"), white),
    "TEQUILA": ("Tequila", "Te", HexColor("#f3a526"), black),
    "COLA": ("Cola", "Co", HexColor("#7a4730"), white),
    "SODA": ("Soda water", "So", HexColor("#6f9fc9"), white),
    "TONIC": ("Tonic water", "To", HexColor("#0f7f86"), white),
    "CRANBERRY": ("Cranberry", "Cr", HexColor("#d8343b"), white),
    "BITTERS": ("Bitters", "Bi", HexColor("#6b3d9c"), white),
    "COINTREAU": ("Cointreau", "Ct", HexColor("#6b3d9c"), white),
    "LEMON": ("Lemon", "Le", HexColor("#6b3d9c"), white),
    "SUGAR": ("Sugar", "Su", HexColor("#6b3d9c"), white),
    "VERMOUTH": ("Vermouth", "Ve", HexColor("#6b3d9c"), white),
}
SPIRITS = ["WHISKY", "RUM", "VODKA", "GIN", "TEQUILA"]
MIXERS = ["COLA", "SODA", "TONIC", "CRANBERRY"]
SPECIALS = ["BITTERS", "COINTREAU", "LEMON", "SUGAR", "VERMOUTH"]
PURPLE = ING["BITTERS"][2]


# ---------------------------------------------------------------- helpers
def M(v):
    return v * mm


def text(c, x, y, s, size=7, font="Sans", align="left", color=black):
    c.setFillColor(color)
    c.setFont(font, size)
    if align == "center":
        c.drawCentredString(M(x), M(y), s)
    elif align == "right":
        c.drawRightString(M(x), M(y), s)
    else:
        c.drawString(M(x), M(y), s)


def para(c, x, y, w, s, size=6.6, font="Sans", lead=1.2, align="left"):
    """Wrapped text from top line baseline y downward; returns next y."""
    c.setFillColor(black)
    for chunk in s.split("\n"):
        for line in simpleSplit(chunk, font, size, M(w)):
            text(c, x + (w / 2 if align == "center" else 0), y, line, size, font, align)
            y -= size * lead / mm * 1.0
    return y


def token(c, x, y, key, r=2.9, size=None):
    """An ingredient token: coloured disc with its two-letter code."""
    name, code, fill, ink = ING[key]
    c.setFillColor(fill)
    c.setStrokeColor(black)
    c.setLineWidth(0.4)
    special = key in SPECIALS
    if special:  # specials are diamonds, so they read without colour too
        p = c.beginPath()
        p.moveTo(M(x), M(y + r * 1.15))
        p.lineTo(M(x + r * 1.15), M(y))
        p.lineTo(M(x), M(y - r * 1.15))
        p.lineTo(M(x - r * 1.15), M(y))
        p.close()
        c.drawPath(p, fill=1, stroke=1)
    else:
        c.circle(M(x), M(y), M(r), fill=1, stroke=1)
    text(c, x, y - r * 0.33, code, size or r * 2.9, "Sans-Bold", "center", ink)


def any_spirit_token(c, x, y, r=2.9):
    """A 'any one spirit' token: disc split into the five spirit colours."""
    for i, k in enumerate(SPIRITS):
        c.setFillColor(ING[k][2])
        c.wedge(
            M(x - r), M(y - r), M(x + r), M(y + r), 90 + i * 72, 72, stroke=0, fill=1
        )
    c.setStrokeColor(black)
    c.setLineWidth(0.4)
    c.circle(M(x), M(y), M(r), fill=0, stroke=1)
    c.setFillColor(white)
    c.circle(M(x), M(y), M(r * 0.55), fill=1, stroke=0)
    text(c, x, y - r * 0.3, "?", r * 2.6, "Sans-Bold", "center")


def stroke(c, w=0.9, col=black):
    c.setStrokeColor(col)
    c.setLineWidth(w)
    c.setLineCap(1)
    c.setLineJoin(1)


def poly(c, pts, close=False, fill=False):
    p = c.beginPath()
    p.moveTo(M(pts[0][0]), M(pts[0][1]))
    for px, py in pts[1:]:
        p.lineTo(M(px), M(py))
    if close:
        p.close()
    c.drawPath(p, stroke=1, fill=1 if fill else 0)


# ---------------------------------------------------------------- icons
# Each icon draws in a box centred at (cx, cy), about 26 mm tall.
def icon_mic(c, cx, cy):
    stroke(c, 1.1)
    c.setFillColor(white)
    c.roundRect(M(cx - 4.5), M(cy + 2), M(9), M(12), M(4.5), stroke=1, fill=0)
    for i in range(1, 4):
        c.line(M(cx - 4.2), M(cy + 2 + i * 3), M(cx + 4.2), M(cy + 2 + i * 3))
    p = c.beginPath()
    p.arc(M(cx - 7), M(cy - 3), M(cx + 7), M(cy + 11), 180, 180)
    c.drawPath(p, stroke=1, fill=0)
    c.line(M(cx), M(cy - 3), M(cx), M(cy - 10))
    c.line(M(cx - 6), M(cy - 10), M(cx + 6), M(cy - 10))
    # music notes
    for nx, ny in ((cx + 10, cy + 8), (cx - 12, cy + 4)):
        c.setFillColor(black)
        c.ellipse(M(nx - 1.6), M(ny - 1.1), M(nx + 1.2), M(ny + 1.1), fill=1, stroke=0)
        c.line(M(nx + 1.1), M(ny), M(nx + 1.1), M(ny + 5.5))
        c.line(M(nx + 1.1), M(ny + 5.5), M(nx + 3.2), M(ny + 4))


def icon_bottle(c, cx, cy, h=22, label=None):
    stroke(c, 1.1)
    s = h / 22
    pts = [
        (-4, -11),
        (4, -11),
        (4, 1),
        (1.6, 5),
        (1.6, 10),
        (-1.6, 10),
        (-1.6, 5),
        (-4, 1),
    ]
    poly(c, [(cx + px * s, cy + py * s) for px, py in pts], close=True)
    c.rect(M(cx - 1.9 * s), M(cy + 10 * s), M(3.8 * s), M(1.6 * s), stroke=1, fill=0)
    c.rect(M(cx - 4 * s), M(cy - 7 * s), M(8 * s), M(5.5 * s), stroke=1, fill=0)
    if label:
        text(c, cx, cy - 5.6 * s, label, 4.5 * s, "Sans-Bold", "center")


def icon_store(c, cx, cy, code):
    stroke(c, 1.1)
    # shelf with three bottles
    for dx in (-8, 0, 8):
        icon_bottle(c, cx + dx, cy + 1, 16)
    stroke(c, 1.4)
    c.line(M(cx - 14), M(cy - 7.5), M(cx + 14), M(cy - 7.5))
    stroke(c, 0.9)
    c.line(M(cx - 12), M(cy - 7.5), M(cx - 12), M(cy - 11))
    c.line(M(cx + 12), M(cy - 7.5), M(cx + 12), M(cy - 11))


def glass_highball(c, cx, cy, h=22, bubbles=True):
    stroke(c, 1.1)
    w = h * 0.48
    poly(
        c,
        [
            (cx - w / 2, cy + h / 2),
            (cx - w / 2 * 0.85, cy - h / 2),
            (cx + w / 2 * 0.85, cy - h / 2),
            (cx + w / 2, cy + h / 2),
        ],
    )
    stroke(c, 0.6)
    c.line(
        M(cx - w / 2 * 0.95), M(cy + h * 0.25), M(cx + w / 2 * 0.95), M(cy + h * 0.25)
    )
    if bubbles:
        for bx, by, br in (
            (-1.5, -4, 0.8),
            (1.8, -1, 0.6),
            (-0.5, 2.5, 0.7),
            (2, 5, 0.5),
            (-2, 6, 0.5),
        ):
            c.circle(
                M(cx + bx * h / 22),
                M(cy + by * h / 22),
                M(br * h / 22),
                stroke=1,
                fill=0,
            )


def glass_rocks(c, cx, cy, h=14, ice=True):
    stroke(c, 1.1)
    w = h * 1.0
    poly(
        c,
        [
            (cx - w / 2, cy + h / 2),
            (cx - w / 2 * 0.88, cy - h / 2),
            (cx + w / 2 * 0.88, cy - h / 2),
            (cx + w / 2, cy + h / 2),
        ],
    )
    c.setLineWidth(2)
    c.line(M(cx - w / 2 * 0.88), M(cy - h / 2), M(cx + w / 2 * 0.88), M(cy - h / 2))
    if ice:
        stroke(c, 0.7)
        for ix, iy, rot in ((-2.2, -1.5, 12), (2.2, -0.8, -18), (0, 2.5, 30)):
            c.saveState()
            c.translate(M(cx + ix * h / 14), M(cy + iy * h / 14))
            c.rotate(rot)
            c.rect(
                M(-1.8 * h / 14),
                M(-1.8 * h / 14),
                M(3.6 * h / 14),
                M(3.6 * h / 14),
                stroke=1,
                fill=0,
            )
            c.restoreState()


def glass_shot(c, cx, cy, h=12):
    stroke(c, 1.1)
    w = h * 0.75
    poly(
        c,
        [
            (cx - w / 2, cy + h / 2),
            (cx - w / 2 * 0.7, cy - h / 2),
            (cx + w / 2 * 0.7, cy - h / 2),
            (cx + w / 2, cy + h / 2),
        ],
    )
    c.setLineWidth(2.2)
    c.line(M(cx - w / 2 * 0.7), M(cy - h / 2), M(cx + w / 2 * 0.7), M(cy - h / 2))


def glass_martini(c, cx, cy, h=22):
    stroke(c, 1.1)
    top = cy + h / 2
    poly(
        c,
        [(cx - h * 0.42, top), (cx, top - h * 0.45), (cx + h * 0.42, top)],
        close=True,
    )
    c.line(M(cx), M(top - h * 0.45), M(cx), M(cy - h / 2))
    c.line(M(cx - h * 0.2), M(cy - h / 2), M(cx + h * 0.2), M(cy - h / 2))
    # cocktail stick with olive
    stroke(c, 0.8)
    c.line(M(cx - h * 0.05), M(top - h * 0.3), M(cx + h * 0.3), M(top + h * 0.08))
    c.circle(M(cx + h * 0.08), M(top - h * 0.16), M(h * 0.06), stroke=1, fill=0)


def icon_refresher(c, cx, cy):
    glass_highball(c, cx - 5, cy, 22)
    stroke(c, 1.1)
    poly(c, [(cx + 8, cy + 7), (cx + 8, cy - 5)])
    poly(c, [(cx + 5.5, cy - 2.5), (cx + 8, cy - 5.5), (cx + 10.5, cy - 2.5)])
    text(c, cx + 8, cy - 10, "-1 Drunk Level", 6, "Sans-Bold", "center")


def icon_straw(c, cx, cy):
    glass_highball(c, cx - 1, cy - 2, 20, bubbles=False)
    stroke(c, 1.6)
    p = c.beginPath()
    p.moveTo(M(cx + 1), M(cy - 9))
    p.lineTo(M(cx + 3), M(cy + 9))
    p.curveTo(M(cx + 3.3), M(cy + 11.5), M(cx + 5), M(cy + 12.5), M(cx + 7), M(cy + 12))
    p.lineTo(M(cx + 11), M(cy + 10.5))
    c.drawPath(p, stroke=1, fill=0)
    stroke(c, 0.6)
    for i in range(4):
        y = cy + 8.4 + i * 0.7
        c.line(M(cx + 2.2 + i * 0.25), M(y), M(cx + 3.9 + i * 0.25), M(y - 0.2))
    text(c, cx - 1, cy - 4, "x2", 9, "Sans-Bold", "center")


def icon_umbrella(c, cx, cy):
    glass_martini(c, cx - 3, cy - 3, 18)
    stroke(c, 1.1)
    ux, uy = cx + 5, cy + 9
    p = c.beginPath()
    p.moveTo(M(ux - 8), M(uy))
    p.curveTo(M(ux - 7), M(uy + 6), M(ux + 7), M(uy + 6), M(ux + 8), M(uy))
    for i in range(4):
        x0 = ux + 8 - i * 4
        p.curveTo(M(x0 - 1), M(uy + 1.2), M(x0 - 3), M(uy + 1.2), M(x0 - 4), M(uy))
    c.drawPath(p, stroke=1, fill=0)
    c.line(M(ux), M(uy + 4.5), M(ux - 4), M(uy - 11))
    text(c, cx - 11, cy - 8, "x2", 9, "Sans-Bold", "center")


def icon_medal(c, cx, cy, code=None):
    cy += 2
    stroke(c, 1.1)
    poly(
        c,
        [
            (cx - 3.5, cy - 1),
            (cx - 6, cy - 10),
            (cx - 3, cy - 8.5),
            (cx - 1.3, cy - 11),
            (cx, cy - 3),
        ],
    )
    poly(
        c,
        [
            (cx + 3.5, cy - 1),
            (cx + 6, cy - 10),
            (cx + 3, cy - 8.5),
            (cx + 1.3, cy - 11),
            (cx, cy - 3),
        ],
    )
    n = 16
    pts = []
    for i in range(n * 2):
        a = math.pi * i / n
        r = 8 if i % 2 == 0 else 7
        pts.append((cx + r * math.cos(a), cy + 4 + r * math.sin(a)))
    c.setFillColor(white)
    poly(c, pts, close=True, fill=True)
    c.circle(M(cx), M(cy + 4), M(5.3), stroke=1, fill=0)
    text(c, cx, cy + 2, "+2", 10, "Sans-Bold", "center")


def icon_greedy(c, cx, cy):
    cy += 2
    # three tokens dropping into an open hand-ish scoop: tokens + arrow + glass
    stroke(c, 1)
    for i, dx in enumerate((-6, 0, 6)):
        c.circle(M(cx + dx), M(cy + 9 + (i % 2) * 2), M(2.6), stroke=1, fill=0)
    poly(c, [(cx, cy + 5), (cx, cy - 1)])
    poly(c, [(cx - 2, cy + 1), (cx, cy - 1.5), (cx + 2, cy + 1)])
    glass_rocks(c, cx, cy - 8, 11, ice=False)
    text(c, cx, cy - 9.5, "FREE", 5.5, "Sans-Bold", "center")


def icon_entrepreneur(c, cx, cy):
    stroke(c, 1)
    for i in range(4):
        c.ellipse(
            M(cx - 13),
            M(cy - 10 + i * 3),
            M(cx - 1),
            M(cy - 6 + i * 3),
            stroke=1,
            fill=0,
        )
    c.setFillColor(white)
    c.ellipse(M(cx - 13), M(cy - 1), M(cx - 1), M(cy + 3), stroke=1, fill=1)
    c.circle(M(cx + 6), M(cy + 3), M(7), stroke=1, fill=0)
    text(c, cx + 6, cy + 0.2, "£", 13, "Sans-Bold", "center")
    text(c, cx + 6, cy - 9, "FREE", 5.5, "Sans-Bold", "center")


def icon_toilet(c, cx, cy):
    cy += 2
    stroke(c, 1.1)
    c.roundRect(M(cx - 9), M(cy + 2), M(7), M(11), M(1.2), stroke=1, fill=0)  # cistern
    p = c.beginPath()  # bowl
    p.moveTo(M(cx - 2), M(cy + 2))
    p.lineTo(M(cx + 10), M(cy + 2))
    p.curveTo(M(cx + 10), M(cy - 4), M(cx + 5), M(cy - 6), M(cx + 2), M(cy - 6))
    p.lineTo(M(cx + 2), M(cy - 11))
    p.lineTo(M(cx - 6), M(cy - 11))
    p.lineTo(M(cx - 4), M(cy - 6))
    p.curveTo(M(cx - 6), M(cy - 5), M(cx - 6), M(cy - 1), M(cx - 2), M(cy + 2))
    c.drawPath(p, stroke=1, fill=0)
    c.line(M(cx - 2), M(cy + 3.4), M(cx + 10.5), M(cy + 3.4))
    text(c, cx + 16, cy + 6, "FREE", 5.5, "Sans-Bold", "center")


def icon_ice(c, cx, cy):
    cy += 1.5
    glass_rocks(c, cx, cy - 4, 15, ice=True)
    stroke(c, 0.9)
    for dx in (-6, 6):
        c.saveState()
        c.translate(M(cx + dx), M(cy + 9))
        c.rotate(15 if dx > 0 else -12)
        c.roundRect(M(-3), M(-3), M(6), M(6), M(0.8), stroke=1, fill=0)
        c.line(M(-1.8), M(1.6), M(-0.2), M(1.6))
        c.restoreState()


# ---------------------------------------------------------------- card frame
def card_band(c, x, y, colors, label, dark_text):
    """Colour strip across the top of the card, bleeding to the cut edge."""
    bh = 7
    n = len(colors)
    for i, col in enumerate(colors):
        c.setFillColor(col)
        c.rect(
            M(x + CW * i / n), M(y + CH - bh), M(CW / n + 0.05), M(bh), stroke=0, fill=1
        )
    if (
        n > 1 or label == "ORDER"
    ):  # striped band: white pill behind the label so it reads
        c.setFillColor(white)
        tw = c.stringWidth(label, "Sans-Bold", 7.5) / mm + 4
        c.roundRect(
            M(x + CW / 2 - tw / 2),
            M(y + CH - bh + 1.4),
            M(tw),
            M(4.2),
            M(2),
            stroke=0,
            fill=1,
        )
        dark_text = True
    text(
        c,
        x + CW / 2,
        y + CH - bh + 2.3,
        label,
        7.5,
        "Sans-Bold",
        "center",
        black if dark_text else white,
    )


def card_outline(c, x, y):
    c.setStrokeColor(GREY)
    c.setLineWidth(0.3)
    c.roundRect(M(x), M(y), M(CW), M(CH), M(3), stroke=1, fill=0)


def points_badge(c, x, y, pts):
    """Points in a circle, bottom-right of the card."""
    bx, by = x + CW - 7.5, y + 7.5
    stroke(c, 1)
    c.setFillColor(white)
    c.circle(M(bx), M(by), M(4.6), stroke=1, fill=1)
    text(
        c,
        bx,
        by - 0.4,
        str(pts),
        11 if len(str(pts)) < 2 else 9,
        "Sans-Bold",
        "center",
    )
    text(c, bx, by - 3.3, "PTS", 3.6, "Sans-Bold", "center")


def ability_card(c, x, y, d):
    card_band(c, x, y, d["colors"], d["type"], d.get("dark", False))
    text(
        c,
        x + CW / 2,
        y + CH - 13.5,
        d["name"],
        10.5 if len(d["name"]) < 20 else 9,
        "Sans-Bold",
        "center",
    )
    d["icon"](c, x + CW / 2, y + CH - 32)
    # cost
    cy = y + 39
    stroke(c, 0.5, GREY)
    c.line(M(x + 4), M(cy + 4.5), M(x + CW - 4), M(cy + 4.5))
    text(c, x + 4.5, cy + 1.6, "CLAIM WITH", 5, "Sans-Bold")
    tx = x + 4.5 + 3
    ty = cy - 3.2
    for key in d["cost"]:
        if key == "ANY":
            any_spirit_token(c, tx, ty)
        else:
            token(c, tx, ty, key)
        tx += 6.8
    text(c, tx - 2.5, ty - 1.1, d["cost_text"], 6.3, "Sans")
    stroke(c, 0.5, GREY)
    c.line(M(x + 4), M(cy - 7.5), M(x + CW - 4), M(cy - 7.5))
    # effect
    para(c, x + 4.5, cy - 12, CW - 9, d["effect"], 7.2, lead=1.25)
    points_badge(c, x, y, d["points"])


def order_card(c, x, y, d):
    card_band(c, x, y, d["colors"], "ORDER", d.get("dark", False))
    # double frame line marks the order deck apart from the ability deck
    stroke(c, 0.6)
    c.roundRect(M(x + 2), M(y + 2), M(CW - 4), M(CH - 7 - 3), M(2), stroke=1, fill=0)
    text(
        c,
        x + CW / 2,
        y + CH - 14,
        d["name"],
        10.5 if len(d["name"]) < 18 else 9,
        "Sans-Bold",
        "center",
    )
    d["icon"](c, x + CW / 2, y + CH - 30)
    # recipe lines
    ry = y + 44
    stroke(c, 0.5, GREY)
    c.line(M(x + 5), M(ry + 4.5), M(x + CW - 5), M(ry + 4.5))
    recipe = d["recipe"]
    two = len(recipe) > 4
    for i, (key, label) in enumerate(recipe):
        lx = x + 8 + (27 if two and i >= 4 else 0)
        ly = ry - (i % 4 if two else i) * 6.4
        if two:
            label = label.replace(" (special)", "")
        if key == "ICE":
            stroke(c, 0.6)
            c.roundRect(
                M(lx - 2.6), M(ly - 2.6), M(5.2), M(5.2), M(0.8), stroke=1, fill=0
            )
        else:
            token(c, lx, ly, key, r=2.6)
        text(c, lx + 4.5, ly - 1.1, label, 6.8)
    y_note = y + 13.5
    para(c, x + 5, y_note + 3.6, CW - 22, d["note"], 5.8)
    # bonus badge
    bx, by = x + CW - 9, y + 9
    stroke(c, 1)
    c.setFillColor(white)
    c.circle(M(bx), M(by), M(5.2), stroke=1, fill=1)
    text(c, bx, by - 0.6, "+%d" % d["bonus"], 10.5, "Sans-Bold", "center")
    text(c, bx, by - 3.6, "BONUS", 3.3, "Sans-Bold", "center")
    text(c, x + 5, y + 5, "Drink scores %s" % d["scores"], 5.8, "Sans-Italic")


# ---------------------------------------------------------------- card data
def spirit_name(k):
    return ING[k][0]


KARAOKE = [
    ("Sea Shanty", "RUM"),
    ("Cringey Crooner", "GIN"),
    ("Dazzling Duet", "TEQUILA"),
    ("Party Tune", "VODKA"),
    ("Ballad Master", "WHISKY"),
]


def ability_cards():
    cards = []
    for name, s in KARAOKE:
        cards.append(
            dict(
                type="KARAOKE",
                name=name,
                colors=[ING[s][2]],
                dark=s == "TEQUILA",
                icon=icon_mic,
                cost=[s, s],
                cost_text="+ Drunk Level 3 or more",
                effect="Get up and sing! Sing three karaoke songs and you win on the spot. "
                "The cost stays in your bladder.",
                points=5,
            )
        )
    for s in SPIRITS:
        nm = spirit_name(s)
        cards.append(
            dict(
                type="STORE",
                name=nm + " Store",
                colors=[ING[s][2]],
                dark=s == "TEQUILA",
                icon=lambda c, x, y, code=ING[s][1]: icon_store(c, x, y, code),
                cost=[s],
                cost_text="",
                effect="ALL the %s in your bladder moves onto this card. Pour or drink "
                "stored %s on your turn whenever you like (free). A wee doesn't "
                "flush it." % (nm.lower(), nm.lower()),
                points=1,
            )
        )
    for m in MIXERS:
        nm = spirit_name(m)
        cards.append(
            dict(
                type="REFRESHER",
                name=nm.replace(" water", "") + " Refresher",
                colors=[ING[m][2]],
                icon=icon_refresher,
                cost=[m, m],
                cost_text="",
                effect="%s always sobers you up by 1, even when you drink spirits with it. "
                "The cost stays in your bladder." % nm,
                points=1,
            )
        )
    for name, ic in (("Bendy Straw", icon_straw), ("Cocktail Umbrella", icon_umbrella)):
        cards.append(
            dict(
                type="CUP DOUBLER",
                name=name,
                colors=[ING[s][2] for s in SPIRITS],
                icon=ic,
                cost=["ANY", "ANY", "ANY"],
                cost_text="of one spirit",
                effect="Put it on one of your glasses for good: drinks sold from that "
                "glass score double, except cocktails. The cost stays.",
                points=2,
            )
        )
    for s in SPIRITS:
        nm = spirit_name(s)
        cards.append(
            dict(
                type="SPECIALIST",
                name=nm + " Specialist",
                colors=[ING[s][2]],
                dark=s == "TEQUILA",
                icon=icon_medal,
                cost=[s, s],
                cost_text="",
                effect="+2 on every drink you sell with %s in it, except cocktails "
                "(added after doubling). The cost stays." % nm.lower(),
                points=2,
            )
        )
    for name, s, ic, what in (
        ("Greedy Bartender", "RUM", icon_greedy, "Taking ingredients"),
        ("Entrepreneur", "VODKA", icon_entrepreneur, "Selling"),
        ("Weak Bladder", "GIN", icon_toilet, "Going for a wee"),
    ):
        cards.append(
            dict(
                type="FREE ACTION",
                name=name,
                colors=[ING[s][2]],
                icon=ic,
                cost=[s, s, s],
                cost_text="",
                effect="%s is a free action, once a turn: before or after your main "
                "action, which can't be the same thing. The cost stays." % what,
                points=2,
            )
        )
    for _ in range(3):
        cards.append(
            dict(
                type="ICE",
                name="Ice Bucket",
                colors=[ING[s][2] for s in SPIRITS],
                icon=icon_ice,
                cost=["ANY", "ANY"],
                cost_text="of one spirit",
                effect="Comes with 2 ice tokens. Each sells one double with no mixer "
                '"on the rocks" (not tequila), then it\'s gone. The cost stays.',
                points=1,
            )
        )
    return cards


SIMPLE = [
    ("Vodka and Cola", "VODKA", "COLA"),
    ("Vodka Soda", "VODKA", "SODA"),
    ("Vodka Tonic", "VODKA", "TONIC"),
    ("Vodka Cranberry", "VODKA", "CRANBERRY"),
    ("Rum and Cola", "RUM", "COLA"),
    ("Whisky and Cola", "WHISKY", "COLA"),
    ("Whisky Soda", "WHISKY", "SODA"),
    ("Gin and Tonic", "GIN", "TONIC"),
]
ROCKS = [
    ("Vodka on the Rocks", "VODKA"),
    ("Rum on the Rocks", "RUM"),
    ("Whisky on the Rocks", "WHISKY"),
    ("Gin on the Rocks", "GIN"),
]
COCKTAILS = [  # name, spirits, mixers, specials, points
    (
        "Long Island Iced Tea",
        [("GIN", 1), ("VODKA", 1), ("TEQUILA", 1), ("RUM", 1)],
        [("COLA", 1)],
        ["SUGAR", "LEMON"],
        15,
    ),
    ("Mojito", [("RUM", 2)], [("SODA", 1)], ["SUGAR"], 10),
    ("Old Fashioned", [("WHISKY", 3)], [], ["BITTERS"], 10),
    ("Margarita", [("TEQUILA", 2)], [], ["COINTREAU", "LEMON"], 10),
    ("Cosmopolitan", [("VODKA", 1)], [("CRANBERRY", 1)], ["COINTREAU", "LEMON"], 10),
    ("Gin Martini", [("GIN", 3)], [], ["VERMOUTH"], 10),
    ("Vodka Martini", [("VODKA", 3)], [], ["VERMOUTH"], 10),
    ("Tom Collins", [("GIN", 1)], [("SODA", 1)], ["LEMON", "SUGAR"], 10),
    ("Manhattan", [("WHISKY", 2)], [], ["VERMOUTH", "BITTERS"], 10),
]


def order_cards():
    cards = []
    for name, s, m in SIMPLE:
        cards.append(
            dict(
                name=name,
                colors=[ING[s][2], ING[m][2]],
                dark=False,
                icon=lambda c, x, y: glass_highball(c, x, y, 20),
                recipe=[
                    (s, "1 or 2 %s" % spirit_name(s).lower()),
                    (m, "%s (any amount)" % spirit_name(m).lower()),
                ],
                note="Single or double. Nothing else in the glass.",
                bonus=2,
                scores="1 (single) or 3 (double)",
            )
        )
    for name, s in ROCKS:
        cards.append(
            dict(
                name=name,
                colors=[ING[s][2]],
                icon=lambda c, x, y: glass_rocks(c, x, y, 15),
                recipe=[(s, "2 %s" % spirit_name(s).lower()), ("ICE", "an ice token")],
                note="No mixer. Needs an ice token from an Ice Bucket.",
                bonus=2,
                scores="3",
            )
        )
    cards.append(
        dict(
            name="Tequila Slammer",
            colors=[ING["TEQUILA"][2]],
            dark=True,
            icon=lambda c, x, y: glass_shot(c, x, y, 13),
            recipe=[("TEQUILA", "2 tequila")],
            note="Nothing else in the glass.",
            bonus=3,
            scores="3",
        )
    )
    for name, spirits, mixers, specials, pts in COCKTAILS:
        recipe = [(k, "%d %s" % (n, spirit_name(k).lower())) for k, n in spirits]
        recipe += [(k, "%d %s" % (n, spirit_name(k).lower())) for k, n in mixers]
        recipe += [(k, spirit_name(k).lower() + " (special)") for k in specials]
        cards.append(
            dict(
                name=name,
                colors=[PURPLE],
                icon=lambda c, x, y: glass_martini(c, x, y, 16),
                recipe=recipe,
                note="Exactly this, nothing extra.",
                bonus=5 if pts == 15 else 4,
                scores=str(pts),
            )
        )
    return cards


# ---------------------------------------------------------------- sheets
def card_sheet(c, items, draw, title):
    pw, ph = A4
    cols, rows = 3, 3
    gx = (pw / mm - cols * CW) / 2
    gy = (ph / mm - rows * CH) / 2
    for i, d in enumerate(items):
        col, row = i % cols, i // cols
        x = gx + col * CW
        y = ph / mm - gy - (row + 1) * CH
        c.saveState()
        p = c.beginPath()
        p.roundRect(M(x), M(y), M(CW), M(CH), M(3))
        c.clipPath(p, stroke=0, fill=0)
        draw(c, x, y, d)
        c.restoreState()
        card_outline(c, x, y)
    # crop marks on every cut line, in the margin
    c.setStrokeColor(black)
    c.setLineWidth(0.3)
    used_rows = (len(items) + cols - 1) // cols
    top = ph / mm - gy
    bottom = top - used_rows * CH
    for i in range(cols + 1):
        x = gx + i * CW
        c.line(M(x), M(top + 2), M(x), M(top + 8))
        c.line(M(x), M(bottom - 2), M(x), M(bottom - 8))
    for j in range(used_rows + 1):
        y = top - j * CH
        c.line(M(gx - 8), M(y), M(gx - 2), M(y))
        c.line(M(gx + cols * CW + 2), M(y), M(gx + cols * CW + 8), M(y))
    text(
        c,
        pw / mm / 2,
        5,
        "Bartenders of Corfu  ·  %s  ·  cards 62 x 87 mm: print at 100%% (actual size)"
        % title,
        6.5,
        "Sans",
        "center",
        GREY,
    )
    c.showPage()


def space(c, x, y, r, col=black, dash=False, w=0.8, label=None, lsize=5.5):
    stroke(c, w, col)
    if dash:
        c.setDash(2, 1.5)
    c.circle(M(x), M(y), M(r), stroke=1, fill=0)
    c.setDash()
    if label:
        text(c, x, y - lsize / 2 / 2.835 * 0.8, label, lsize, "Sans", "center", GREY)


TOK_R = 13.5  # chip space radius: 27 mm across, for 25 mm chips
PITCH = 28.5  # centre-to-centre distance between chip spaces


def player_mat(c):
    pw, ph = landscape(A4)
    c.setPageSize((pw, ph))
    W, H = pw / mm, ph / mm
    stroke(c, 1.2)
    c.roundRect(M(6), M(6), M(W - 12), M(H - 12), M(4), stroke=1, fill=0)

    # two glasses: 5 spirit/mixer spaces, 2 special spaces on top
    for gi, gx in enumerate((38, 98)):
        base = 11
        top = base + 5 * PITCH + 4
        stroke(c, 1.4)
        poly(c, [(gx - 19, top), (gx - 16.5, base), (gx + 16.5, base), (gx + 19, top)])
        c.setLineWidth(3)
        c.line(M(gx - 16.5), M(base), M(gx + 16.5), M(base))
        for k in range(5):
            space(c, gx, base + 16 + k * PITCH, TOK_R, LIGHT)
        sy = top + 16
        for dx in (-PITCH / 2 - 0.3, PITCH / 2 + 0.3):
            stroke(c, 1, PURPLE)
            c.setDash(2, 1.5)
            c.circle(M(gx + dx), M(sy), M(TOK_R), stroke=1, fill=0)
            c.setDash()
        text(c, gx, sy + 16.5, "GLASS %d" % (gi + 1), 9, "Sans-Bold", "center")
        text(c, gx, sy + 16.5 - 3.6, "specials", 5.5, "Sans", "center", PURPLE)

    rx0 = 131
    text(c, rx0, H - 19, "BARTENDER'S MAT", 15, "Sans-Bold")
    text(c, rx0 + 75, H - 19, "Name: ______________________", 9)

    # bladder: 8 spaces, toilet tokens cover spaces 8, 7, 6, 5
    by = H - 28
    text(c, rx0, by, "BLADDER", 11, "Sans-Bold")
    text(
        c,
        rx0 + 22,
        by,
        "Each wee covers one space with a toilet token: 8, then 7, 6, 5.",
        6.5,
    )
    for k in range(8):
        col, row = k % 4, k // 4
        x = rx0 + TOK_R + col * PITCH
        y = by - 3 - TOK_R - row * PITCH
        space(c, x, y, TOK_R, LIGHT)
        text(
            c,
            x - TOK_R + 1,
            y + TOK_R - 3,
            str(k + 1),
            7,
            "Sans-Bold",
            "left",
            GREY,
        )
        if k >= 4:
            text(c, x, y - 1, "WC %d" % (8 - k), 6, "Sans", "center", GREY)
    bottom = by - 3 - 2 * TOK_R - PITCH

    # drunk track
    dy = bottom - 24
    text(c, rx0, dy + 20.3, "DRUNK LEVEL", 11, "Sans-Bold")
    text(
        c,
        rx0 + 30,
        dy + 20.3,
        "Drunk Level 2+: clear orders. 3+: swipe abilities, sing karaoke. Above 5: you're out.",
        6.3,
    )
    levels = [
        ("0", "Sober"),
        ("1", "Merry"),
        ("2", "Tipsy"),
        ("3", "Squiffy"),
        ("4", "Sozzled"),
        ("5", "Legless"),
    ]
    cw = 22.5
    for k, (n, nm) in enumerate(levels):
        x = rx0 + k * cw
        stroke(c, 0.9)
        c.rect(M(x), M(dy), M(cw), M(18), stroke=1, fill=0)
        text(c, x + cw / 2, dy + 10, n, 13, "Sans-Bold", "center")
        text(c, x + cw / 2, dy + 5.5, nm, 6.5, "Sans", "center")
        text(
            c,
            x + cw / 2,
            dy + 1.8,
            "take %d" % (3 + k),
            5.5,
            "Sans",
            "center",
            GREY,
        )
    hx = rx0 + 6 * cw
    stroke(c, 1.4)
    c.rect(M(hx), M(dy), M(cw), M(18), stroke=1, fill=0)
    c.setLineWidth(2.2)
    c.line(M(hx + cw / 2), M(dy + 8), M(hx + cw / 2), M(dy + 15))
    c.line(M(hx + cw / 2 - 3.5), M(dy + 11.5), M(hx + cw / 2 + 3.5), M(dy + 11.5))
    text(c, hx + cw / 2, dy + 3, "HOSPITAL", 6, "Sans-Bold", "center")

    # reserved order (card upright)
    ox, oy = rx0, 7
    stroke(c, 0.8, GREY)
    c.setDash(3, 2)
    c.roundRect(M(ox), M(oy), M(63), M(88), M(3), stroke=1, fill=0)
    c.setDash()
    text(c, ox + 31.5, oy + 46, "RESERVED ORDER", 8, "Sans-Bold", "center", GREY)
    text(c, ox + 31.5, oy + 41, "(one at a time)", 6, "Sans", "center", GREY)

    # toilet tokens home
    tx = ox + 70
    text(c, tx, dy - 6, "TOILET TOKENS", 8, "Sans-Bold")
    for k in range(4):
        space(
            c,
            tx + TOK_R + (k % 2) * PITCH,
            dy - 10 - TOK_R - (k // 2) * PITCH,
            TOK_R,
            LIGHT,
        )
    para(
        c,
        tx + 2 * PITCH + 2,
        dy - 12,
        W - 8 - (tx + 2 * PITCH + 2),
        "Go for a wee: empty your bladder into the bag, sober up 1 and put a toilet token on your "
        "bladder (8, then 7, 6, 5).",
        6.5,
    )
    c.showPage()


def bar_board(c):
    pw, ph = landscape(A4)
    c.setPageSize((pw, ph))
    W, H = pw / mm, ph / mm
    stroke(c, 1.2)
    c.roundRect(M(6), M(6), M(W - 12), M(H - 12), M(4), stroke=1, fill=0)
    text(c, 14, H - 18, "THE BAR", 16, "Sans-Bold")
    text(
        c,
        14,
        H - 24,
        "Refill the open display from the bag at the start of each turn. "
        "A special drawn while refilling goes to the specials tray.",
        7.5,
    )
    # open display
    dy = H - 60
    text(c, W / 2, dy + 22, "OPEN DISPLAY", 11, "Sans-Bold", "center")
    text(
        c,
        W / 2,
        dy + 17,
        "5 spirits and mixers, for anyone to take",
        7,
        "Sans",
        "center",
    )
    for k in range(5):
        space(c, W / 2 + (k - 2) * (PITCH + 3), dy, TOK_R, black, w=1.2)
    # specials tray: room for all 10 specials (2 of each), in two rows
    ty, th = 14, 92
    text(c, W / 2, ty + th + 5, "SPECIALS TRAY", 11, "Sans-Bold", "center", PURPLE)
    stroke(c, 1.2, PURPLE)
    c.roundRect(M(60), M(ty), M(W - 120), M(th), M(6), stroke=1, fill=0)
    for row in range(2):
        for k in range(5):
            stroke(c, 0.8, PURPLE)
            c.setDash(2, 1.5)
            c.circle(
                M(W / 2 + (k - 2) * (PITCH + 3)),
                M(ty + th / 2 + (0.5 - row) * (PITCH + 3)),
                M(TOK_R),
                stroke=1,
                fill=0,
            )
            c.setDash()
    text(
        c,
        W / 2,
        9,
        "Card rows go on the Orders and Ability Cards sheets.",
        7,
        "Sans-Italic",
        "center",
    )
    c.showPage()


def face(c, fx, fy, R, who):
    """A bar person's face, line art. The big open mouth is where drunk chips go."""

    def arc(r, a0, a1, n=48):
        """Points on a circle round the head's centre, angles in degrees."""
        return [
            (
                fx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
                fy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n)),
            )
            for i in range(n + 1)
        ]

    def curve(pts, w=1.3):
        """One bezier through (offset x, offset y) points given as fractions of R."""
        stroke(c, w)
        c.bezier(*[M(v) for px, py in pts for v in (fx + px * R, fy + py * R)])

    ey = fy + R * 0.32
    stroke(c, 1.3)
    c.setFillColor(white)
    for sx in (-1, 1):  # ears
        c.ellipse(
            M(fx + sx * R - 4),
            M(fy - 2),
            M(fx + sx * R + 4),
            M(fy + 11),
            stroke=1,
            fill=1,
        )
    c.circle(M(fx), M(fy), M(R), stroke=1, fill=1)

    if who == 0:  # slick side parting, handlebar moustache, bow tie
        curve([(-0.94, 0.34), (-0.7, 0.75), (-0.5, 0.72), (-0.3, 0.95)])
        curve([(-0.3, 0.95), (0.1, 0.6), (0.7, 0.75), (0.94, 0.34)])
        for k in range(3):  # combed strands
            d = 0.09 * (k + 1)
            curve(
                [
                    (-0.2 + d, 0.88),
                    (0.2 + d, 0.66 + d / 3),
                    (0.55 + d / 2, 0.72),
                    (0.78 + d / 5, 0.55 + d / 8),
                ],
                0.6,
            )
        for sx in (-1, 1):
            curve(
                [(0, 0.0), (sx * 0.25, 0.1), (sx * 0.5, -0.12), (sx * 0.62, 0.1)], 2.6
            )
        stroke(c, 1.3)
        by = fy - R - 4.5
        for sx in (-1, 1):
            poly(
                c,
                [(fx, by), (fx + sx * 10, by + 4), (fx + sx * 10, by - 4)],
                close=True,
            )
    elif who == 1:  # curly hair, earrings, freckles
        for i in range(9):
            t = math.pi * (0.08 + 0.84 * i / 8)
            c.circle(
                M(fx + R * 0.98 * math.cos(t)),
                M(fy + R * 0.98 * math.sin(t)),
                M(R * 0.2),
                stroke=1,
                fill=1,
            )
        for sx in (-1, 1):
            c.circle(M(fx + sx * R), M(fy - 4.5), M(2.4), stroke=1, fill=0)
            c.setFillColor(black)
            for dx, dy in ((-3, 0), (0, -2), (3, 0)):
                c.circle(
                    M(fx + sx * R * 0.6 + dx),
                    M(fy + R * 0.08 + dy),
                    M(0.5),
                    stroke=0,
                    fill=1,
                )
            c.setFillColor(white)
    elif who == 2:  # bald, big beard
        poly(
            c,
            [(fx - R * 0.6, fy + R * 0.1)]
            + arc(R, 176, 364)
            + [(fx + R * 0.6, fy + R * 0.1)],
        )
        curve([(-0.6, 0.1), (-0.3, -0.08), (0.3, -0.08), (0.6, 0.1)])
        stroke(c, 0.6)
        for ring in (0.9, 0.96):
            for i in range(12):
                t = math.radians(190 + 160 * (i + (0.5 if ring > 0.9 else 0)) / 12)
                x, y = fx + R * ring * math.cos(t), fy + R * ring * math.sin(t)
                c.line(M(x), M(y), M(x - 1.6 * math.cos(t)), M(y - 1.6 * math.sin(t)))
        curve(
            [(-0.45, 0.72), (-0.35, 0.82), (-0.25, 0.86), (-0.12, 0.88)], 0.7
        )  # shine
    else:  # baseball cap and sunglasses
        poly(c, arc(R + 1.5, 28, 152), close=True, fill=True)
        poly(
            c,
            [
                (fx + R * 0.1, fy + R * 0.49),
                (fx + R * 1.28, fy + R * 0.42),
                (fx + R * 1.24, fy + R * 0.56),
                (fx + R * 0.86, fy + R * 0.64),
                (fx + R * 0.3, fy + R * 0.62),
            ],
            close=True,
            fill=True,
        )
        c.circle(M(fx), M(fy + R + 2.6), M(1.6), stroke=1, fill=1)
        curve([(0, 1.03), (-0.2, 0.9), (-0.25, 0.7), (-0.25, 0.49)], 0.6)

    if who == 3:  # sunglasses
        stroke(c, 1.3)
        for sx in (-1, 1):
            cx, w = fx + sx * R * 0.36, 9
            c.setFillColor(white)
            c.roundRect(M(cx - w), M(ey - 7), M(2 * w), M(9.5), M(3), stroke=1, fill=1)
            c.setLineWidth(0.6)
            for k in range(4):
                c.line(M(cx - 6 + k * 3), M(ey - 5.5), M(cx - 3 + k * 3), M(ey + 1))
            c.setLineWidth(1.3)
            c.line(M(cx + sx * w), M(ey), M(fx + sx * R * 0.96), M(ey + 1))
        c.line(M(fx - R * 0.36 + 9), M(ey - 1), M(fx + R * 0.36 - 9), M(ey - 1))
    else:
        stroke(c, 1.3)
        for sx in (-1, 1):
            cx = fx + sx * R * 0.38
            c.setFillColor(white)
            c.ellipse(M(cx - 4.5), M(ey - 3), M(cx + 4.5), M(ey + 3), stroke=1, fill=1)
            c.setFillColor(black)
            c.circle(M(cx), M(ey - 0.3), M(1.7), stroke=0, fill=1)
            c.line(
                M(cx - sx * 4.5), M(ey + 6), M(cx + sx * 4.5), M(ey + 5)
            )  # friendly brow
    # nose
    curve([(-0.02, 0.24), (-0.12, 0.1), (-0.1, 0.06), (0.05, 0.07)], 1.1)
    # wide open mouth: the drink spot
    stroke(c, 1.8)
    c.setFillColor(white)
    c.ellipse(
        M(fx - 27),
        M(fy - R * 0.5 - 15),
        M(fx + 27),
        M(fy - R * 0.5 + 15),
        stroke=1,
        fill=1,
    )


def pour_mat(c, y0, who):
    """Half an A4 page (210 x 148.5 mm): where this turn's chips go while you pour."""
    W = A4[0] / mm
    hh = A4[1] / mm / 2
    stroke(c, 1.2)
    c.roundRect(M(7), M(y0 + 7), M(W - 14), M(hh - 14), M(4), stroke=1, fill=0)
    text(c, 13, y0 + hh - 18, "THIS TURN", 13, "Sans-Bold")
    text(
        c,
        45,
        y0 + hh - 16,
        "Put each chip you take in a cup or the mouth. When you've taken them all, move the cups' "
        "chips to",
        7,
    )
    text(
        c,
        45,
        y0 + hh - 19.5,
        "your glasses and the mouth's to your bladder, then change your Drunk Level once.",
        7,
    )
    for i, gx in enumerate((32, 76)):
        top, base = y0 + 114, y0 + 27
        stroke(c, 1.4)
        poly(
            c,
            [(gx - 19.5, top), (gx - 16.5, base), (gx + 16.5, base), (gx + 19.5, top)],
        )
        c.setLineWidth(3)
        c.line(M(gx - 16.5), M(base), M(gx + 16.5), M(base))
        text(c, gx, y0 + 16, "CUP %d" % (i + 1), 11, "Sans-Bold", "center")
    face(c, 150, y0 + 70, 38, who)
    text(c, 150, y0 + 16, "DRINK", 11, "Sans-Bold", "center")


def pour_mats(c):
    c.setPageSize(A4)
    W, H = A4[0] / mm, A4[1] / mm
    for page in range(2):
        for half in range(2):
            pour_mat(c, H / 2 * (1 - half), page * 2 + half)
        stroke(c, 0.4, GREY)
        c.setDash(4, 3)
        c.line(M(0), M(H / 2), M(W), M(H / 2))
        c.setDash()
        text(c, 4, H / 2 + 1, "cut", 6, "Sans-Italic", "left", GREY)
        c.showPage()


CRIB_MAIN = [
    (
        "Pour",
        "Take 3 chips + your Drunk Level, from the display, the specials tray or the bag. "
        "Each goes in a glass or down the hatch.",
    ),
    ("Serve", "Sell one glass or both. A matching order pays its bonus too."),
    ("Drink a glass", "All of it goes into your bladder."),
    (
        "Go for a wee",
        "Empty your bladder into the bag and sober up 1. Put a toilet token on your bladder.",
    ),
]
CRIB_FREE = [
    (
        "Claim a card",
        "Your bladder must hold its cost; the chips stay put. Karaoke: Drunk Level 3+.",
    ),
    ("Reserve an order", "Only you can serve it. One at a time."),
    ("Clear the orders", "Drunk Level 2+. Deal three new ones."),
    ("Swipe the ability cards", "Drunk Level 3+. Deal five new ones."),
    ("Free-action card", "Do the action it makes free."),
]


def crib_sheet(c, x0, y0):
    """A quarter of an A4 page (105 x 148.5 mm): what you can do on your turn."""
    w, h = A4[0] / mm / 2, A4[1] / mm / 2
    x, tw = x0 + 11, w - 22
    stroke(c, 1.2)
    c.roundRect(M(x0 + 6), M(y0 + 6), M(w - 12), M(h - 12), M(4), stroke=1, fill=0)
    text(c, x0 + w / 2, y0 + h - 16, "YOUR TURN", 15, "Sans-Bold", "center")
    y = y0 + h - 24

    def section(y, title, note, items):
        text(c, x, y, title, 9.5, "Sans-Bold")
        text(c, x + tw, y, note, 7.5, "Sans-Italic", "right")
        stroke(c, 0.6)
        c.line(M(x), M(y - 1.6), M(x + tw), M(y - 1.6))
        y -= 6
        for name, what in items:
            text(c, x, y, name, 8.5, "Sans-Bold")
            y = para(c, x, y - 3.5, tw, what, 7.5, lead=1.15) - 1.4
        return y - 1.6

    y = section(y, "MAIN ACTION", "pick one", CRIB_MAIN)
    y = section(y, "FREE ACTIONS", "each once a turn, before or after", CRIB_FREE)
    y = para(
        c,
        x,
        y + 0.4,
        tw,
        "Also free, any number of times: pour or drink from a Store card.",
        7.5,
        lead=1.15,
    )
    # drinking, boxed at the foot
    stroke(c, 0.6)
    c.roundRect(M(x - 1.5), M(y0 + 10), M(tw + 3), M(14.5), M(2), stroke=1, fill=0)
    para(
        c,
        x + 0.5,
        y0 + 20,
        tw - 1,
        "Drunk Level +1 for each spirit, bitters, cointreau or vermouth you drink. None of those? "
        "Sober up 1 for each mixer, lemon or sugar.\n"
        "Out if your Drunk Level goes above 5 or your bladder overflows.",
        7.5,
        lead=1.2,
    )


def crib_sheets(c):
    c.setPageSize(A4)
    W, H = A4[0] / mm, A4[1] / mm
    for col in range(2):
        for row in range(2):
            crib_sheet(c, col * W / 2, row * H / 2)
    stroke(c, 0.4, GREY)
    c.setDash(4, 3)
    c.line(M(0), M(H / 2), M(W), M(H / 2))
    c.line(M(W / 2), M(0), M(W / 2), M(H))
    c.setDash()
    c.showPage()


def card_spot(c, x, y, title, sub=None, kind="row"):
    """A 63 x 88 mm spot for a card. kind: row (solid grey), deck (black), discard (dashed)."""
    col = black if kind == "deck" else GREY
    stroke(c, 1.2 if kind == "deck" else 0.8, col)
    if kind == "discard":
        c.setDash(3, 2)
    c.roundRect(M(x), M(y), M(63), M(88), M(3), stroke=1, fill=0)
    c.setDash()
    text(
        c,
        x + 31.5,
        y + 46,
        title,
        9 if kind != "row" else 14,
        "Sans-Bold",
        "center",
        col,
    )
    if sub:
        text(c, x + 31.5, y + 40, sub, 6.5, "Sans", "center", col)


def market_sheet(c, title, note, spots, cols=3, land=False):
    """A4 with card spots on a grid. spots: list of (col, row, title, sub, kind)."""
    size = landscape(A4) if land else A4
    c.setPageSize(size)
    W, H = size[0] / mm, size[1] / mm
    gap_x, gap_y = 4, 4
    x0 = (W - cols * 63 - (cols - 1) * gap_x) / 2
    text(c, x0, H - 14, title, 14, "Sans-Bold")
    text(c, x0, H - 19.5, note, 7)
    top = H - 24
    for col, row, t, sub, kind in spots:
        card_spot(
            c, x0 + col * (63 + gap_x), top - (row + 1) * 88 - row * gap_y, t, sub, kind
        )
    c.showPage()


def orders_sheet(c):
    market_sheet(
        c,
        "ORDERS",
        "Deal 3 orders face up. Serve one and deal the next. "
        "Clear the row at Drunk Level 2+. When the deck runs out, shuffle the discards.",
        [
            (0, 0, "1", None, "row"),
            (1, 0, "2", None, "row"),
            (2, 0, "3", None, "row"),
            (0, 1, "ORDER DECK", "22 orders, face down", "deck"),
            (1, 1, "ORDER DISCARD", None, "discard"),
        ],
    )


def ability_sheet(c):
    market_sheet(
        c,
        "ABILITY CARDS",
        "Deal 5 face up. Claim one and deal the next. "
        "Swipe the row at Drunk Level 3+. When the deck runs out, shuffle the discards.",
        [
            (0, 0, "1", None, "row"),
            (1, 0, "2", None, "row"),
            (2, 0, "3", None, "row"),
            (3, 0, "4", None, "row"),
            (0, 1, "5", None, "row"),
            (2, 1, "ABILITY DECK", "22 abilities + 5 karaoke, face down", "deck"),
            (3, 1, "ABILITY DISCARD", None, "discard"),
        ],
        cols=4,
        land=True,
    )


def score_track(c):
    pw, ph = landscape(A4)
    c.setPageSize((pw, ph))
    W, H = pw / mm, ph / mm
    stroke(c, 1.2)
    c.roundRect(M(6), M(6), M(W - 12), M(H - 12), M(4), stroke=1, fill=0)
    text(c, 14, H - 20, "SCORE TRACK", 18, "Sans-Bold")
    text(
        c,
        14,
        H - 27,
        "Reaching the target starts the last round: 40 with 2 players, 35 with 3, 30 with 4. "
        "Or sing 3 karaoke songs, or be the last one standing.",
        8,
    )
    cw, ch = 26.5, 31
    x0 = (W - 10 * cw) / 2
    top = H - 36
    for n in range(50):
        col, row = n % 10, n // 10
        x = x0 + col * cw
        y = top - (row + 1) * ch
        target = n in (30, 35, 40)
        stroke(c, 2 if target else 0.7)
        c.rect(M(x), M(y), M(cw), M(ch), stroke=1, fill=0)
        text(
            c,
            x + 2.5,
            y + ch - 7,
            str(n),
            12,
            "Sans-Bold" if target else "Sans",
        )
        if target:
            label = {30: "4 PLAYERS", 35: "3 PLAYERS", 40: "2 PLAYERS"}[n]
            text(c, x + cw / 2, y + 3, label, 6, "Sans-Bold", "center")
            text(c, x + cw - 2.5, y + ch - 7, "TARGET", 5.5, "Sans-Bold", "right")
    text(
        c,
        W / 2,
        top - 5 * ch - 6,
        "Past 49? Go round again and remember to add 50.",
        7,
        "Sans-Italic",
        "center",
    )
    c.showPage()


def dotted(c, x1, x2, y):
    c.setFillColor(GREY)
    x = x1
    while x < x2:
        c.circle(M(x), M(y), M(0.18), stroke=0, fill=1)
        x += 1.4


def menu_item(c, x, y, w, name, price, desc=None, tokens=None, size=11):
    """A menu line: name ..... price, with an optional italic description below."""
    text(c, x, y, name, size, "Serif-Bold")
    nw = c.stringWidth(name, "Serif-Bold", size) / mm
    pw_ = c.stringWidth(price, "Serif-Bold", size) / mm
    dotted(c, x + nw + 2, x + w - pw_ - 2, y + 0.4)
    text(c, x + w, y, price, size, "Serif-Bold", "right")
    yy = y - 5
    if tokens:
        tx = x + 2.2
        for key in tokens:
            if key == "ICE":
                stroke(c, 0.5)
                c.roundRect(
                    M(tx - 2), M(yy - 0.8), M(4), M(4), M(0.6), stroke=1, fill=0
                )
                tx += 5
            elif key == "|":
                tx += 2
            elif key == "ANY_SP":
                any_spirit_token(c, tx, yy + 1.2, r=2.1)
                any_spirit_token(c, tx + 4.8, yy + 1.2, r=2.1)
                tx += 9.6
            else:
                token(c, tx, yy + 1.2, key, r=2.1)
                tx += 4.8
        if desc:
            text(c, tx + 0.5, yy, desc, 8.5, "Serif-Italic")
    elif desc:
        text(c, x, yy, desc, 8.5, "Serif-Italic")
    return yy


def menu_heading(c, cx, y, title):
    text(c, cx, y, title, 13, "Serif-Bold", "center")
    tw = c.stringWidth(title, "Serif-Bold", 13) / mm
    stroke(c, 0.5)
    c.line(M(cx - tw / 2 - 22), M(y + 1.5), M(cx - tw / 2 - 4), M(y + 1.5))
    c.line(M(cx + tw / 2 + 4), M(y + 1.5), M(cx + tw / 2 + 22), M(y + 1.5))
    for dx in (-tw / 2 - 2.5, tw / 2 + 2.5):
        c.setFillColor(black)
        p = c.beginPath()
        p.moveTo(M(cx + dx), M(y + 2.5))
        p.lineTo(M(cx + dx + 1), M(y + 1.5))
        p.lineTo(M(cx + dx), M(y + 0.5))
        p.lineTo(M(cx + dx - 1), M(y + 1.5))
        p.close()
        c.drawPath(p, stroke=0, fill=1)


def drinks_menu(c):
    c.setPageSize(A4)
    W, H = A4[0] / mm, A4[1] / mm
    # double frame, like a printed menu card
    stroke(c, 1.4)
    c.rect(M(10), M(10), M(W - 20), M(H - 20), stroke=1, fill=0)
    stroke(c, 0.5)
    c.rect(M(12.5), M(12.5), M(W - 25), M(H - 25), stroke=1, fill=0)
    cx = W / 2
    text(c, cx, H - 30, "BARTENDERS OF CORFU", 10, "Serif", "center")
    text(c, cx, H - 43, "Drinks Menu", 30, "Serif-BoldItalic", "center")
    text(
        c,
        cx,
        H - 50,
        "prices in points  ·  no triples, this is a classy bar",
        9,
        "Serif-Italic",
        "center",
    )
    glass_martini(c, cx - 48, H - 39, 13)
    glass_highball(c, cx + 48, H - 39, 13, bubbles=True)

    L, R = 22, W - 22  # two columns
    colw = (R - L - 12) / 2
    lx, rx = L, L + colw + 12

    # left column: long drinks
    y = H - 64
    menu_heading(c, lx + colw / 2, y, "Long Drinks")
    y -= 5
    text(
        c,
        lx + colw / 2,
        y,
        "a spirit and one kind of mixer, as much mixer as you like",
        8,
        "Serif-Italic",
        "center",
    )
    y -= 9
    y = menu_item(c, lx, y, colw, "Single", "1", "one spirit + mixer") - 8
    y = menu_item(c, lx, y, colw, "Double", "3", "two of the same spirit + mixer") - 9
    for name, s, m in SIMPLE:
        token(c, lx + 2.2, y + 1.2, s, r=2.1)
        token(c, lx + 7, y + 1.2, m, r=2.1)
        text(c, lx + 11, y, name, 10, "Serif")
        text(c, lx + colw, y, "1 / 3", 10, "Serif", "right")
        y -= 6.5

    y -= 7
    menu_heading(c, lx + colw / 2, y, "Shots & Rocks")
    y -= 11
    y = (
        menu_item(
            c,
            lx,
            y,
            colw,
            "Tequila Slammer",
            "3",
            "2 tequila, nothing else",
            ["TEQUILA", "TEQUILA"],
        )
        - 8
    )
    y = (
        menu_item(
            c,
            lx,
            y,
            colw,
            "On the Rocks",
            "3",
            "2 of one spirit + an ice token",
            ["ANY_SP", "|", "ICE"],
        )
        - 4
    )
    text(
        c,
        lx,
        y,
        "Vodka, rum, whisky or gin. Ice comes from an Ice Bucket card.",
        8,
        "Serif-Italic",
    )

    # right column: cocktails
    y = H - 64
    menu_heading(c, rx + colw / 2, y, "Cocktails")
    y -= 5
    text(
        c,
        rx + colw / 2,
        y,
        "exactly the recipe, nothing extra",
        8,
        "Serif-Italic",
        "center",
    )
    y -= 9
    for name, spirits, mixers, specials, pts in COCKTAILS[1:]:
        toks = [k for k, n in spirits + mixers for _ in range(n)] + ["|"] + specials
        desc = ", ".join(spirit_name(k).lower() for k in specials)
        y = menu_item(c, rx, y, colw, name, str(pts), desc, toks) - 7.3

    # house special
    y -= 2
    stroke(c, 0.8)
    box_h = 27
    c.roundRect(
        M(rx - 2), M(y - box_h + 8), M(colw + 4), M(box_h), M(2), stroke=1, fill=0
    )
    text(
        c, rx + colw / 2, y + 1.5, "HOUSE SPECIAL", 7.5, "Serif-Bold", "center", PURPLE
    )
    name, spirits, mixers, specials, pts = COCKTAILS[0]
    toks = [k for k, n in spirits + mixers for _ in range(n)] + ["|"] + specials
    y = menu_item(
        c, rx + 2, y - 6, colw - 4, name, str(pts), "sugar, lemon", toks, size=12
    )
    text(c, rx + 2, y - 5, "gin, vodka, tequila, rum and cola", 8.5, "Serif-Italic")

    # mixer guide across the bottom
    gy = 80
    menu_heading(c, cx, gy, "What Mixes With What")
    order = ["VODKA", "RUM", "WHISKY", "GIN", "TEQUILA"]
    ok = {
        "COLA": ["VODKA", "RUM", "WHISKY"],
        "SODA": ["VODKA", "WHISKY"],
        "TONIC": ["VODKA", "GIN"],
        "CRANBERRY": ["VODKA"],
    }
    gx0 = cx - 55
    for j, sp in enumerate(order):
        token(c, gx0 + 40 + j * 16, gy - 9, sp, r=2.8)
        text(c, gx0 + 40 + j * 16, gy - 15, spirit_name(sp), 7.5, "Serif", "center")
    for i, m in enumerate(MIXERS):
        yy = gy - 22 - i * 7
        token(c, gx0 + 3, yy + 1.2, m, r=2.4)
        text(c, gx0 + 7, yy, spirit_name(m), 9, "Serif")
        stroke(c, 0.3, LIGHT)
        c.line(M(gx0), M(yy - 2.4), M(gx0 + 112), M(yy - 2.4))
        for j, sp in enumerate(order):
            if sp in ok[m]:
                stroke(c, 1.2)
                bx = gx0 + 40 + j * 16
                poly(
                    c, [(bx - 2, yy + 1.2), (bx - 0.4, yy - 0.6), (bx + 2.6, yy + 2.8)]
                )
            else:
                text(c, gx0 + 40 + j * 16, yy, "-", 9, "Serif", "center", GREY)

    # footer
    fy = 22
    stroke(c, 0.5)
    c.line(M(30), M(fy + 6), M(W - 30), M(fy + 6))
    text(
        c,
        cx,
        fy,
        "Serve an order for a tip on top:  long drink or on the rocks +2  ·  slammer +3  ·  "
        "cocktail +4  ·  Long Island +5",
        8.5,
        "Serif-Italic",
        "center",
    )
    text(
        c,
        cx,
        fy - 5,
        "Cup doublers and specialists don't count on cocktails or tips.",
        8.5,
        "Serif-Italic",
        "center",
    )
    c.showPage()


def legend_page(c):
    c.setPageSize(A4)
    W, H = A4[0] / mm, A4[1] / mm
    text(
        c,
        20,
        H - 25,
        "Bartenders of Corfu: print-and-play cards and boards",
        15,
        "Sans-Bold",
    )
    y = para(
        c,
        20,
        H - 35,
        W - 40,
        'Print at 100% / Actual size (not "Fit to page") on A4.\n'
        "Cards: 62 x 87 mm, to stick on standard 63 x 88 mm playing cards. Cut on the grey lines "
        "(the black marks in the margins line up with every cut). Corners are drawn rounded (3 mm) "
        "so they don't overhang a playing card's corners; a corner punch or scissors will do.\n"
        "Deck: 27 ability cards (5 karaoke, 5 store, 4 refresher, 2 cup doubler, 5 specialist, "
        "3 free action, 3 ice bucket) and 22 order cards. Order cards have an inner frame line, "
        "so the two decks are easy to sort.\n"
        "Boards: four Bartender's Mats and four half-page This Turn mats and four quarter-page crib sheets (one of each per player), one Bar, an Orders sheet, an Ability Cards sheet, a Score Track and "
        "a Drinks Menu (print one per player if you like). Chip spaces are 27 mm across, for 25 mm chips.",
        9,
        lead=1.35,
    )
    y -= 6
    text(c, 20, y, "Colour key", 11, "Sans-Bold")
    y -= 9
    keys = [
        (col, row, k)
        for col, group in enumerate((SPIRITS, MIXERS, SPECIALS))
        for row, k in enumerate(group)
    ]
    for col, row, k in keys:
        x = 24 + col * 58
        yy = y - row * 9
        token(c, x, yy + 1.2, k, r=3.2)
        text(c, x + 6, yy, ING[k][0] + (" (special)" if k in SPECIALS else ""), 8.5)
    y -= 50
    any_spirit_token(c, 24, y + 1.2, r=3.2)
    text(c, 30, y, "Any one spirit (all the same kind)", 8.5)
    y -= 8
    stroke(c, 0.6)
    c.roundRect(M(24 - 2.8), M(y - 1.6), M(5.6), M(5.6), M(0.8), stroke=1, fill=0)
    text(c, 30, y, "Ice token", 8.5)
    y -= 12
    para(
        c,
        20,
        y,
        W - 40,
        "Spirits and mixers are circles, specials (purple) are diamonds, and every token "
        "carries a two-letter code, so the cards still read in black and white. "
        "The colour strip at the top of a card is its spirit or mixer; a striped strip "
        "means any spirit; purple means a cocktail.",
        9,
        lead=1.35,
    )
    c.showPage()


def main(out):
    # invariant: no timestamps, so an unchanged design gives an unchanged file
    # on any machine (compressed bytes can differ between zlib builds)
    c = canvas.Canvas(
        str(out), pagesize=A4, invariant=1, pageCompression=0, initialFontName="Sans"
    )
    c.setTitle("Bartenders of Corfu - print and play")
    c.setAuthor("Cheetah Moon Games")
    legend_page(c)
    ab = ability_cards()
    od = order_cards()
    assert len(ab) == 27 and len(od) == 22
    for i in range(0, len(ab), 9):
        card_sheet(c, ab[i : i + 9], ability_card, "ability cards %d/3" % (i // 9 + 1))
    for i in range(0, len(od), 9):
        card_sheet(c, od[i : i + 9], order_card, "order cards %d/3" % (i // 9 + 1))
    for _ in range(4):
        player_mat(c)
    pour_mats(c)
    crib_sheets(c)
    bar_board(c)
    orders_sheet(c)
    ability_sheet(c)
    score_track(c)
    drinks_menu(c)
    c.save()
    print("wrote", out)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else OUT)
