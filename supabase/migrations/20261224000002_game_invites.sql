-- Inviting friends to a game, and choosing how many play (app/invites.py).

-- How many players the host wants. Once that many are seated the game starts
-- by itself. NULL (every game before this, and games made without saying):
-- up to four, and the host starts it.
ALTER TABLE games ADD COLUMN seats SMALLINT CHECK (seats BETWEEN 2 AND 4);

-- One row for each friend invited to a game. A pending invitation keeps a
-- seat for them until they join, say no, or the host takes it back. The row
-- stays after that, so nobody is notified twice about one game.
CREATE TABLE game_invites (
    game_id    UUID        NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    player_id  UUID        NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    invited_by UUID        NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status     TEXT        NOT NULL DEFAULT 'pending'
                           CHECK (status IN ('pending', 'joined', 'declined', 'withdrawn')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    emailed_at TIMESTAMPTZ,
    PRIMARY KEY (game_id, player_id)
);

CREATE INDEX game_invites_player ON game_invites (player_id, created_at DESC);
CREATE INDEX game_invites_inviter ON game_invites (invited_by, created_at DESC);

ALTER TABLE game_invites ENABLE ROW LEVEL SECURITY;

-- As before, but up to the host's number of players, and leaving the seats
-- kept for invited friends to them ('held').
CREATE OR REPLACE FUNCTION add_player_to_game(game_id uuid, player_id uuid)
RETURNS text LANGUAGE plpgsql SECURITY INVOKER AS $$
DECLARE
  current_players uuid[];
  current_status  game_status;
  max_seats       integer;
  held            integer;
BEGIN
  SELECT g.players, g.status, COALESCE(g.seats, 4)
  INTO current_players, current_status, max_seats
  FROM games g WHERE g.id = add_player_to_game.game_id FOR UPDATE;

  IF NOT FOUND                                    THEN RETURN 'not_found'; END IF;
  IF current_status <> 'NEW'                      THEN RETURN 'not_new';   END IF;
  IF current_players @> ARRAY[add_player_to_game.player_id]
                                                  THEN RETURN 'duplicate'; END IF;
  IF cardinality(current_players) >= max_seats    THEN RETURN 'full';      END IF;

  SELECT count(*) INTO held FROM game_invites i
  WHERE i.game_id = add_player_to_game.game_id AND i.status = 'pending'
    AND i.player_id <> add_player_to_game.player_id;
  IF cardinality(current_players) + held >= max_seats THEN RETURN 'held';  END IF;

  UPDATE games g SET players = array_append(current_players, add_player_to_game.player_id)
  WHERE g.id = add_player_to_game.game_id;
  UPDATE game_invites i SET status = 'joined'
  WHERE i.game_id = add_player_to_game.game_id AND i.player_id = add_player_to_game.player_id;
  RETURN 'ok';
END;
$$;

-- Invites a player, keeping a seat for them. 'again' means they were invited
-- to this game before (and the host took it back), so they've been told.
CREATE FUNCTION invite_to_game(p_game_id uuid, p_host uuid, p_player uuid)
RETURNS text LANGUAGE plpgsql SECURITY INVOKER SET search_path = public AS $$
DECLARE
  game   games%ROWTYPE;
  before text;
  held   integer;
BEGIN
  SELECT * INTO game FROM games WHERE id = p_game_id FOR UPDATE;
  IF NOT FOUND                            THEN RETURN 'not_found'; END IF;
  IF game.host <> p_host                  THEN RETURN 'not_host';  END IF;
  IF game.status <> 'NEW'                 THEN RETURN 'not_new';   END IF;
  IF game.players @> ARRAY[p_player]      THEN RETURN 'in_game';   END IF;

  SELECT status INTO before FROM game_invites
  WHERE game_id = p_game_id AND player_id = p_player;
  IF before = 'pending'                   THEN RETURN 'pending';   END IF;
  IF before = 'declined'                  THEN RETURN 'declined';  END IF;

  SELECT count(*) INTO held FROM game_invites
  WHERE game_id = p_game_id AND status = 'pending';
  IF cardinality(game.players) + held >= COALESCE(game.seats, 4) THEN RETURN 'full'; END IF;

  IF before IS NOT NULL THEN
    UPDATE game_invites SET status = 'pending'
    WHERE game_id = p_game_id AND player_id = p_player;
    RETURN 'again';
  END IF;
  INSERT INTO game_invites (game_id, player_id, invited_by) VALUES (p_game_id, p_player, p_host);
  RETURN 'ok';
END;
$$;

-- Sets how many play: never fewer than are seated or invited.
CREATE FUNCTION set_game_seats(p_game_id uuid, p_host uuid, p_seats integer)
RETURNS text LANGUAGE plpgsql SECURITY INVOKER SET search_path = public AS $$
DECLARE
  game games%ROWTYPE;
  held integer;
BEGIN
  SELECT * INTO game FROM games WHERE id = p_game_id FOR UPDATE;
  IF NOT FOUND             THEN RETURN 'not_found'; END IF;
  IF game.host <> p_host   THEN RETURN 'not_host';  END IF;
  IF game.status <> 'NEW'  THEN RETURN 'not_new';   END IF;
  SELECT count(*) INTO held FROM game_invites
  WHERE game_id = p_game_id AND status = 'pending';
  IF cardinality(game.players) + held > p_seats THEN RETURN 'too_few'; END IF;
  UPDATE games SET seats = p_seats WHERE id = p_game_id;
  RETURN 'ok';
END;
$$;

-- Postgres lets every role run a new function unless told otherwise, and
-- only the server should run these.
REVOKE ALL ON FUNCTION invite_to_game(uuid, uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION set_game_seats(uuid, uuid, integer) FROM PUBLIC;
