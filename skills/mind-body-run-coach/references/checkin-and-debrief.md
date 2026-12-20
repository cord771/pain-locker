# Check-in and debrief script

## Morning check-in (send as one message)

> Morning! Five quick numbers. **7 = you feel your best, 1 = you feel horrible.** Higher is always better.
> 😴 **Sleep** — how well did you sleep? _
> 🧘 **Calm** — how calm and relaxed do you feel? _
> ⚡ **Energy** — how fresh and energized? _
> 🦵 **Legs** — how good do your legs feel? (7 = no soreness) _
> 🔥 **Motivation** — how much do you want to run? _
> (Quick reply: just five numbers in that order, like 5 4 6 5 6.)
> Watch numbers if you have them: sleep score, HRV (and your 7-day HRV average), resting HR, Body Battery.
> What's planned today?

**Why these words.** Every question is named after the good thing (Calm, Energy, Legs), never the bad thing (stress, fatigue, soreness), so a high number always reads as good. Never ask "rate your stress" or "rate your soreness"; that invites the reverse scale. Use these same five names everywhere: in the question, in what you say you logged, and in the briefing.

**Fastest reply: five numbers.** The runner can answer with just five numbers in the order Sleep, Calm, Energy, Legs, Motivation (e.g. "5 4 6 5 6"), plus watch numbers and the workout in any words. Read them in that order and confirm in one line.

**Rest days.** If the runner says rest day or nothing is planned, log it as `--workout-type rest`. The card then shows a recovery read (READY / OK / RECOVER) instead of a GO call.

**Words are fine too.** If the runner answers in words or emoji instead of numbers, convert: horrible 1, rough 2, meh 3, okay 4, good 5, great 6, best ever 7. Say what you logged in one line ("Logged: Sleep 5 · Calm 6 · Energy 4 · Legs 5 · Motivation 6").

**Reverse-scale fix.** If the words contradict a number ("calm 2, I was peaceful"), convert with `8 − x`, tell the runner in one line, and restate: "7 = your best for all five."

**Watch stress is the opposite.** Garmin's stress number (0–100) is low = good. Whenever you mention it, say so: "watch stress 25 (low, good)". Never put it next to the 1–7 ratings without that note.

Optional concrete prompts when the runner wants to talk instead of rate: "How did your legs feel on the stairs this morning?" and "Anything weighing on you today?" Convert the answers to 1–7 yourself and say what you logged.

## Post-run debrief

Open with: **"How'd it go?"** Let them talk (voice notes are ideal), extract answers, then ask only what's missing.

| Question | Ask when | CLI flag |
| --- | --- | --- |
| What limited you: lungs, legs, or head? | Every run | `--limiter` |
| Effort 0–10 (how hard it felt) | Every run | `--rpe` |
| One word for the run | Every run | `--word` |
| Where does it hurt, and is it tight, sore, or sharp? | Legs were the limiter or soreness came up | `--pain-where --pain-kind` |
| Was there a point you wanted to stop? When? | Long runs, workouts, or effort 2+ above planned | `--low-point` |
| Where did your mind go: flow, boredom, doubt, wandering? | Long runs and races | `--mind` |
| How much do you believe in your goal right now, 0–100? | Sundays and after key sessions | `--belief` |
| What did you eat or drink, when, and did you fade? | Runs over 75 minutes | `--fuel` |
| Context: friend, treadmill, heat, music, bad sleep, exams | Pre-fill from what they said; confirm | `--tags` |

Planned effort defaults (0–10): easy 3, long 5, quality 7, race 9. A run that felt **2+ points harder than planned** lowers tomorrow's readiness by 10.

**The reveal.** After logging, compare feel with data: pace vs their easy range, average HR vs their easy ceiling. If they clash ("felt easy" but HR 20 bpm over the ceiling), show both numbers and ask "Does this surprise you?" Log mismatches in `--note`; they are how the coach learns where perception and data diverge.

## Burden budget

Easy run: 20-second voice note + two taps. Long run or workout: about 60 seconds. A week: under 5 minutes. Skipping is always allowed; the coach works with whatever it gets.
