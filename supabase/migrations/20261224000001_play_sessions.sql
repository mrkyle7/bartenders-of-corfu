-- Who plays what, and when, across every Cheetah Moon game (app/usage.py),
-- for the admins' usage page on cheetahmoongames.com. One row per sitting: a
-- signed-in player on one game, until they've been away from it for ten
-- minutes. `seconds` is the time they were actually playing (the page on
-- show and touched lately), so it can be less than ended_at - started_at.
CREATE TABLE play_sessions (
    id         BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id    UUID        NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    game       TEXT        NOT NULL CHECK (game ~ '^[a-z0-9][a-z0-9-]{0,39}$'),
    started_at TIMESTAMPTZ NOT NULL,
    ended_at   TIMESTAMPTZ NOT NULL,
    seconds    INTEGER     NOT NULL CHECK (seconds > 0),
    CHECK (ended_at > started_at)
);

CREATE INDEX play_sessions_player ON play_sessions (user_id, game, ended_at DESC);
CREATE INDEX play_sessions_when ON play_sessions (ended_at DESC, id DESC);

ALTER TABLE play_sessions ENABLE ROW LEVEL SECURITY;

-- Adds a stretch of play to the player's current sitting on the game, or
-- starts a new one. A sitting never has more play in it than time passed, so
-- two tabs (or a made-up report) can't inflate it.
CREATE FUNCTION record_play(
    p_user_id UUID, p_game TEXT, p_started_at TIMESTAMPTZ, p_ended_at TIMESTAMPTZ, p_seconds INTEGER
) RETURNS VOID
LANGUAGE plpgsql
SET search_path = public
AS $$
BEGIN
    -- One at a time for each player and game, so two tabs share a sitting.
    PERFORM pg_advisory_xact_lock(hashtextextended(p_user_id::text || ' ' || p_game, 0));

    UPDATE play_sessions s
    SET started_at = LEAST(s.started_at, p_started_at),
        ended_at = GREATEST(s.ended_at, p_ended_at),
        seconds = LEAST(
            s.seconds + p_seconds,
            CEIL(EXTRACT(EPOCH FROM GREATEST(s.ended_at, p_ended_at) - LEAST(s.started_at, p_started_at)))::INTEGER
        )
    WHERE s.id = (
        SELECT id FROM play_sessions
        WHERE user_id = p_user_id AND game = p_game
          AND ended_at >= p_started_at - INTERVAL '10 minutes'
          AND started_at <= p_ended_at + INTERVAL '10 minutes'
        ORDER BY ended_at DESC
        LIMIT 1
    );
    IF NOT FOUND THEN
        INSERT INTO play_sessions (user_id, game, started_at, ended_at, seconds)
        VALUES (p_user_id, p_game, p_started_at, p_ended_at,
                LEAST(p_seconds, CEIL(EXTRACT(EPOCH FROM p_ended_at - p_started_at))::INTEGER));
    END IF;
END;
$$;
