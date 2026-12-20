# How the coach calibrates a runner

All rules live in `SETTINGS` at the top of `scripts/coach.py`. The calibration window is the 90 days before the as-of date (default: the last activity).

## Cleaning

- Keep runs for pace rules; other sessions count as cross-training.
- Reclassify a "walk" over 10 miles with average HR ≥ 130 as a run.
- Merge same-day run recordings restarted within 30 minutes.
- Exclude runs under 0.2 mi, with no time, faster than 60% of the runner's median pace, or slower than 2.5× it (an app left running).
- Rebuild Runkeeper durations damaged by spreadsheet software from distance ÷ speed.
- Strava dates are UTC; convert to local time (`--tz`).

## Personal numbers

| Number | Method | Confidence |
| --- | --- | --- |
| Easy heart-rate ceiling | Lower of 70% max HR and 65% heart-rate reserve (resting HR + 0.65 × (max − resting)). About 95% of runners are below their first lactate threshold (LT1) under these. | Needs a real max HR: highest reliable reading in 12 months, or runner-reported |
| Easy pace (Method A) | 25th–75th percentile pace of 30–90 minute runs at or under the ceiling | High with 8+ such runs |
| Easy pace (fallback) | 62.5th–87.5th percentile of non-long runs (the middle of the slowest half) | Medium with 8+ runs, else Low |
| Race pace | Riegel: T2 = T1 × (D2/D1)^1.06 from a race in the last 6 months between 5K and marathon; otherwise estimated from the best 45+ minute effort | High / Medium |
| Consistency | Weeks with a run and weeks with the key run, last 52 weeks | — |
| Stress sensitivity | Heart-rate cost (avg HR ÷ mph) on steady runs (pace within 15% of median) during or up to 2 days after a life event, vs normal runs, converted to bpm at median speed. < 3 bpm low, 3–7 moderate, > 7 high | Needs 3+ runs in each group |
| Habit: easy days too hard | More than half of 30–90 minute runs averaged above the ceiling | — |

## Daily readiness

Mental score = mean of the five 1–7 ratings mapped to 0–100. Physiological score = HRV vs 7-day baseline (40 pts), resting HR vs baseline (30), sleep score (30), scaled to what is present. Stress score = 100 − watch stress. Readiness = 50% mental, 35% physiological, 15% stress (re-weighted to what's present), minus 10 if yesterday felt 2+ points harder than planned. GO ≥ 70 (as planned), MODIFY 45–69 (75% distance, easy effort), RECOVER < 45 (40% or rest). Race days are never modified.

## Triathlon forecast

Swim: recent pool pace per 100 yd × 1.08–1.25 (open water, sighting, easy start). Bike: median ride mph over 90 days, adjusted by how the longest ride compares with race distance (≥ 75%: −2%/+5%; 50–75%: −8%/0%; < 50%: −12%/−3%). Run: Riegel from the best effort or race, × an off-the-bike fatigue factor of 1.05–1.16 that grows when the bike is under-trained. Transitions 8–10 minutes (70.3).

## Sources

- LT1 and the 70% HRmax / 65% HR-reserve ceilings: John Davis, Running Writings, "A runner's guide to LT1" (2025).
- Easy effort 4–6/10 and the talk test: Zoë Rom, UltraSignup Trailhead (2026).
- Riegel, P. S. (1981), "Athletic records and human endurance," American Scientist.
- Self-report measures track training load more sensitively than objective ones: Saw, Main & Gastin (2016), British Journal of Sports Medicine.
- Session RPE: Foster et al. (2001). Hooper wellness index: Hooper & Mackinnon (1995).
