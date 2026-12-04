# GIGO Sports — local pilot

A Django web app for running pickleball **multiweek leagues** and **tournaments**:

- **Directors:** a weekly planner and an organizer dashboard.
- **Players:** a phone-first Join flow and a "my next match" view.
- **Spectators:** live scores and standings.

This folder started as a copy of the Learning Log project. The Learning Log
features were removed (see *What changed from Learning Log*). Locally everything runs on
SQLite and is not connected to the original site. To put it online, see *Deploying to Render*.

## Run it (Windows PowerShell)

Run these from the `PickleballApp` folder. They use the existing virtual
environment at `.\djangovenv`.

```powershell
# 1. Install dependencies into the existing virtual environment
.\djangovenv\Scripts\python.exe -m pip install -r requirements.txt

# 2. (Optional) confirm the database is the local SQLite file inside PickleballApp
.\djangovenv\Scripts\python.exe manage.py shell -c "from django.conf import settings as s; d=s.DATABASES['default']; print(d['ENGINE'], d['NAME'])"

# 3. Create / update the database tables
.\djangovenv\Scripts\python.exe manage.py migrate

# 4. Load the fictional demo data (--reset recreates the demo events and keeps any others)
.\djangovenv\Scripts\python.exe manage.py seed_demo --reset

# 5. Run the tests
.\djangovenv\Scripts\python.exe manage.py test

# 6. Start the server, then open http://127.0.0.1:8000/
.\djangovenv\Scripts\python.exe manage.py runserver
```

**Start from an empty database:** stop the server, delete the file, then migrate:
`Remove-Item .\db.sqlite3`, then `.\djangovenv\Scripts\python.exe manage.py migrate`.

**Logo files are in git; keep the GitHub repository private.** `events/static/events/icons/`
(the logo, browser-tab and home-screen icons) is tracked so the live site has them. The original
artwork (`Navy Bicycle Kick Soccer Silhouette.png`) and design mockups stay out of git.

**Try it on a phone (optional):**

```powershell
.\djangovenv\Scripts\python.exe phone_test.py
```

It uses its own fresh demo database and prints the address to open on the phone. Use
your home Wi-Fi or your phone's own hotspot, never a shared network: anyone on the same
network can open the app while it runs. Windows Firewall may ask for permission.

**Demo the clubs features (optional):**

```powershell
.\djangovenv\Scripts\python.exe demo_clubs.py --fresh
```

Then open `http://localhost:8001/`. It copies `db.sqlite3` to `demo-clubs.sqlite3` and adds a
fictional Dallas club and an upcoming, published Waco Winter Classic, so your own data is never
changed. `director@example.com` is the Waco club director there.

**Install it like a phone app (optional):** on this PC, Chrome and Edge can install the
site from `http://127.0.0.1:8000/` using the install icon in the address bar. On a phone,
iPhone Safari offers *Share → Add to Home Screen*. Android's full install and the offline
page need HTTPS, so they will not work over a plain `http://192.168…` address. This is an
installable web app; native App Store / Play Store apps remain in the backlog.

## Demo accounts

Every demo account uses the password **`PickleDemo!2026`**. All names and
addresses are fictional (`@example.com`).

| Role | Email | What to try |
|---|---|---|
| Director | `director@example.com` | **Organize** tab: weekly planner, court view, roster, playoffs, staff |
| Co-admin | `coadmin@example.com` | Same management tools, Riverside league only |
| Scorekeeper | `scorekeeper@example.com` | Court view and score entry for Riverside only. No planner, no roster |
| Player (returning) | `player@example.com` | Home → *My events* shows the next match. Join *Saturday Scramble Social* in two taps |
| Spectator | `spectator@example.com` (or logged out) | View-only: live round, schedules, standings |
| Players | `p01@example.com` … `p24@example.com` | Rostered players. Scramble players include `p13`–`p19`. `p20` plays in two Fall Classic divisions |
| Site admin | `admin@example.com` | **Organize → Organizers**: approve, add or remove organizers. Django Admin at `/admin/` is only a fallback |

### Demo events

| Event | What it shows |
|---|---|
| **Riverside Tuesday League** (live, registration closed) | 6 teams on 4 courts, 6–8 PM. Week 1: 2 matches each = 6 matches, all scored. Week 2: copied, then changed to 3 each = 9 matches, published, first round scored. Week 3: draft copy |
| **Saturday Scramble Social** (open, 1 player spot left) | Log in as `player@example.com`, tap Join → Confirm. That fills 8 players. As director, generate the session: 7 rounds on 2 courts, everyone partners everyone once |
| **Fall Classic Doubles** (open) | Round robin plus a top-4 playoff. "2 of 6 team spots left". Two divisions share a player |
| **Harvest Cup** (completed) | Round robin → reviewed seeds → final → champion |
| **Members Night Scramble** (private) | Hidden from lists and direct links. Opens only with the join code **`MEMB26`** or its invite link |

## Main pages

| URL | Page |
|---|---|
| `/` | Pick a sport on the first visit; afterwards goes straight to that sport |
| `/sports/` | All sports (the switch link in the header) |
| `/sports/pickleball/` | Sport home: Live now · Open for registration (grouped by date) · My events. Has a join-code box |
| `/events/` | All public events (where you land after logging out) |
| `/e/<event>/` | Event page: sticky Join bar, current round, divisions, invitation link, QR code, text-message link |
| `/e/<event>/register/` | The single confirmation screen. Asks for a division or partner only when needed |
| `/join/<CODE>/` | Invitation link / QR target (`?d=<division id>` preselects a division) |
| `/users/reset/` | Reset a password. Locally the email is printed in the `runserver` terminal |
| `/users/register/` | Sign up to play, or to organize (`?as=organizer` preselects it; a site admin approves) |
| `/users/profile/` | My profile: photo, flag, skill level, match statistics |
| `/users/profile/edit/` | Edit profile and photo |
| `/updates/` | A player's updates: their matches moved, cancelled, added or re-paired (in the app only, no email yet) |
| `/organize/` | Organizer dashboard |
| `/organize/start/` | Ask to become an organizer (also linked from the profile) |
| `/organize/requests/` | Site admins approve, add and remove organizers. New requests are emailed to `GIGO_ORGANIZER_EMAILS` (comma-separated), or to every site admin when it is not set. Locally the email prints in the server terminal |
| `/organize/<event>/meetings/<n>/` | Weekly planner: settings, live target analysis, generate, edit, publish |
| `/organize/<event>/courts/` | Court-by-court event-day view with quick score entry |

## How the weekly planner works

1. **Create a week**, or **copy the last week**. A copy keeps the times, courts,
   slot length, targets, rules and attendance, dated one week later. Edit
   anything in the copy; the original week is unchanged.
2. **Set the week's targets** for each division: matches per team, total
   matches, or both. The analysis box updates as you type:
   - "6 teams × 2 each ÷ 2 = 6 matches".
   - Conflicts are explained, e.g. 5 teams × 2 each needs 5 matches, not 4.
   - Uneven totals show who would play more, and you choose an option.

   **Who plays whom** is a separate choice from **how many**:
   - a number of matches against available opponents;
   - every opponent once or twice;
   - full partner rotation for scrambles.

   Rematches can be allowed, avoided within the week, or avoided across the
   whole league. Badges show which settings apply to *this week only*; event
   settings apply to the whole league.
3. **Save & generate draft.** The schedule never double-books a court, team or
   player, including players in two divisions, and it respects rest time.
   - The report compares requested and scheduled matches for every team or player.
   - Matches that cannot fit are kept as **Unscheduled**, never dropped.
   - The report names the constraint and suggests a concrete fix, e.g.
     "Extend the end time to 9:00 PM", "Use 2 courts", or "Reduce rest to 0 minutes".
4. **Edit** any match: move its time, court or date, re-pair it, cancel or restore it,
   or add or remove matches.
   In a published week, an edit that would double-book someone or a court is refused.
5. **Publish** one week at a time. Publishing is blocked while there are overlaps
   or unscheduled matches. Checks cover every meeting of the event on that day.
   The **publish check** also lists missed targets, divisions with no matches, repeats,
   short rest and times outside the window. The director must confirm those first.
6. **Change a published week** with **Preview new schedule**. Players keep seeing the
   current schedule until you choose **Publish these changes**. Recorded results are kept
   and other weeks are never touched. Moved matches are marked *Rescheduled*.

## Project layout

```
pickleball_site/          settings, root URLs, WSGI/ASGI (renamed from learning_log)
competition/              plain-Python scheduling & ranking logic (no Django imports)
  targets.py              matches-per-team ↔ total matches, court/time capacity
  pairing.py              who plays whom, rematch avoidance, round robin
  scheduler.py            court/slot packing, overlap & rest checks
  rotation.py             scramble partner rotation and feasibility
  standings.py            standings and tie-breaks
  playoffs.py             seeding and bracket helpers
  tests.py                unit tests for the above
events/                   Django app
  models.py               Event, Division, Entry, EventRole, Meeting, MeetingPlan, Match, MatchLineup, ScoreAudit
  permissions.py          event-scoped roles, enforced in every view
  services/               registration, scheduling, scoring, roster changes, playoffs, standings
  views.py                public / player pages
  organize_views.py       organizer dashboard
  management/commands/seed_demo.py
  tests/                  Django tests for the required scenarios
users/                    email login, signup, player profile (kept from Learning Log, adapted)
COMPETITION_RULES.md      provisional tie-breaks, forfeits, disputes, locked settings
```

The `competition` package works only with plain values (ids, numbers, lists).
A future mobile API could call the same functions through the `events/services` layer.

## What changed from Learning Log

- **Kept and adapted:** Django auth, sessions, CSRF, and POST-only logout with
  a CSRF token. The `users` app now logs in by email. Signup collects email,
  name, level and password, and both login and signup return to `?next=`
  (for example, a half-finished registration). After login you land on the
  pickleball home; after logout, on the public events page.
- **Removed:** the `MainApp` app (Topic/Entry models, forms, views, URLs,
  templates, admin and migrations), `testcode.py`, the Bootstrap CDN
  templates, and Learning Log branding.
- **Renamed:** `learning_log` → `pickleball_site`, updated in `manage.py`,
  settings, WSGI, ASGI and `start.sh`. `start.sh` is now a local helper only.
- **Settings:**
  - The production secret key and the Render host were removed. A local-only
    key is used, which can be overridden with `DJANGO_SECRET_KEY`.
  - The copied `db.sqlite3` was deleted and rebuilt from the new migrations.
    It held only the empty Learning Log schema: no users or entries.
- **Dependencies:** `requirements.txt` lists only what the app uses:
  Django, Pillow (profile photos), segno (QR codes), asgiref, sqlparse and tzdata, plus
  gunicorn, WhiteNoise and psycopg for the live site. Older packages (bootstrap4,
  beautifulsoup4) may still be installed in the venv but are unused.

## Deploying to Render

The same code runs locally and on Render. With no environment variables it is the local
setup above; Render's variables switch on the live setup (`pickleball_site/settings.py`):
PostgreSQL, debug off, HTTPS-only cookies, static files served by WhiteNoise.

**One-time setup**

Quickest: on Render choose **New > Blueprint** and pick the repository. `render.yaml` creates the
free PostgreSQL database and the web service together, generates `DJANGO_SECRET_KEY` and fills
`DATABASE_URL`; then continue at step 4. By hand instead:

1. Push this project to a **private** GitHub repository (the logo icons are in git).
2. On Render, create a **PostgreSQL** database. Copy its *Internal Database URL*.
3. Create a **Web Service** from the repository, branch `main`, runtime Python:
   - Build command: `./build.sh` (installs requirements, collects static files, runs migrations)
   - Start command: `python manage.py make_owner && gunicorn pickleball_site.wsgi:application`
   - Environment variables:

     | Variable | Value |
     |---|---|
     | `DATABASE_URL` | the Internal Database URL from step 2 |
     | `DJANGO_SECRET_KEY` | a new long random value, used nowhere else |
     | `DJANGO_DEBUG` | `0` |
     | `PYTHON_VERSION` | `3.14.5` if Render does not pick it up from `.python-version` |
     | `DJANGO_ALLOWED_HOSTS` | only for a custom domain, e.g. `gigosports.com` (the onrender.com name is automatic) |
     | `DJANGO_MEDIA_ROOT` | only with a Render disk, e.g. `/var/data/media`, so profile photos survive deploys |
     | `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DJANGO_FROM_EMAIL` | only to send real email; otherwise emails appear in the service's logs |
     | `GIGO_ORGANIZER_EMAILS` | who is told about organizer requests (otherwise every site admin) |

   The site refuses to start on Render with debug on or without its own secret key.
4. Make yourself the owner. The migrations already created the Waco Regional club.
   - **Free plan (no Shell):** sign up on the live site with your own password, then in Render
     add the environment variable `GIGO_OWNER_EMAIL` = that email and save. The site restarts and
     its start command runs `make_owner`, which makes that account a site admin and Waco Regional
     director (if you set it before signing up, use *Manual Deploy > Restart service* afterwards).
     No password ever goes into a setting.
   - **With a Shell:** `python manage.py createsuperuser`, then
     `python manage.py club_role waco-regional <your email> director`.
5. Never run `seed_demo` or `demo_clubs` on Render: their password is in this README.

**Every change after that:** work and test locally on a branch, merge into `main`, push.
Render rebuilds and runs any new migrations; the PostgreSQL data stays. Take a backup of the
database in Render's dashboard before deploying a change that includes migrations.

**Check before relying on it:** Render's prices and free-tier limits; that visitors' addresses
are told apart (the login and join-code limits use the entry Render's proxy adds to
`X-Forwarded-For`; set `DJANGO_PROXY_HOPS` if Render adds more than one); and raise
`DJANGO_HSTS_SECONDS` (one hour by default) once HTTPS has worked for a while.

## Backlog (not in the pilot)

- **Ladder automation:** the client still needs to define ladder movement rules.
- **Plain-language event creation**, e.g. "six teams, four courts, two hours,
  everyone plays twice". It should fill in the same editable planner form
  rather than bypass it.
- Email/SMS notifications when a week is published. Today, sharing uses the
  invitation link, QR code and an `sms:` link.
- Out of scope for the pilot: payments, wallet, chat, native mobile apps.

## Known limitations

- **Measured capacity (1 December 2026, one laptop).** Test data: 12 leagues, 2,376 matches,
  400 accounts, SQLite, Django's development server with debug off (Intel i7-12650H, test
  traffic created on the same PC).
  - 300 people, each opening a page about every 20 seconds: 95% of pages under 0.25 s, no errors.
  - 400 people: too slow, with errors. The limit is about 20 pages per second.
  - 8 scorekeepers saving without a break while 100 people browsed: all 160 scores saved;
    95% of saves under 2.4 s.
  - 60 players joining a 10-spot division at the same instant: exactly 10 got in.
  - This says nothing about a hosted server, which must be tested again. The client's
    "500 users" still needs defining: accounts, entrants, or people at the same moment.
    A shared deployment should use a production web server and PostgreSQL.
- The scheduler uses fast heuristics with deterministic restarts, not an
  exact solver. In rare tight cases it can report a match as unscheduled even
  though a perfect packing exists. It always reports this rather than dropping
  the match, and the director can place it by hand.
- Players see their schedule by refreshing. Live pages reload every 60
  seconds; there are no websockets or push notifications.
- Partners without an account are stored by name only. They can't log in to
  see their schedule until they sign up and the director links them by
  substitution.
- Divisions may state who may enter; players (and each doubles partner with an account)
  confirm it when joining. Gender and level are not checked automatically.
- Playoffs are single game, single elimination, with 2, 4 or 8 teams.
  Matches are best-of-one.
- Times use the `America/Chicago` time zone (`TIME_ZONE` in settings).
