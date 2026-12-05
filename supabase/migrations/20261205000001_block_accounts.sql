-- A temporary block, set by an admin: the player can still sign in, but
-- cheetahmoongames.com sends them to a page saying their account is blocked
-- (its sign-in checks `blocked` in /userDetails). Nothing else changes: it is
-- not a deactivation. Row level security is already on for users, and the
-- public roles have no grants on it.
ALTER TABLE users ADD COLUMN blocked_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN blocked_by UUID;
