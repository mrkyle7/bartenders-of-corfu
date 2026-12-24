import logging
from collections.abc import Callable
from uuid import UUID

from app import actions, undo
from app.bot_player import get_bot_ids_for_game, process_bot_turns
from app.db import db
from app.game import Game, GameException, Status
from app.game_modes import normalise_modes
from app.GameState import GameState
from app.Ingredient import Ingredient


SEAT_CHOICES = (2, 3, 4)


class GameManager:
    # Track games currently processing bot turns to prevent re-entrancy
    _bot_processing: set[UUID] = set()

    def __init__(self) -> None:
        # Called with (game id, whoever's action started it) once a game has
        # started, however that came about. app/api.py tells the players.
        self.on_started: Callable[[UUID, UUID], None] | None = None

    def new_game(self, host_id: UUID, seats: int | None = None) -> UUID:
        """Create a new game for the host user and return the game ID.

        ``seats`` is how many players the host wants: the game starts by
        itself once they're all seated.
        """
        if seats is not None:
            self._check_seats(seats)
        game = Game.new_game(host_id, seats)
        try:
            db.create_game(game)
            return game.id
        except Exception as e:
            logging.exception("DB error when creating game")
            raise e

    @staticmethod
    def _check_seats(seats: int) -> None:
        if seats not in SEAT_CHOICES:
            raise GameException("A game is for 2, 3 or 4 players", status_code=400)

    def set_seats(self, requester_id: UUID, game_id: UUID, seats: int) -> None:
        """Choose how many players the game is for. Host only, before it starts.

        Choosing the number already seated doesn't start the game: only
        someone sitting down does, so a slip here can't."""
        self._check_seats(seats)
        match db.set_game_seats(game_id, requester_id, seats):
            case "ok":
                return
            case "not_found":
                raise GameException("Game not found", status_code=404)
            case "not_host":
                raise GameException(
                    "Only the host can choose the number of players", status_code=403
                )
            case "not_new":
                raise GameException("Game has already been started", status_code=409)
            case "too_few":
                raise GameException(
                    "More players than that are already seated or invited",
                    status_code=409,
                )
            case _:
                raise GameException("Failed to set the players", status_code=500)

    def add_player(self, player_id: UUID, game_id: UUID, by: UUID | None = None):
        """Seat a player, and start the game if that's everyone the host
        wanted. ``by`` is who seated them, if not themself (a bot)."""
        result = db.add_player_to_game(game_id, player_id)
        match result:
            case "not_found":
                raise GameException("Game not found", status_code=404)
            case "not_new":
                raise GameException("Game is not open for joining", status_code=409)
            case "duplicate":
                raise GameException("Player is already in this game", status_code=409)
            case "full":
                raise GameException("Game is full", status_code=409)
            case "held":
                raise GameException(
                    "The free seats are being kept for invited friends",
                    status_code=409,
                )
            case "ok":
                self._start_if_all_here(game_id, by or player_id)
            case _:
                raise GameException("Failed to join game", status_code=500)

    def _start_if_all_here(self, game_id: UUID, by: UUID) -> None:
        """Never raises: the player has their seat whatever happens here, and
        the host can still start the game."""
        try:
            game = db.get_game(game_id)
            if (
                game is not None
                and game.status == Status.NEW
                and game.seats is not None
                and len(game.players) >= game.seats
            ):
                self._begin(game, by)
        except GameException as e:
            # Someone who sat down at the same moment started it
            logging.info("Game %s didn't start by itself: %s", game_id, e)
        except Exception:
            logging.exception("Couldn't start game %s by itself", game_id)

    def add_bot(self, requester_id: UUID, game_id: UUID, strategy: str) -> UUID:
        """Add a bot player to a game. Only the host can add bots."""
        from app.UserManager import UserManager

        game = db.get_game(game_id)
        if game is None:
            raise GameException("Game not found", status_code=404)
        if game.host != requester_id:
            raise GameException("Only the host can add bots", status_code=403)
        if game.status != Status.NEW:
            raise GameException(
                "Can only add bots to games that haven't started", status_code=409
            )

        user_manager = UserManager()
        bot_user = user_manager.get_or_create_bot(strategy)
        self.add_player(bot_user.id, game_id, by=requester_id)
        return bot_user.id

    def add_ai_bot(self, requester_id: UUID, game_id: UUID, bot_id: UUID) -> UUID:
        """Seat one of the requester's own AI bots (app/ai_bots.py) at a table
        they're sitting at, before it starts. Any player at the table may
        seat their own AI bots; nobody can seat someone else's."""
        from app.ai_bots import is_ai_bot

        game = db.get_game(game_id)
        if game is None:
            raise GameException("Game not found", status_code=404)
        if requester_id not in game.players:
            raise GameException(
                "Take a seat at this table before you seat your AI bot",
                status_code=403,
            )
        if game.status != Status.NEW:
            raise GameException(
                "Can only add bots to games that haven't started", status_code=409
            )
        bot = db.get_user_by_id(bot_id)
        if not is_ai_bot(bot) or bot.owner_id != requester_id or bot.status != "active":
            raise GameException("AI bot not found", status_code=404)
        self.add_player(bot.id, game_id, by=requester_id)
        return bot.id

    def remove_player(self, requester_id: UUID, game_id: UUID, target_id: UUID):
        game = db.get_game(game_id)
        if game is None:
            raise GameException("Game not found", status_code=404)
        if game.status != Status.NEW:
            raise GameException(
                "Cannot remove players from a game that has already started",
                status_code=409,
            )
        if requester_id != game.host and target_id in game.players:
            # The owner of an AI bot may take it off the table too.
            from app.ai_bots import is_ai_bot

            target = db.get_user_by_id(target_id)
            if is_ai_bot(target) and target.owner_id == requester_id:
                requester_id = game.host
        result = db.remove_player_from_game(game_id, requester_id, target_id)
        match result:
            case "not_found":
                raise GameException("Game not found", status_code=404)
            case "not_host":
                raise GameException("Only the host can remove players", status_code=403)
            case "not_in_game":
                raise GameException("Player is not in this game", status_code=404)
            case "is_host":
                raise GameException("Host cannot remove themselves", status_code=400)
            case "ok":
                return
            case _:
                raise GameException("Failed to remove player", status_code=500)

    def start_game(self, requester_id: UUID, game_id: UUID):
        """Start a game. Validates host, minimum players, and NEW status."""
        game = db.get_game(game_id)
        if game is None:
            raise GameException("Game not found", status_code=404)
        if game.host != requester_id:
            raise GameException("Only the host can start the game", status_code=403)
        if game.status != Status.NEW:
            raise GameException("Game has already been started", status_code=409)
        if len(game.players) < 2:
            raise GameException(
                "At least 2 players are required to start the game", status_code=409
            )
        self._begin(game, requester_id)

    def _begin(self, game: Game, by: UUID) -> None:
        """Deal the game and start it, once: a second try is refused."""
        new_state = GameState.start_game(
            list(game.players), game_modes=list(game.game_state.game_modes)
        )
        result = db.start_game(game.id, new_state)
        match result:
            case "not_found":
                raise GameException("Game not found", status_code=404)
            case "not_new":
                raise GameException("Game has already been started", status_code=409)
            case "ok":
                self._schedule_bot_turns(game.id)
                if self.on_started:
                    self.on_started(game.id, by)
                return
            case _:
                raise GameException("Failed to start game", status_code=500)

    def set_game_modes(
        self, requester_id: UUID, game_id: UUID, modes: list[str]
    ) -> list[str]:
        """Set the optional rule variations for a game.

        Only the host may change modes, and only while the game is NEW.
        Returns the normalised list of modes now in effect.
        """
        game = db.get_game(game_id)
        if game is None:
            raise GameException("Game not found", status_code=404)
        if game.host != requester_id:
            raise GameException("Only the host can change game modes", status_code=403)
        if game.status != Status.NEW:
            raise GameException(
                "Game modes are locked once the game has started", status_code=409
            )
        try:
            normalised = normalise_modes(modes)
        except ValueError as e:
            raise GameException(str(e), status_code=400)

        gs = game.game_state
        gs.game_modes = normalised
        db.update_game_state(game_id, gs)
        return normalised

    def get_game_by_id(self, id: UUID) -> Game | None:
        """Returns a game by its ID or None if not found.

        Self-heals games that are stuck on an eliminated bot's turn — that
        situation should never occur after the relevant turn-advance fixes,
        but this acts as a recovery path for games that entered the stuck
        state before those fixes shipped.
        """
        game = db.get_game(id)
        if (
            game is not None
            and game.status == Status.STARTED
            and game.game_state is not None
            and game.game_state.winner is None
            and game.game_state.player_turn is not None
        ):
            ps = game.game_state.player_states.get(game.game_state.player_turn)
            if ps is not None and ps.is_eliminated:
                self._schedule_bot_turns(id)
                game = db.get_game(id) or game
        return game

    def list_games(
        self,
        page: int = 1,
        page_size: int = 20,
        status: list[str] | str | None = None,
        player_id: UUID | None = None,
    ) -> tuple[list[Game], int]:
        """Returns (games, total_count) with optional pagination and filters."""
        return db.get_games(
            page=page, page_size=page_size, status=status, player_id=player_id
        )

    # ─── Game actions ─────────────────────────────────────────────────────────

    def _require_started(self, game: Game):
        if game.status != Status.STARTED:
            raise GameException("Game is not in progress", status_code=409)

    def _apply_action(
        self,
        game: Game,
        player_id: UUID,
        action_type: str,
        new_state: GameState,
        payload: dict,
    ) -> GameState:
        """Persist the move record and updated game state.

        Uses the pre-action turn_number so all moves within a logical turn share
        the same turn_number. move_number is the next sequence within that turn.
        """
        state_before = game.game_state.to_dict()
        turn_number = game.game_state.turn_number  # pre-action, shared across the turn
        move_number = db.get_next_move_number(game.id, turn_number)
        db.add_game_move(
            game.id,
            turn_number,
            move_number,
            player_id,
            action_type,
            payload,
            state_before,
        )
        db.update_game_state(game.id, new_state)
        # An undo asked for before this move would take back the wrong one
        db.reject_pending_undo(game.id)
        # If the turn changed, check if the next player is a bot
        old_turn = game.game_state.player_turn
        new_turn = new_state.player_turn
        if new_turn != old_turn and new_state.winner is None:
            self._schedule_bot_turns(game.id)
        return new_state

    def _schedule_bot_turns(self, game_id: UUID) -> None:
        """Process bot turns if the current player is a bot."""
        if game_id in self._bot_processing:
            return  # already processing bots for this game
        self._bot_processing.add(game_id)
        try:
            process_bot_turns(self, game_id)
        except Exception:
            logging.exception("Error processing bot turns for game %s", game_id)
        finally:
            self._bot_processing.discard(game_id)

    def draw_from_bag(
        self, game: Game, player_id: UUID, count: int
    ) -> tuple[GameState, dict]:
        self._require_started(game)
        new_state, payload = actions.draw_from_bag(game.game_state, player_id, count)
        self._apply_action(game, player_id, "draw_from_bag", new_state, payload)
        return new_state, payload

    def take_ingredients(
        self, game: Game, player_id: UUID, assignments: list[dict]
    ) -> tuple[GameState, dict]:
        self._require_started(game)
        new_state, payload = actions.take_ingredients(
            game.game_state, player_id, assignments
        )
        self._apply_action(game, player_id, "take_ingredients", new_state, payload)
        return new_state, payload

    def sell_cup(
        self,
        game: Game,
        player_id: UUID,
        cup_index: int,
        declared_specials: list[str],
        additional_cups: list[dict] | None = None,
    ) -> tuple[GameState, dict]:
        self._require_started(game)
        new_state, payload = actions.sell_cup(
            game.game_state,
            player_id,
            cup_index,
            declared_specials,
            additional_cups=additional_cups,
        )
        self._apply_action(game, player_id, "sell_cup", new_state, payload)
        return new_state, payload

    def drink_cup(
        self, game: Game, player_id: UUID, cup_index: int
    ) -> tuple[GameState, dict]:
        self._require_started(game)
        new_state, payload = actions.drink_cup(game.game_state, player_id, cup_index)
        self._apply_action(game, player_id, "drink_cup", new_state, payload)
        return new_state, payload

    def go_for_a_wee(self, game: Game, player_id: UUID) -> tuple[GameState, dict]:
        self._require_started(game)
        new_state, payload = actions.go_for_a_wee(game.game_state, player_id)
        self._apply_action(game, player_id, "go_for_a_wee", new_state, payload)
        return new_state, payload

    def claim_card(
        self,
        game: Game,
        player_id: UUID,
        card_id: str,
        cup_index: int | None = None,
        spirit_type: str | None = None,
    ) -> tuple[GameState, dict]:
        self._require_started(game)
        new_state, payload = actions.claim_card(
            game.game_state,
            player_id,
            card_id,
            cup_index=cup_index,
            spirit_type=spirit_type,
        )
        self._apply_action(game, player_id, "claim_card", new_state, payload)
        return new_state, payload

    def drink_stored_spirit(
        self, game: Game, player_id: UUID, store_card_index: int, count: int
    ) -> tuple[GameState, dict]:
        self._require_started(game)
        new_state, payload = actions.drink_stored_spirit(
            game.game_state, player_id, store_card_index, count
        )
        self._apply_action(game, player_id, "drink_stored_spirit", new_state, payload)
        return new_state, payload

    def use_stored_spirit(
        self, game: Game, player_id: UUID, store_card_index: int, cup_index: int
    ) -> tuple[GameState, dict]:
        self._require_started(game)
        new_state, payload = actions.use_stored_spirit(
            game.game_state, player_id, store_card_index, cup_index
        )
        self._apply_action(game, player_id, "use_stored_spirit", new_state, payload)
        return new_state, payload

    def reroll_specials(
        self, game: Game, player_id: UUID, chosen_specials: list[str]
    ) -> tuple[GameState, dict]:
        self._require_started(game)
        new_state, payload = actions.reroll_specials(
            game.game_state, player_id, chosen_specials
        )
        self._apply_action(game, player_id, "reroll_specials", new_state, payload)
        return new_state, payload

    def refresh_card_row(
        self, game: Game, player_id: UUID, row_position: int
    ) -> tuple[GameState, dict]:
        self._require_started(game)
        new_state, payload = actions.refresh_card_row(
            game.game_state, player_id, row_position
        )
        self._apply_action(game, player_id, "refresh_card_row", new_state, payload)
        return new_state, payload

    def reserve_order(
        self, game: Game, player_id: UUID, card_id: str
    ) -> tuple[GameState, dict]:
        self._require_started(game)
        new_state, payload = actions.reserve_order(game.game_state, player_id, card_id)
        self._apply_action(game, player_id, "reserve_order", new_state, payload)
        return new_state, payload

    def end_turn(self, game: Game, player_id: UUID) -> tuple[GameState, dict]:
        """Player explicitly ends their turn, forfeiting unused free actions."""
        self._require_started(game)
        new_state, payload = actions.end_turn(game.game_state, player_id)
        self._apply_action(game, player_id, "end_turn", new_state, payload)
        return new_state, payload

    def quit_game(self, game: Game, player_id: UUID) -> tuple[GameState, dict]:
        """A player voluntarily quits the game."""
        self._require_started(game)
        if player_id not in game.players:
            raise GameException("Not a member of this game", status_code=403)
        new_state, payload = actions.quit_game(game.game_state, player_id)
        self._apply_action(game, player_id, "quit_game", new_state, payload)
        # If no winner was set (game continues), update_game_state handles it.
        # If last-player-standing triggered, update_game_state sets ENDED via winner.
        # Either way, _apply_action already persisted.
        return new_state, payload

    def cancel_game(self, game: Game, requester_id: UUID) -> tuple[GameState, dict]:
        """The host cancels the game. No winner is declared.

        A game still in its lobby (not started) can be cancelled too: it just
        ends, with no move recorded.
        """
        if game.host != requester_id:
            raise GameException("Only the host can cancel the game", status_code=403)
        if game.status == Status.NEW:
            db.end_game(game.id, game.game_state)
            return game.game_state, {"cancelled": True}
        self._require_started(game)
        new_state, payload = actions.cancel_game(game.game_state)
        self._apply_action(game, requester_id, "cancel_game", new_state, payload)
        # Force ENDED status since there's no winner to trigger it automatically
        db.end_game(game.id, new_state)
        return new_state, payload

    # ─── History & replay ─────────────────────────────────────────────────────

    def get_history(self, game_id: UUID) -> list[dict]:
        return db.get_game_moves(game_id)

    def get_state_at_turn(self, game_id: UUID, turn_number: int) -> dict | None:
        return db.get_state_at_turn(game_id, turn_number)

    # ─── Undo ─────────────────────────────────────────────────────────────────

    def get_pending_undo(self, game_id: UUID) -> dict | None:
        return db.get_pending_undo(game_id)

    def propose_undo(self, game: Game, player_id: UUID) -> dict:
        self._require_started(game)
        if player_id not in game.players:
            raise GameException("Not a member of this game", status_code=403)

        ps = game.game_state.player_states.get(player_id)
        if ps and ps.is_eliminated:
            raise GameException(
                "Eliminated players cannot propose undo", status_code=409
            )

        if db.get_pending_undo(game.id):
            raise GameException(
                "An undo proposal is already pending for this game", status_code=409
            )

        bot_ids = get_bot_ids_for_game(game.players)
        plan = undo.plan_undo(db.get_game_moves(game.id), {str(b) for b in bot_ids})
        if plan is None:
            raise GameException("No moves to undo", status_code=409)
        target, _ = plan
        undo_req = db.create_undo_request(
            game.id,
            target["turn_number"],
            player_id,
            target_move_number=target["move_number"],
        )

        # Auto-vote agree for all bot players
        for bot_id in bot_ids:
            if str(bot_id) == str(player_id):
                continue  # proposer already voted
            ps = game.game_state.player_states.get(bot_id)
            if ps and not ps.is_eliminated:
                try:
                    self.vote_undo(game, bot_id, undo_req["id"], "agree")
                except GameException:
                    pass  # already voted or other issue

        return undo_req

    def vote_undo(
        self, game: Game, player_id: UUID, request_id: str, vote: str
    ) -> dict:
        self._require_started(game)
        pending = db.get_pending_undo(game.id)
        if pending is None or pending["id"] != request_id:
            raise GameException(
                "Undo request not found or no longer pending", status_code=404
            )

        existing_votes: dict = pending.get("votes") or {}
        if str(player_id) in existing_votes:
            raise GameException(
                "You have already voted on this undo request", status_code=409
            )

        updated = db.vote_on_undo(request_id, player_id, vote)
        if updated is None:
            raise GameException("Failed to record vote", status_code=500)

        # Check if all active players have now voted agree
        if updated["status"] == "pending":
            votes: dict = updated.get("votes") or {}
            active_players = [
                pid
                for pid, ps in game.game_state.player_states.items()
                if not ps.is_eliminated
            ]
            if all(votes.get(str(pid)) == "agree" for pid in active_players):
                self._execute_undo(game, pending, votes)
                return {"status": "approved", "message": "Undo applied"}

        return {"status": updated["status"], "votes": updated.get("votes")}

    def _execute_undo(self, game: Game, request: dict, votes: dict) -> None:
        """Take back the move the request names, and any bot moves since.

        Restores the state_before of that move, with ``bag_redraws`` set so
        blind bag draws made again this turn come out the same (see
        app/undo.py). Records an "undo" move, then sets turn_number to
        max_recorded + 1 so no future move collides with existing records.
        If the game has moved on since the request (another move was made),
        the request is rejected instead.
        """
        bot_ids = get_bot_ids_for_game(game.players)
        plan = undo.plan_undo(db.get_game_moves(game.id), {str(b) for b in bot_ids})
        wanted = (request["target_turn_number"], request.get("target_move_number"))
        if plan is None or (
            wanted[1] is not None
            and (plan[0]["turn_number"], plan[0]["move_number"]) != wanted
        ):
            db.reject_undo(request["id"])
            raise GameException(
                "The game has moved on since the undo was asked for",
                status_code=409,
            )
        target, taken_back = plan
        state_dict = db.get_move_state_before(
            game.id, target["turn_number"], target["move_number"]
        )
        if state_dict is None:
            raise GameException(
                "Cannot restore state: snapshot not found", status_code=500
            )
        db.approve_undo(request["id"], votes)
        restored_state = GameState.from_dict(state_dict)
        restored_state.bag_redraws = [
            Ingredient[name]
            for name in undo.redraws(taken_back, game.game_state.to_dict(), state_dict)
        ]
        # Record the undo as its own move before restoring
        undo_turn_number = db.get_max_turn_number(game.id) + 1
        db.add_game_move(
            game.id,
            undo_turn_number,
            1,
            UUID(request["proposed_by"]),
            "undo",
            {
                "target_turn_number": target["turn_number"],
                "target_move_number": target["move_number"],
                "target_player_id": str(target["player_id"]),
                "target_action": (target.get("action") or {}).get("type"),
                "moves_taken_back": len(taken_back),
            },
            state_dict,
        )
        restored_state.turn_number = undo_turn_number + 1
        db.update_game_state(game.id, restored_state)
