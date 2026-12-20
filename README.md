# Pain Locker

An AI running and triathlon coach, built as a Claude skill (`mind-body-run-coach`). It learns a runner's own numbers from their training data, then gives a readiness call each morning, writes training plans, debriefs runs and forecasts race times.

Live site: https://pain-locker.vercel.app

I built it with Claude Code. Four people use it, including me.

## What it does

- **Morning check-in.** The runner rates Sleep, Calm, Energy, Legs and Motivation from 1 to 7, and can add watch numbers (HRV, resting HR, sleep score, Body Battery). The coach returns a verdict of GO, MODIFY or RECOVER, adjusts the day's workout, and renders a briefing card.
- **Calibration.** It reads Garmin, Strava or Runkeeper exports and works out a personal easy heart-rate ceiling, easy pace, race pace, consistency, and how much life stress shows up in the runner's heart rate.
- **Training plans.** Base, Build, Peak and Taper phases, a cutback every fourth week, weekly mileage increases capped at about 12%, with paces from the runner's own data. Triathlon plans add swim and bike sessions.
- **Post-run debrief.** It starts with "How'd it go?", pulls effort, limiter and pain location out of the answer, then compares how the run felt with what the watch recorded.
- **Race forecasts** for 5K through marathon, 70.3 and full Ironman, as a finish-time range. Each forecast is dated and never edited afterward.
- **Weekly recap**, a daily checklist and streak, and a safety reference that tells the runner to stop and get checked for red-flag symptoms.

## How it works

The skill is split in two:

- **`SKILL.md`** tells Claude how to coach: which mode to use, how to word the questions, and when to hand off to safety guidance.
- **`scripts/coach.py`** (Python, pandas) does every calculation. Claude never estimates a pace, zone or score itself. The script ingests exports, cleans the data, calibrates, scores readiness, builds plans and forecasts, and writes the HTML cards.

Some of the rules:

- **Feel wins ties.** Readiness is weighted 50% on how the runner says they feel, 35% on physiological data and 15% on watch stress. GO is 70 or above, MODIFY is 45 to 69 (75% of the distance, easy effort), and RECOVER is below 45.
- **The easy ceiling is personal.** It's the lower of 70% of max heart rate and 65% of heart-rate reserve, never 220 minus age.
- **Race pace uses Riegel's formula** from a recent race. For triathlons it adds an open-water factor to the swim, adjusts bike speed by the runner's longest ride, and applies an off-the-bike fatigue factor to the run.
- **Every number carries a confidence label** of High, Medium or Low, based on how much data supports it.

Methods and sources are listed in [`references/calibration.md`](skills/mind-body-run-coach/references/calibration.md).

## Result

As a blind test, I gave it only my pre-race data and asked for a marathon forecast. It predicted 3:47 to 3:54. I ran 3:49:49.

## What broke, and what I changed

- **People flipped the rating scales.** Asking runners to rate "stress" or "soreness" from 1 to 7 led some of them to answer as if 7 meant worst. I renamed every question after the good thing (Calm, Energy, Legs), so a higher number always means better. The coach also catches answers where the words contradict the number, and corrects them with 8 minus x.
- **The 7-day HRV average misled the coach after a bad week.** Alcohol, illness or travel could drag the baseline down. The coach now asks each runner for their normal HRV and uses that first.
- **Strava's API policy.** Strava won't approve apps that pass athlete data to AI tools for wider use. The sync script is for connecting your own account only. Other runners use Claude's Strava connector, or send an export or a screenshot.
- **Messy exports.** Runkeeper durations get damaged when the file is opened in a spreadsheet, Strava dates are in UTC, and apps left running produce fake "runs". The cleaning step rebuilds durations from distance and speed, converts times to local, and drops outliers.

## Repo layout

```
.claude-plugin/plugin.json
skills/mind-body-run-coach/
  SKILL.md                 coaching instructions for Claude
  scripts/coach.py         the coaching engine (all math)
  scripts/strava_sync.py   personal Strava sync (your own account only)
  references/              check-in wording, calibration methods, exports, safety
  assets/fonts/            fonts for the HTML cards (SIL Open Font License)
```

No runner data is in this repo. Each runner's data lives in a local folder outside it.

## Website

The 3D scrollytelling site at pain-locker.vercel.app is built with Next.js and Three.js. Its source will be added here soon.

## Not medical advice

The coach adjusts training. It doesn't diagnose. Sharp or worsening pain, chest symptoms, fainting and fever mean stop and see a professional.
