"""Rules an AI agent needs spelled out, added to ``Game Rules.md`` by the
MCP server's ``get_rules``. Each line is checked against the game logic
(app/actions.py, app/PlayerState.py, app/cocktails.py): keep them in step."""

AGENT_RULES = """

---

# Exact rules for agents

These spell out the numbers and timings the rulebook above leaves loose. Every
card in `get_game` carries `cost_text` (what your bladder must hold) and
`effect_text` (what it does, and whether the cost is used up).

## Claiming cards: costs and what is used up

- Claiming is a free action, once a turn. Cost ingredients are only **checked**
  against your bladder (specials and stored spirits never count).
- **Nothing is consumed**, and the cost stays in your bladder, for karaoke,
  refresher, cup doubler, specialist, free-action and ice cards. Keeping it
  matters: a full bladder wets you out, so wee when you need the room.
- **Only a Store card moves ingredients:** claiming it moves ALL of that
  spirit in your bladder (not only the 1 that paid) onto the card, so your
  bladder frees up. Stored spirits don't count towards later costs.
- Costs: karaoke = 2 of its spirit AND Drunk Level 3+; store = 1 of its
  spirit; refresher = 2 of the SAME mixer it is named for (e.g. Soda Refresher
  needs 2 SODA; CRANBERRY + COLA does not work); cup doubler = 3 of any one
  spirit (pass `spirit_type` and `cup_index`); specialist = 2 of its spirit;
  free-action card = 3 of its spirit; ice bucket = 2 of any one spirit.

## What sells

- A valid mixed drink: 1 or 2 of the **same** spirit plus any number of ONE
  mixer that is valid for it (see the pairing table), up to the glass's 5.
  A single scores 1, a double 3. Two different spirits, two kinds of mixer,
  or a mixer that doesn't go with the spirit: not sellable.
- **No triples:** 3+ spirits only sell as an exact cocktail recipe.
- Without a mixer, only a tequila slammer (exactly 2 tequila) or a double on
  the rocks (needs an ice token) sells. A special in a glass means it only
  sells as the exact cocktail.
- Pouring is never refused for making a glass unsellable (only for being
  full). An unsellable glass must be drunk (a main action) to empty it.

## Selling and the specialist bonus

- A Specialist card gives **+2 points** on every non-cocktail drink sold that
  contains its spirit: singles, doubles, tequila slammers and on-the-rocks
  alike. It is **not** given on cocktails or on order bonuses.
- It is added after a cup doubler doubles the drink. Each specialist you hold
  counts once per sale if its spirit is in the glass (a glass with vodka and
  gin earns +4 with both specialists). Two cups sold together each earn it.
- Example: a vodka double is 3, so with Vodka Specialist it sells for 5.
- The `sell_cup` result gives `base_points` (the drink, doubled if a cup
  doubler applied), `specialist_bonus` and `order_bonus`;
  `points_earned` is their sum. When both cups are sold, the top level holds
  the totals and `sold_cups` the same fields per cup.

## Drunk Level, taking and sobering

- Take count each turn = **3 + your Drunk Level**, read when you start the take
  and fixed for it (you can't change your Drunk Level during a take, see
  timing). Drinking a stored spirit (a free action) before you take raises the
  count at once.
- Drinks from a take (any batch) change your Drunk Level **once, when the
  whole take is complete**. Drinking a glass, or stored spirits, changes it
  the moment you do it.
- Sobering: in one action (a take, or one glass), if you drink **any spirit,
  bitters, cointreau or vermouth**, Drunk Level rises by 1 for each of those
  and mixers/lemon/sugar do **not** sober you. Only when you drank none of
  those does each mixer, lemon or sugar lower it by 1 (not below 0).
  Example: 4 mixers and 1 rum in one take = +1 Drunk Level, no sobering.
- Exception: a mixer you hold a Refresher for always lowers your Drunk Level by 1,
  even alongside spirits.
- Above Drunk Level 5 you're out (hospital), so check the total before drinking.

## Bladder and wee

- The bladder starts with **8** spaces and 4 toilet tokens. Each wee uses one
  token and shrinks it by 1 (8 to 7 to 6 to 5 to 4); the **minimum is 4**,
  though you can still wee any number of times. A wee with an empty bladder
  is refused, and a wee empties the bladder, sobers you by 1, and returns
  the contents to the bag.
- Holding more than your capacity wets you out. The wee result reports
  `bladder_capacity`, `toilet_tokens_left` and `new_drunk_level`.

## Orders and reserving

- Order bonuses do **not** need a reservation. Sell a drink that matches any
  order in the orders row and you get its **full bonus**, reserved or not.
  Serving is automatic: a matching sale always serves one order (at most one
  per glass; selling both glasses can serve two).
- Reserving (a free action, once a turn) takes one order off the row for you
  alone (a new one is dealt), so rivals can't serve it. It is not a promise:
  you never have to make it, and it doesn't block any other bonus.
- The only limits: you hold **one reserved order at a time**, so you can't
  reserve another until it is served; and it stays until served (clearing the
  orders row doesn't touch it, being eliminated discards it).
- Which order a sale serves: if the glass matches your reserved order, that
  one is served (even if a row order also matches); otherwise the first
  matching order in the row. The sale result's `order` says which.
- Order bonuses are never doubled and get no specialist bonus.

## Glasses

- A glass holds at most 5 spirits/mixers **plus** up to 2 specials on top
  (specials don't count towards the 5).

## Timing: free actions and takes

- Free actions (claiming, clearing or swiping rows, reserving an order,
  drinking or pouring a stored spirit, and the actions your free-action cards
  grant) happen **before or after** your main action, never in the middle of a
  take. While a take is only partly done (some ingredients taken, or a blind
  draw waiting to be placed) every other action is refused until you complete
  it. `get_valid_actions` then lists only `take_ingredients` (with
  `take_in_progress: true`) and `free_actions_left` is empty.
- The open display and the specials display are **not refilled during your
  turn**, not even after your own take; they refill when the next player's
  turn starts.
"""
