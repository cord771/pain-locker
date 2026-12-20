# Getting a runner's data

**Best: the Strava connector in Claude** (Settings → Connectors → Strava; one sign-in, needs a Strava subscription). Use the exports below when that isn't an option.

Ask for the fastest option first. Only summary files are needed; tell runners not to send GPS files, and never read them.

## Garmin

- **Activities (instant):** on connect.garmin.com (computer), Activities → All Activities → scroll back to the earliest date needed → Export CSV. Distances follow the account's units (use `--units km` if metric).
- **Full account export (1–2 days by email):** Account settings → Data Management → Export Your Data. Contains daily HRV, sleep, stress and Body Battery. The email goes to the Garmin account's address; check spam and promotions.
- **Daily health, faster:** in Claude Code, the `garminconnect` Python library can pull HRV, resting HR, sleep, stress, Body Battery and training readiness. Type the password only into the terminal. Garmin rate-limits logins: if blocked (429 or Cloudflare 1015), stop retrying for a few hours or use a different network. Save one row per date with columns like `date,hrv,rhr,sleep_score,sleep_hrs,stress,body_battery,readiness`; `ingest` reads that CSV directly, and also reads a workbook with `Daily Health`, `Sleep`, `HRV` and `Training Readiness` sheets.

## Strava

On strava.com (computer): Settings → My Account → Download or Delete Your Account → Get Started → Request/Download your archive. Do not click anything about deletion. The email link downloads a zip; send only `activities.csv` from it (the zip also holds contacts, messages and photos). `ingest` accepts either the zip or `activities.csv` and reads only that file.

## Runkeeper

On runkeeper.com (computer): Settings gear → Account Settings → Export Data → choose a start date before the first run → Export Data → Download Now. Send only `cardioActivities.csv`. Manually entered activities are not exported.

## Apple Watch / others

Not parsed yet. Ask the runner to sync to Strava and export from there, or paste recent runs (date, distance, time, average HR) and build a CSV with the Strava columns.

## Privacy

Use a first name or label only. Strip locations from anything shown publicly, and ask before using one runner's data to illustrate another's.
