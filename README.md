# SCI List: San Clemente Island Community Platform

A community website for the roughly 300 people living and working on San Clemente Island, California. Residents use it to buy and sell, give things away, offer volunteer help to neighbors, report lost and found items, keep up with events and announcements, ask each other questions in a live chat, and find emergency contacts in one place.

**Live site:** https://www.sciconnect.net

## Features

- **Marketplace.** Members post items with photos in four categories: **For Sale**, **Free Stuff**, **Community Posts**, and **Volunteer Service**. Volunteer Service lets residents offer free help to each other, such as helping a neighbor move, with no price required. Posts marked sold, taken or found get a stamp and are removed automatically after three months.
- **Lost & Found.** Reports with photos, cleared automatically after three months.
- **Island Chat.** A live group chat with photo sharing. Members can edit and delete their own messages and report others. An AI search answers questions such as "store hours today" from past messages.
- **Events and announcements,** plus an **emergency contacts** page.
- **Live Flights.** A map of air traffic around the island, embedded from ADS-B Exchange.
- **Interactive island map,** built with React and Leaflet (`map_frontend/`).
- **Accounts.** Email verification, password reset by code, and passkey (Face ID / fingerprint) sign-in. Posts and chat are for members only.
- **Installable app (PWA).** Works from the phone home screen and has an offline page.

## Safety and moderation

- AI screening of text and photos before posts go public. Anything flagged waits for admin review.
- A spam filter on the contact form, and member reporting of posts and chat messages.
- Rate limits on login, sign-up and reports to stop password guessing and abuse.
- Photos are shrunk on upload, and chat photos are deleted after 7 days to save space.

## Automatic monitoring

Scheduled jobs on the server keep the site healthy without anyone watching it:

| Job | When | What it checks |
|---|---|---|
| `site_checkup` | Every hour | Main pages load, database OK, new server errors, login attacks, new admin accounts |
| `site_checkup --deep` | Every night | Security settings, HTTPS and certificate expiry, known security holes in packages (`pip-audit`) |
| `check_storage` | Daily | Warns at 90% of the disk quota |

Problems trigger an in-site notification and an email to the admin. A follow-up email is sent once the problem is fixed.

## Tech stack

- **Backend:** Python 3.12, Django 5.2, Django REST Framework, SQLite
- **Frontend:** Django templates, Bootstrap, vanilla JavaScript, and React + Vite for the map
- **Integrations:** OpenAI (moderation and chat search), Twilio (SMS, optional), Gmail SMTP, WebAuthn passkeys
- **Hosting:** PythonAnywhere, with deploys automated through its API
- **Tests:** 140+ Django tests (`python manage.py test community`)

## Run it locally

1. **Create a virtual environment and install packages**

   ```bash
   python -m venv .venv
   .venv\Scripts\activate        # Windows
   source .venv/bin/activate     # macOS/Linux
   pip install -r requirements.txt
   ```

2. **Create your settings file.** Copy `.env.example` to `.env` and fill in your own values. Every value is optional for local use: without email settings, emails print to the console; without Twilio, SMS is skipped; without OpenAI, photos are auto-approved.

   ```bash
   cp .env.example .env          # macOS/Linux
   copy .env.example .env        # Windows
   ```

3. **Set up the database and an admin account**

   ```bash
   python manage.py migrate
   python manage.py createsuperuser
   ```

4. **Start the site** and open http://127.0.0.1:8000. The admin panel is at `/admin/`.

   ```bash
   python manage.py runserver
   ```

## Secrets

No passwords, API keys or tokens are stored in this repository. All of them are read from a `.env` file that is listed in `.gitignore`. `.env.example` lists every setting with blank or placeholder values. The database (`db.sqlite3`), uploaded photos (`media/`) and server logs are also kept out of Git.
