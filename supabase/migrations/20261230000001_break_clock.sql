-- Break reminders (app/breaks.py): whether live games show a small countdown
-- to the player's next break in the top right corner (cheetahmoongames.com
-- break.js). Off unless the player, or their parent, turns it on.
ALTER TABLE break_settings ADD COLUMN show_clock BOOLEAN NOT NULL DEFAULT false;
