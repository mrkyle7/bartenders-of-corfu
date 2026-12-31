"""Break reminders: a nudge to take a break after a stretch of play.

Every Cheetah Moon game page loads cheetahmoongames.com/break.js, which
watches when the player is actually playing (the page shown, in focus and
touched lately), across all the games in the same browser, and reminds them
to take a break after ``play`` minutes without one. ``break_`` minutes away
from every game is a break and starts the clock again; "5 more minutes"
puts the reminder off by ``snooze`` minutes.

This keeps each player's settings. Players change their own, unless they
have a parent (a family link, or a child account a parent made): then only
their parents can, from the family page, and they also choose whether the
child may dismiss the reminder (``can_dismiss``). Without that, the child
gets one snooze and then a break they can't skip. Whether live games show a
small countdown to the next break (``clock``) is the one setting a child may
change themselves, and their parents can change it too.

Every function takes a ``store`` (``app.db.db``, or a stand-in in tests).
"""

from uuid import UUID

from app.user import User

DEFAULTS = {
    "enabled": True,
    "play": 30,
    "break": 5,
    "snooze": 5,
    "canDismiss": True,
    "clock": False,
}
LIMITS = {"play": (5, 240), "break": (1, 60), "snooze": (1, 30)}
PHRASES = {"play": "of play", "break": "for a break", "snooze": "to snooze"}
# How each setting is kept (the break_settings table's columns).
COLUMNS = {
    "enabled": "enabled",
    "play": "play_minutes",
    "break": "break_minutes",
    "snooze": "snooze_minutes",
    "canDismiss": "can_dismiss",
    "clock": "show_clock",
}
# What a player whose parent looks after their reminders may still change
# themselves: whether live games show the countdown to their next break.
OWN_CHOICE = {"clock"}


class BreaksError(Exception):
    """Something the player asked for that can't be done, said for players."""


def _from_row(row: dict | None) -> dict:
    settings = dict(DEFAULTS)
    for key, column in COLUMNS.items():
        if row and row.get(column) is not None:
            settings[key] = row[column]
    return settings


def is_managed(user: User, store) -> bool:
    """Whether a parent looks after ``user``'s reminders: a child account, or
    an account linked to a parent."""
    if getattr(user, "managed_by", None):
        return True
    return bool(store.get_family_parents(user.id))


def settings_for(user: User, store) -> dict:
    """``user``'s settings, as break.js reads them, and whether a parent
    looks after them (``managed``). An adult can always dismiss their own."""
    settings = _from_row(store.get_break_settings(user.id))
    managed = is_managed(user, store)
    if not managed:
        settings["canDismiss"] = True
    settings["managed"] = managed
    return settings


def settings_for_children(ids: list[UUID], store) -> dict[str, dict]:
    """Each child's settings, by id, for the family page."""
    rows = store.get_break_settings_many(ids) if ids else {}
    return {str(i): _from_row(rows.get(i)) for i in ids}


def _clean(values: dict, for_child: bool) -> dict:
    """The columns to save from what the player sent: only known settings,
    whole numbers within their limits."""
    if not isinstance(values, dict):
        raise BreaksError("That didn't work.")
    row = {}
    for key, column in COLUMNS.items():
        if key not in values or values[key] is None:
            continue
        value = values[key]
        if key in ("enabled", "canDismiss", "clock"):
            if not isinstance(value, bool):
                raise BreaksError("That didn't work.")
            if key == "canDismiss" and not for_child:
                continue
            row[column] = value
            continue
        low, high = LIMITS[key]
        if isinstance(value, bool) or not isinstance(value, int):
            raise BreaksError("Use a whole number of minutes.")
        if not low <= value <= high:
            raise BreaksError(
                f"Choose between {low} and {high} minutes {PHRASES[key]}."
            )
        row[column] = value
    return row


def save_own(user: User, values: dict, store) -> dict:
    """``user`` changes their own settings. A child only changes the
    clock: their parent does the rest."""
    if is_managed(user, store):
        if not isinstance(values, dict) or set(values) - OWN_CHOICE:
            raise BreaksError("A grown-up looks after your break reminders.")
    row = _clean(values, for_child=False)
    if row:
        store.save_break_settings(user.id, row, user.id)
    return settings_for(user, store)


def save_for_child(parent: User, child_id: str, values: dict, store) -> None:
    """A parent changes one of their children's settings."""
    if getattr(parent, "managed_by", None):
        raise BreaksError("A grown-up needs to do that from their own account.")
    try:
        cid = UUID(str(child_id))
    except ValueError:
        raise BreaksError("That isn't one of your children.") from None
    if cid not in store.get_family_children(parent.id):
        raise BreaksError("That isn't one of your children.")
    row = _clean(values, for_child=True)
    if row:
        store.save_break_settings(cid, row, parent.id)
