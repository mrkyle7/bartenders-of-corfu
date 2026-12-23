-- Admin powers need more than the login cookie, which every game's server
-- receives (app/admin_unlock.py). Two more kinds of row:
--   admin_unlock   a link sent to the admin's email
--   admin_session  a browser that used one: the hash of a cookie only
--                  Bartenders is ever sent
ALTER TABLE email_verifications
    DROP CONSTRAINT email_verifications_purpose_check,
    ADD CONSTRAINT email_verifications_purpose_check CHECK (purpose IN
        ('verify', 'approve_change', 'delete_account', 'admin_unlock', 'admin_session'));
