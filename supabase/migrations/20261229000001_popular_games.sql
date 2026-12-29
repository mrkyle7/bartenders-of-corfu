-- How long each game was played in sittings that ended after p_since, for the
-- home page's Hot filter (app/usage.py). Totals only: no players.
CREATE FUNCTION popular_games(p_since TIMESTAMPTZ)
RETURNS TABLE (game TEXT, seconds BIGINT)
LANGUAGE sql
STABLE
SET search_path = public
AS $$
    SELECT s.game, SUM(s.seconds)::BIGINT
    FROM play_sessions s
    WHERE s.ended_at >= p_since
    GROUP BY s.game;
$$;
