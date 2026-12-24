from datetime import datetime
from enum import Enum
from uuid import UUID, uuid4

from app.GameState import GameState


class Status(Enum):
    NEW = 1
    STARTED = 2
    ENDED = 3


class GameException(Exception):
    """Raised when user input validation fails."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


class Game:
    """Holds information about each individual game"""

    def __init__(
        self,
        id: UUID,
        host: UUID,
        players: set[UUID],
        status: Status,
        game_state: GameState,
        created: datetime,
        seats: int | None = None,
    ):
        self.id: UUID = id
        self.host: UUID = host
        self.players: set[UUID] = players
        self.status: Status = status
        self.game_state: GameState = game_state
        self.created: datetime = created
        # How many players the host chose; the game starts by itself once
        # they're all seated. None: up to four, and the host starts it.
        self.seats: int | None = seats

    @classmethod
    def new_game(cls, host: UUID, seats: int | None = None) -> "Game":
        players = set()
        players.add(host)
        return cls(
            id=uuid4(),
            host=host,
            players=players,
            status=Status.NEW,
            game_state=GameState.new_game(host),
            created=datetime.now(),
            seats=seats,
        )

    def remove_player(self, userId: UUID):
        self.players.discard(userId)

    def to_dict(self):
        """Returns a dictionary representation of the game"""
        return {
            "id": str(self.id),
            "host": str(self.host),
            "status": self.status.name,
            "players": [str(player) for player in self.players],
            "seats": self.seats,
            "game_state": self.game_state.to_dict(),
        }
