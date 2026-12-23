-- Changing an account's email, and deleting the account, need a yes from the
-- account's current email. Someone who only has a player's login cookie
-- can't move the account to an email of theirs (and then reset the password),
-- or delete it (app/email_verification.py).
--
-- purpose is what clicking the link does:
--   verify          the email is theirs: verify it, or change to it
--   approve_change  sent to the current email: approve changing to new_email,
--                   which is then sent a verify link
--   delete_account  sent to the current email: delete the account
--
-- approved_by, on a verify link for a new email, is the email that approved
-- the change. Without it the link can't change an email, which also stops any
-- link sent before this.
ALTER TABLE email_verifications
    ADD COLUMN purpose TEXT NOT NULL DEFAULT 'verify'
        CHECK (purpose IN ('verify', 'approve_change', 'delete_account')),
    ADD COLUMN new_email TEXT,
    ADD COLUMN approved_by TEXT;
