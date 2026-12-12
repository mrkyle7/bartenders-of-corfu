"""Words for what a card costs and does, for the AI-facing MCP server.

The ``cost`` list on a card is only a rough shape (kind and count); these say
exactly what the bladder must hold, so an agent doesn't have to guess. They
mirror ``card_payment`` and ``claim_card`` in app/actions.py.
"""

MIN_DRUNK_TO_SING = 3
KARAOKE_SPIRITS = 2


def _spirit(card: dict) -> str:
    return str(card.get("spirit_type") or "").upper()


def cost_text(card: dict) -> str | None:
    """What your bladder must hold to claim this card (None for orders)."""
    kind = card.get("card_type")
    if kind == "karaoke":
        return (
            f"{KARAOKE_SPIRITS} {_spirit(card)} in your bladder and drunk "
            f"level {MIN_DRUNK_TO_SING}+"
        )
    if kind == "store":
        return f"1 {_spirit(card)} in your bladder"
    if kind == "refresher":
        mixer = str(card.get("mixer_type") or "").upper()
        return f"2 {mixer} in your bladder (2 of the same mixer: {mixer})"
    if kind == "cup_doubler":
        return "3 of any one spirit in your bladder (pass spirit_type and cup_index)"
    if kind == "specialist":
        return f"2 {_spirit(card)} in your bladder"
    if kind == "free_action":
        return f"3 {_spirit(card)} in your bladder"
    if kind == "ice":
        return "2 of any one spirit in your bladder"
    return None


def effect_text(card: dict) -> str | None:
    """What claiming the card does, and whether the cost is used up."""
    kind = card.get("card_type")
    kept = "The cost stays in your bladder."
    if kind == "karaoke":
        return f"5 points; three karaoke cards win the game. {kept}"
    if kind == "store":
        return (
            f"1 point. ALL {_spirit(card)} in your bladder (not just the cost) "
            "moves onto this card, so your bladder empties of it. Pour or "
            "drink stored spirits later as free actions; a wee doesn't flush them."
        )
    if kind == "refresher":
        mixer = str(card.get("mixer_type") or "").upper()
        return f"1 point. {mixer} always sobers you by 1, even with spirits. {kept}"
    if kind == "cup_doubler":
        return (
            "2 points. Fixed to one of your cups for good: drinks sold from "
            f"it score double, except cocktails. {kept}"
        )
    if kind == "specialist":
        return (
            f"2 points. Selling any non-cocktail drink containing {_spirit(card)} "
            f"earns +2 (added after any doubling; not for cocktails). {kept}"
        )
    if kind == "free_action":
        action = {
            "RUM": "taking ingredients",
            "VODKA": "selling",
            "GIN": "going for a wee",
        }.get(_spirit(card), "an action")
        return (
            f"2 points. {action.capitalize()} becomes a free action, once a "
            f"turn. {kept}"
        )
    if kind == "ice":
        return (
            "1 point. Comes with 2 ice tokens: each sells one double with no "
            f"mixer on the rocks, then is gone. {kept}"
        )
    return None


def annotate_cards(view: dict) -> None:
    """Add ``cost_text`` and ``effect_text`` to every card in a table view
    (market rows and each player's claimed cards). Changes ``view`` in place;
    existing fields are left alone."""

    def mark(card) -> None:
        if isinstance(card, dict) and card.get("card_type") not in (None, "order"):
            card["cost_text"] = cost_text(card)
            card["effect_text"] = effect_text(card)

    for row in view.get("card_rows") or []:
        for card in row.get("cards") or []:
            mark(card)
    for ps in (view.get("player_states") or {}).values():
        for card in (ps or {}).get("cards") or []:
            mark(card)
