-- Break reminders (app/breaks.py): each player's settings for the reminder
-- every Cheetah Moon game shows after a stretch of play
-- (cheetahmoongames.com/break.js). A player without a row has the defaults.
-- Players change their own, unless they have a parent: then their parents do,
-- from the family page, and also choose whether the child can dismiss it.
CREATE TABLE break_settings (
    user_id        UUID        PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    enabled        BOOLEAN     NOT NULL DEFAULT true,
    play_minutes   SMALLINT    NOT NULL DEFAULT 30 CHECK (play_minutes BETWEEN 5 AND 240),
    break_minutes  SMALLINT    NOT NULL DEFAULT 5 CHECK (break_minutes BETWEEN 1 AND 60),
    snooze_minutes SMALLINT    NOT NULL DEFAULT 5 CHECK (snooze_minutes BETWEEN 1 AND 30),
    can_dismiss    BOOLEAN     NOT NULL DEFAULT true,
    updated_by     UUID        REFERENCES users(id) ON DELETE SET NULL,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE break_settings ENABLE ROW LEVEL SECURITY;
