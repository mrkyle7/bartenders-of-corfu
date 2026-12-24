-- Rematches (app/rematch.py): the finished game a new one follows.
ALTER TABLE games ADD COLUMN rematch_of UUID REFERENCES games(id) ON DELETE SET NULL;

-- One rematch at a time for each game, so players who ask for one at the same
-- moment end up at the same table. Once it's over they can have another.
CREATE UNIQUE INDEX games_one_rematch ON games (rematch_of)
    WHERE rematch_of IS NOT NULL AND status <> 'ENDED';
