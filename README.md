# Bartenders of Corfu

[![Test](https://github.com/mrkyle7/bartenders-of-corfu/actions/workflows/test.yml/badge.svg)](https://github.com/mrkyle7/bartenders-of-corfu/actions/workflows/test.yml)

[![Build and Push to Artifact Registry](https://github.com/mrkyle7/bartenders-of-corfu/actions/workflows/build-and-push.yml/badge.svg)](https://github.com/mrkyle7/bartenders-of-corfu/actions/workflows/build-and-push.yml)

[![Cloud Run Deploy](https://github.com/mrkyle7/bartenders-of-corfu/actions/workflows/cloud-run-deploy.yml/badge.svg)](https://github.com/mrkyle7/bartenders-of-corfu/actions/workflows/cloud-run-deploy.yml)

Python implementation of the best game ever made (about making cocktails and getting drunk and also winning through spectacular kareoke).

# Start it up

Note you'll need uv and supabase installed. [supabase cli](https://supabase.com/docs/guides/local-development/cli/getting-started)

```
supabase start --network-id k3s-net
./run-local.sh
```

access on http://localhost:8080

# Supabase

```
supabase start --network-id k3s-net
```

To add migrations: `supabase migration new ...`

Apply migrations: `supabase migration up`

Reset all data: `supabase db reset --network-id k3s-net`

# Push Notifications

The installed PWA uses [Web Push](https://developer.mozilla.org/en-US/docs/Web/API/Push_API) ([VAPID](https://datatracker.ietf.org/doc/html/rfc8292)) to notify players when a friend invites them, a game starts, it's their turn or a game ends — even when the app is fully closed.

- **Turning them on:** players press "Turn on notifications" on the home page; the browser only asks for permission then. Every page load after that re-sends the device's subscription, so a device the server forgot, one signed in to another account, or one subscribed with old VAPID keys is picked up again (`static/push.js`).
- **Who's told:** not a player looking at the game, meaning its page (bar top) is shown and in focus. The page posts `/v1/games/{id}/looking` (`{tab, looking}`) every 15 seconds while it is, and straight away when it's hidden or loses focus (`watchGame` in `static/push.js`); the server forgets a page after 30 seconds, so a locked phone soon stops counting (`app/presence.py`, kept in each instance's memory, so with several instances an extra notification can slip through). Polling the game doesn't count. `POST /v1/games/{id}/away` still clears all of a player's pages.
- **When:** after every game action, before the reply goes: Cloud Run slows the CPU once a reply has gone (`cpu_idle`), which could leave a notification unsent. Each push is capped by `push.py`'s timeout. It reads the game afresh, since bots move within the same request: the next human is told, not the bot. Game over and cancelled games go to every human not watching.
- **Before a game starts:** a friend is told they're invited (or emailed, at most once a day, if none of their devices get notifications: `app/invites.py`), the host hears who joins or can't come, and everyone but whoever took the last seat, or pressed start, hears that it has started (`_notify_started`).
- **Each game** has one notification at a time (`tag`), the latest replacing the last. Notifications wait a day for an offline device.

## How it works

```
Your Server (Cloud Run)          Browser Vendor             Player's Device
        │                        Push Service                      │
        │   1. Player grants                                       │
        │      notification permission ◄───────────────────────── │
        │                                                          │
        │   2. Browser subscribes to push service, gets endpoint  │
        │ ◄──────────────────────────────────────────────────────  │
        │                                                          │
        │   3. Browser POSTs subscription {endpoint, p256dh, auth}│
        │ ◄──────────────────────────────────────────────────────  │
        │   (stored in Supabase push_subscriptions table)         │
        │                                                          │
        │   ── later, when a turn changes ──                      │
        │                                                          │
        │   4. Server encrypts payload with p256dh/auth,          │
        │      signs with VAPID private key,                       │
        │      POSTs to endpoint URL ──────────────────────────►  │
        │                             5. Push service delivers ──► │
        │                                                          │
        │                             6. Browser wakes service    │
        │                                worker via `push` event ► │
        │                                                          │
        │                             7. Service worker shows     │
        │                                OS notification ────────► │
```

## Key pieces

| What | Where |
|---|---|
| VAPID keys | Made by the server and kept in the database (`vapid_keys`): see below |
| Server-side send | `app/push.py` |
| Subscription storage | `supabase/migrations/20260509000001_push_subscriptions.sql` |
| Who's told, and when | `_notify_after_action` in `app/api.py`, `app/presence.py` |
| API endpoints | `POST /v1/push-subscriptions` (https push services only), `DELETE /v1/push-subscriptions` (your own devices), `GET /vapid-public-key`, `POST /v1/games/{id}/away` |
| Service worker handler | `static/sw.js` — `push` and `notificationclick` events |
| Browser subscription | `static/push.js` (`window.bocPush`), used by `static/script.js` and `static/bar/app.js` |

## The keys

The key pair that signs notifications lives in the database (`vapid_keys`, one row), so there are no secrets to set up. The first server that needs it makes it and saves it, and every later server uses the same pair (`get_keys()` in `app/push.py`). If the database can't be read, no notifications are sent and `/vapid-public-key` answers 503 until it can.

The keys used to be the Secret Manager secrets `vapid-public-key` and `vapid-private-key`, read as `VAPID_PUBLIC_KEY` and `VAPID_PRIVATE_KEY`. A server that finds no pair in the database saves those, if it has them, so devices that already had notifications keep getting them. After that the secrets can be removed from `terraform/bartenders.tf` in [mrkyle7/cheetahmoongames](https://github.com/mrkyle7/cheetahmoongames). This is the way ADDING_A_GAME.md there describes for every game's notifications.

## References

- [Web Push Protocol (RFC 8030)](https://datatracker.ietf.org/doc/html/rfc8030)
- [VAPID — Voluntary Application Server Identification (RFC 8292)](https://datatracker.ietf.org/doc/html/rfc8292)
- [MDN — Push API](https://developer.mozilla.org/en-US/docs/Web/API/Push_API)
- [MDN — Service Worker API](https://developer.mozilla.org/en-US/docs/Web/API/Service_Worker_API)
- [pywebpush library](https://github.com/web-push-libs/pywebpush)

# Infrastructure

Bartenders runs at **https://bartenders.cheetahmoongames.com**, one of the games on [cheetahmoongames.com](https://cheetahmoongames.com).

Its Google Cloud setup lives in **[mrkyle7/cheetahmoongames](https://github.com/mrkyle7/cheetahmoongames)**, next to the other games: `terraform/bartenders.tf` covers the Cloud Run service, secrets, subdomain and IAM. Change infrastructure there; its workflow applies Terraform when changes merge.

This repo's `.github/workflows/ci-cd.yml` still deploys the app itself: it pushes Supabase migrations, syncs the Supabase secrets and deploys a new image to the `bartenders` service.

With `COOKIE_DOMAIN=cheetahmoongames.com` (set in that Terraform), the login cookie is shared across every `cheetahmoongames.com` subdomain; see `app/auth_cookie.py`. Unset, as in local runs and tests, the cookie is host-only.

Bartenders' accounts are the Cheetah Moon accounts for every game on the site:

- Players sign in at `https://cheetahmoongames.com/login`: `GET /login` here redirects there, with `next` pointing back to the page that sent the player (`LOGIN_URL` overrides the address, e.g. for local runs). `GET /profile` likewise redirects to the account page there, `https://cheetahmoongames.com/profile` (`PROFILE_URL` overrides it), which changes email and password through `PATCH /v1/users/me/email` and `PATCH /v1/users/me/password` here. There are no sign-in or profile pages in this repo.
- The home page passes sign-in, sign-up and sign-out on to `/login`, `/register`, `/logout` and `/userDetails` here.
- `GET /v1/auth/keys/{kid}` returns the public key for a login token's `kid`, so other games can check the `userjwt` cookie themselves.
- Signing in with Google: the home page's sign-in page shows Google's "Sign in with Google" button and passes the ID token it gets to `POST /v1/auth/google {credential}`. That checks the token (Google's signature, issued for `GOOGLE_CLIENT_ID`, not expired) and signs in the account linked to that Google account (`users.google_id`, Google's user ID); failing that, it links the account with the same email, ignoring case, as long as Google has verified the email; failing that, it makes a new account named from the Google profile, with no password (a reset link sets one). It answers like `/login`, with `created: true` and 201 for a new account; 401 for a bad token, 403 when the account can't be used (unverified email, deactivated, or the email's account is linked to another Google account), and 503 without `GOOGLE_CLIENT_ID`. `/userDetails` includes `has_password` and `google_linked`. Code: `app/google_sign_in.py`.
- Login alerts: the account named by `LOGIN_ALERTS_TO` (a username, set in Terraform) gets a push notification when a player turns up after at least 6 hours unseen: signing in or making an account, or opening any Cheetah Moon game or the home page with a saved sign-in. What they do after that isn't reported, nor are bots or the owner. Players are seen when Bartenders' pages or the home page ask `/userDetails` (the home page's server marks its requests with `X-Cheetah-Moon-Home`), when they use the game API (`/v1/games…`), when they sign in, and when another game reports them with `POST /v1/activity/seen {place}` (its `auth.js` does, through cheetahmoongames.com, with the player's own cookie; `place` is the game's Cloud Run service name). The time is kept in `users.last_seen_at`, written at most every 5 minutes per player per server, and only one server can see a player come back. Guests (no account, in games that allow them) are reported by the game's server: `POST /v1/activity/guest-seen {name}` with a Google identity token for its Cloud Run service account (`Authorization: Bearer`, audience `https://cheetahmoongames.com`, account `<service>-run@<project>`, which also names the game), relayed by cheetahmoongames.com. They're known only by name, so the same rule applies per game and name (`guest_visits`). Code: `app/activity.py`.
- Families: parents see how their children are doing in the Cheetah Moon games. A parent asks for a child by their account's email (`POST /v1/family/ask {email}`, kept lower case in `family_asks`); nothing is shared until the child, signed in, says yes (`POST /v1/family/answer {parent, allow}`), which makes a link (`family_links`). Either can undo it (`POST /v1/family/remove {id}`), and a parent can stop asking (`POST /v1/family/unask {email}`). `GET /v1/family` is everything the home page's `/family` shows (children, emails asked for, who's asking, parents); `GET /v1/family/children` is a parent's children for games, which ask it with the parent's own cookie through cheetahmoongames.com. Code: `app/family.py`.
- Child accounts: a parent makes one for a child without an email (`POST /v1/family/child {name}`): no email or password, `managed_by` the parent, and linked as their child straight away. Nobody can sign in to it. The parent switches to it to let the child play (`POST /v1/family/switch {id}`): the login cookie becomes the child's, with a `parent` claim, so games keep the child's results against the child's id. Switching back needs the parent's own password (`POST /v1/family/switch-back {password}`; a parent who signs in with Google signs in again instead). A child account can't change its password, email or family, or delete itself. `/userDetails` says `managed`, and `parent` while a parent is playing as their child.
- Forgotten passwords: `POST /v1/auth/password-reset {email, next?}` emails a one-time link (valid for an hour, at most 3 an hour per account) through [Brevo](https://www.brevo.com), always answering 202 so it doesn't reveal which emails have accounts. `POST /v1/auth/password-reset/confirm {token, new_password}` sets the password, signs out every other session and signs the player in. The pages for it are on the home page. Emails need `BREVO_API_KEY` (the `BREVO_API_KEY` GitHub secret, synced to Secret Manager on deploy) and `EMAIL_FROM`, a sender Brevo has verified; without a key nothing is sent. Code: `app/password_reset.py`, `app/email_sender.py`.

# Testing

Run `uv run pytest`