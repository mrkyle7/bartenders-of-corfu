-- popular_games also says how many times each game was played: its sittings,
-- which are at least ten minutes apart for each player (see record_play), so
-- a quick turn now and then counts each time.
-- Dropped first, as a function's columns can't be changed in place.
DROP FUNCTION popular_games(TIMESTAMPTZ);

CREATE FUNCTION popular_games(p_since TIMESTAMPTZ)
RETURNS TABLE (game TEXT, seconds BIGINT, plays BIGINT)
LANGUAGE sql
STABLE
SET search_path = public
AS $$
    SELECT s.game, SUM(s.seconds)::BIGINT, COUNT(*)
    FROM play_sessions s
    WHERE s.ended_at >= p_since
    GROUP BY s.game;
$$;
