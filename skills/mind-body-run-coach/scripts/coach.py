#!/usr/bin/env python3
"""Mind-body running coach engine.

One runner = one folder (--dir). Files the engine keeps there:
  activities.csv  normalized sessions (from Garmin / Strava / Runkeeper exports)
  health.csv      daily health: hrv, rhr, sleep_score, sleep_hrs, stress, body_battery, readiness
  events.csv      life events: start,end,event,type   (illness, stress, travel...)
  profile.json    goal + calibrated personal numbers
  log.jsonl       every check-in, briefing and debrief

Subcommands: ingest, profile, calibrate, plan, match, today, checkin, debrief, card, recap, forecast, status
Plan file: plan.csv (date, week, phase, sport, type, name, miles, minutes, target, status, actual)
Run `python coach.py <cmd> -h` for options. Output is JSON on stdout (card writes HTML).
"""
import argparse, json, io, os, re, sys, zipfile, datetime as dt, math, html, warnings
warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd

# ------------------------------------------------------------------ settings
SETTINGS = {
    "window_days": 90, "wide_days": 365, "min_n": 8,
    "easy_min": 30, "easy_max": 90, "long_min": 90, "effort_min": 45,
    "hrmax_pct": 0.70, "hrr_pct": 0.65, "floor_pct": 0.60, "too_hard": 0.50,
    "min_dist": 0.2, "fast_ratio": 0.60, "slow_ratio": 2.5,
    "riegel": 1.06, "race_recent_days": 183, "riegel_min": 3.1, "riegel_max": 26.2,
    "post_days": 2, "steady_band": 0.15, "recov_tol": 3, "sens_low": 3, "sens_high": 7,
    "key_tol": 0.99,
    # readiness: perception first
    "w_mental": 0.50, "w_physio": 0.35, "w_stress": 0.15,
    "go": 70, "modify": 45, "m_go": 1.0, "m_modify": 0.75, "m_recover": 0.40,
    "hrv_full": 0.95, "hrv_part": 0.85, "rhr_full": 2, "rhr_part": 5, "sleep_full": 80, "sleep_part": 65,
    "gap_trigger": 2, "gap_penalty": 10, "cut": 0.90,
}
RATING_KEYS = ["sleep", "stress", "fatigue", "soreness", "motivation"]  # stored keys; 1 = feel horrible ... 7 = feel your best
# What the runner sees and types. Every name is the GOOD thing, so higher always reads as better.
RATING_LABELS = {"sleep": "sleep", "stress": "calm", "fatigue": "energy", "soreness": "legs", "motivation": "motivation"}


def out(obj):
    print(json.dumps(obj, indent=2, default=str))


def rpath(d, name):
    return os.path.join(d, name)


def load_json(p, default):
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    return default


def save_json(p, obj):
    with open(p, "w") as f:
        json.dump(obj, f, indent=2, default=str)


def fmt_pace(minutes_per_mile):
    if minutes_per_mile is None or (isinstance(minutes_per_mile, float) and math.isnan(minutes_per_mile)):
        return None
    s = int(round(minutes_per_mile * 60))
    return f"{s // 60}:{s % 60:02d}"


def fmt_dur(minutes):
    if minutes is None:
        return None
    s = int(round(minutes * 60))
    return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def parse_dur(s):
    """'1:02:36' -> minutes; '58:07' -> minutes; '3:49:49' -> minutes."""
    if s is None:
        return None
    s = str(s).strip()
    if s in ("", "--", "nan", "None"):
        return None
    try:
        parts = [float(x) for x in s.split(":")]
    except ValueError:
        return None
    if len(parts) == 3:
        return parts[0] * 60 + parts[1] + parts[2] / 60
    if len(parts) == 2:
        return parts[0] + parts[1] / 60
    return parts[0]


def num(x):
    try:
        v = float(str(x).replace(",", "").replace("'", "").strip())
        return None if math.isnan(v) else v
    except (ValueError, TypeError):
        return None


def load_activities(d):
    p = rpath(d, "activities.csv")
    if not os.path.exists(p):
        return pd.DataFrame(columns=["date", "start", "type", "setting", "session", "dist_mi", "moving_min",
                                     "avg_hr", "max_hr", "elev_ft", "note", "source"])
    a = pd.read_csv(p, parse_dates=["date", "start"])
    return a


def load_health(d):
    p = rpath(d, "health.csv")
    if not os.path.exists(p):
        return pd.DataFrame(columns=["date", "hrv", "rhr", "sleep_score", "sleep_hrs", "stress", "body_battery", "readiness"])
    return pd.read_csv(p, parse_dates=["date"])


def load_log(d):
    p = rpath(d, "log.jsonl")
    rows = []
    if os.path.exists(p):
        with open(p) as f:
            rows = [json.loads(line) for line in f if line.strip()]
    return rows


def append_log(d, rec):
    with open(rpath(d, "log.jsonl"), "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")


# ------------------------------------------------------------------ ingest
TYPE_MAP = {
    "running": "Run", "run": "Run", "treadmill running": "Run", "trail running": "Run", "track running": "Run",
    "virtual run": "Run", "walking": "Walk", "walk": "Walk", "hiking": "Hike", "hike": "Hike",
    "cycling": "Ride", "ride": "Ride", "indoor cycling": "Ride", "virtual ride": "Ride", "spinning": "Ride",
    "road biking": "Ride", "mountain biking": "Ride", "e-bike ride": "Ride",
    "swimming": "Swim", "swim": "Swim", "pool swim": "Swim", "open water swimming": "Swim",
    "weight training": "Strength", "strength training": "Strength", "strength": "Strength",
}


def norm_type(t):
    return TYPE_MAP.get(str(t).strip().lower(), "Other")


def ingest_garmin(df, units):
    rows = []
    to_mi = 1.0 if units == "mi" else 0.621371
    for _, r in df.iterrows():
        typ = norm_type(r.get("Activity Type"))
        dist = num(r.get("Distance"))
        if dist is not None:
            dist = dist * to_mi
        if str(r.get("Activity Type")).lower() == "pool swim" and dist is not None:
            dist = num(r.get("Distance")) / (1760.0 if units == "mi" else 1609.344)  # yards or meters
        mins = parse_dur(r.get("Time")) or parse_dur(r.get("Moving Time"))
        rows.append(dict(start=pd.to_datetime(r["Date"]), type=typ,
                         setting="Treadmill" if "treadmill" in str(r.get("Activity Type")).lower() else "",
                         session=str(r.get("Title") or ""), dist_mi=dist, moving_min=mins,
                         avg_hr=num(r.get("Avg HR")), max_hr=num(r.get("Max HR")),
                         elev_ft=num(r.get("Total Ascent")), note="", source="garmin"))
    return rows


def ingest_strava(df, tz):
    df = df.loc[:, ~df.columns.duplicated()]
    rows = []
    starts = pd.to_datetime(df["Activity Date"], format="mixed")
    if tz:
        starts = starts.dt.tz_localize("UTC").dt.tz_convert(tz).dt.tz_localize(None)
    meters_col = "Distance.1" if "Distance.1" in df.columns else None
    for (_, r), st in zip(df.iterrows(), starts):
        typ = norm_type(r.get("Activity Type"))
        if meters_col:
            dist = (num(r.get(meters_col)) or 0) / 1609.344
        else:
            dist = (num(r.get("Distance")) or 0) * 0.621371
        mv = num(r.get("Moving Time")) or num(r.get("Elapsed Time"))
        elev_m = num(r.get("Elevation Gain"))
        rows.append(dict(start=st, type=typ, setting="", session=str(r.get("Activity Name") or ""),
                         dist_mi=round(dist, 3), moving_min=None if mv is None else mv / 60,
                         avg_hr=num(r.get("Average Heart Rate")), max_hr=num(r.get("Max Heart Rate")),
                         elev_ft=None if elev_m is None else elev_m * 3.28084, note="", source="strava"))
    return rows


def ingest_runkeeper(df):
    rows = []
    for _, r in df.iterrows():
        typ = norm_type(r.get("Type"))
        dist = num(r.get("Distance (mi)"))
        if dist is None and "Distance (km)" in df.columns:
            dist = (num(r.get("Distance (km)")) or 0) * 0.621371
        mph = num(r.get("Average Speed (mph)"))
        dur = str(r.get("Duration"))
        parts = dur.split(":")
        damaged = len(parts) == 3 and parts[2] == "00" and parts[0].isdigit() and int(parts[0]) >= 10
        note = ""
        if mph and dist:
            mins = dist / mph * 60
            if damaged:
                note = "Duration rebuilt from distance and speed"
        else:
            mins = None if damaged else parse_dur(dur)
        rows.append(dict(start=pd.to_datetime(r["Date"], format="mixed"), type=typ, setting="", session="",
                         dist_mi=dist, moving_min=mins, avg_hr=num(r.get("Average Heart Rate (bpm)")), max_hr=None,
                         elev_ft=num(r.get("Climb (ft)")), note=note, source="runkeeper"))
    return rows


def ingest_health_xlsx(path):
    x = pd.ExcelFile(path)
    dh = pd.read_excel(x, "Daily Health")
    h = pd.DataFrame({"date": pd.to_datetime(dh["Date"]).dt.normalize()})
    h["rhr"] = dh.get("Resting HR")
    h["stress"] = dh.get("Avg Stress")
    h["body_battery"] = dh.get("Body Battery At Wake")
    if "Sleep" in x.sheet_names:
        s = pd.read_excel(x, "Sleep")[["Date", "Sleep Score", "Total Sleep (hrs)"]]
        s.columns = ["date", "sleep_score", "sleep_hrs"]
        s["date"] = pd.to_datetime(s["date"]).dt.normalize()
        h = h.merge(s, on="date", how="left")
    if "HRV" in x.sheet_names:
        v = pd.read_excel(x, "HRV")[["Date", "Overnight Avg (ms)"]]
        v.columns = ["date", "hrv"]
        v["date"] = pd.to_datetime(v["date"]).dt.normalize()
        h = h.merge(v, on="date", how="left")
    if "Training Readiness" in x.sheet_names:
        t = pd.read_excel(x, "Training Readiness")
        t = t[t["Context"] == "AFTER_WAKEUP_RESET"].groupby("Date")["Score"].first().reset_index()
        t.columns = ["date", "readiness"]
        t["date"] = pd.to_datetime(t["date"]).dt.normalize()
        h = h.merge(t, on="date", how="left")
    return h


def clean(a):
    """Apply spec cleaning rules; returns cleaned frame with notes."""
    a = a.sort_values("start").reset_index(drop=True)
    a["note"] = a["note"].fillna("")
    # reclassify long 'walks' with running heart rate
    m = (a["type"] == "Walk") & (a["dist_mi"].fillna(0) > 10) & (a["avg_hr"].fillna(0) >= 130)
    a.loc[m, "type"] = "Run"
    a.loc[m, "note"] = "Reclassified: saved as a walk"
    # merge same-day run recordings restarted within 30 min
    keep = []
    for rec in a.to_dict("records"):
        if keep:
            b = keep[-1]
            if (rec["type"] == b["type"] == "Run" and rec["start"].date() == b["start"].date()
                    and b["moving_min"] and rec["moving_min"]):
                gap = (rec["start"] - (b["start"] + pd.Timedelta(minutes=b["moving_min"]))).total_seconds() / 60
                if gap <= 30:
                    tot = b["moving_min"] + rec["moving_min"]
                    hrs = [(x["avg_hr"], x["moving_min"]) for x in (b, rec) if x["avg_hr"] == x["avg_hr"] and x["avg_hr"]]
                    b["avg_hr"] = round(sum(h * m_ for h, m_ in hrs) / sum(m_ for _, m_ in hrs)) if hrs else b["avg_hr"]
                    b["max_hr"] = np.nanmax([b["max_hr"] or np.nan, rec["max_hr"] or np.nan])
                    b["dist_mi"] = (b["dist_mi"] or 0) + (rec["dist_mi"] or 0)
                    b["moving_min"] = tot
                    b["session"] = max([b["session"], rec["session"]], key=lambda s: len(str(s)))
                    b["note"] = "Merged 2 recordings (watch restart)"
                    continue
        keep.append(rec)
    a = pd.DataFrame(keep)
    a["date"] = pd.to_datetime(a["start"]).dt.normalize()
    return a


def cmd_ingest(args):
    os.makedirs(args.dir, exist_ok=True)
    new, health_frames, report = [], [], []
    for path in args.files:
        low = path.lower()
        if low.endswith(".zip"):
            with zipfile.ZipFile(path) as z:
                name = next((n for n in z.namelist() if n.endswith("activities.csv")), None)
                if not name:
                    report.append({"file": path, "status": "no activities.csv in zip"}); continue
                df = pd.read_csv(io.BytesIO(z.read(name)))
            rows = ingest_strava(df, args.tz); src = "strava (zip: activities.csv only)"
        elif low.endswith(".json"):  # activity list from the Strava connector or Strava API
            with open(path) as f:
                data = json.load(f)
            acts = data.get("activities", data) if isinstance(data, dict) else data
            rows = []
            for x in acts:
                st = x.get("start_date_local") or x.get("start_date") or x.get("date")
                dist_m = x.get("distance")
                rows.append(dict(start=pd.to_datetime(str(st).replace("Z", "")), type=norm_type(x.get("sport_type") or x.get("type")),
                                 setting="Treadmill" if x.get("trainer") else "", session=x.get("name") or "",
                                 dist_mi=None if dist_m is None else round(float(dist_m) / 1609.344, 3),
                                 moving_min=None if x.get("moving_time") is None else float(x["moving_time"]) / 60,
                                 avg_hr=x.get("average_heartrate"), max_hr=x.get("max_heartrate"),
                                 elev_ft=None if x.get("total_elevation_gain") is None else float(x["total_elevation_gain"]) * 3.28084,
                                 note="", source="strava-connector"))
            src = "strava connector json"
        elif low.endswith((".xlsx", ".xls")):
            health_frames.append(ingest_health_xlsx(path)); report.append({"file": path, "status": "daily health"}); continue
        else:
            df = pd.read_csv(path)
            cols = set(df.columns)
            if {"Activity Type", "Date", "Distance"} <= cols and "Avg HR" in cols:
                rows = ingest_garmin(df, args.units); src = "garmin activities"
            elif "Activity Date" in cols:
                rows = ingest_strava(df, args.tz); src = "strava activities"
            elif {"Type", "Date"} <= cols and ("Distance (mi)" in cols or "Distance (km)" in cols):
                rows = ingest_runkeeper(df); src = "runkeeper"
            elif {"date", "hrv"} <= cols or {"date", "rhr"} <= cols:
                h = df.copy(); h["date"] = pd.to_datetime(h["date"]).dt.normalize()
                health_frames.append(h); report.append({"file": path, "status": "daily health"}); continue
            else:
                report.append({"file": path, "status": "unrecognized columns", "columns": list(df.columns)[:15]}); continue
        new += rows
        report.append({"file": path, "status": src, "rows": len(rows)})
    file_exports = [r for r in report if r.get("status") and r["status"] not in ("strava connector json",) and "rows" in r]
    if file_exports or health_frames:
        pp = rpath(args.dir, "profile.json"); prof = load_json(pp, {})
        prof["last_export"] = str(dt.date.today())
        prof["export_source"] = (file_exports[0]["status"] if file_exports else prof.get("export_source") or "daily health")
        save_json(pp, prof)
    if new:
        old = load_activities(args.dir)
        a = pd.concat([old, pd.DataFrame(new)], ignore_index=True) if len(old) else pd.DataFrame(new)
        a["start"] = pd.to_datetime(a["start"])
        a = a.drop_duplicates(subset=["start", "type"], keep="last")
        a = clean(a)
        a.to_csv(rpath(args.dir, "activities.csv"), index=False)
        report.append({"activities_total": len(a), "runs": int((a["type"] == "Run").sum()),
                       "first": str(a["date"].min().date()), "last": str(a["date"].max().date()),
                       "merged": int(a["note"].str.startswith("Merged").sum()),
                       "reclassified": int(a["note"].str.startswith("Reclassified").sum())})
    if health_frames:
        h = pd.concat([load_health(args.dir)] + health_frames, ignore_index=True)
        h = h.drop_duplicates(subset=["date"], keep="last").sort_values("date")
        h.to_csv(rpath(args.dir, "health.csv"), index=False)
        report.append({"health_days": len(h)})
    out(report)


# ------------------------------------------------------------------ calibrate
def run_table(a, asof, S):
    r = a[a["type"] == "Run"].copy()
    r = r[(r["dist_mi"].fillna(0) >= S["min_dist"]) & (r["moving_min"].fillna(0) > 0)]
    r["pace"] = r["moving_min"] / r["dist_mi"]
    med_all = r["pace"].median()
    bad = (r["pace"] < med_all * S["fast_ratio"]) | (r["pace"] > med_all * S["slow_ratio"])
    excluded = int(bad.sum())
    r = r[~bad]
    r = r[r["date"] <= asof]
    win = r[r["date"] > asof - pd.Timedelta(days=S["window_days"])]
    return r, win, excluded


def cmd_profile(args):
    """Create or update the runner's goal + setup fields."""
    p = rpath(args.dir, "profile.json")
    prof = load_json(p, {})
    for k in ["name", "goal_type", "goal", "race_name", "race_date", "race_time", "target_time", "event",
              "watch", "asof"]:
        v = getattr(args, k)
        if v is not None:
            prof[k] = v
    for k in ["race_dist", "max_hr", "rest_hr", "key_run_mi", "hrv_normal"]:
        v = getattr(args, k)
        if v is not None:
            prof[k] = v
    os.makedirs(args.dir, exist_ok=True)
    save_json(p, prof)
    out(prof)


def cmd_calibrate(args):
    S = SETTINGS
    prof = load_json(rpath(args.dir, "profile.json"), {})
    a = load_activities(args.dir)
    if a.empty:
        out({"error": "no activities yet: run ingest first"}); return
    health = load_health(args.dir)
    asof = pd.Timestamp(prof.get("asof") or a["date"].max()).normalize()
    runs, win, excluded = run_table(a, asof, S)
    res = {"asof": str(asof.date()), "data_starts": str(a["date"].min().date()),
           "runs_total": int(len(runs)), "runs_in_window": int(len(win)), "excluded_runs": excluded,
           "miles_in_window": round(float(win["dist_mi"].sum()), 1)}
    # data level
    hr_runs = win[win["avg_hr"].notna() & win["moving_min"].between(S["easy_min"], S["easy_max"])]
    has_health = not health.empty and health["date"].between(asof - pd.Timedelta(days=S["window_days"]), asof).any()
    res["data_level"] = 3 if has_health else (2 if len(hr_runs) >= S["min_n"] else 1)
    # max / resting HR
    recent = a[(a["date"] <= asof) & (a["date"] > asof - pd.Timedelta(days=S["wide_days"]))]
    mx_data = recent["max_hr"].max() if recent["max_hr"].notna().any() else None
    mx = prof.get("max_hr") or mx_data
    rest = prof.get("rest_hr")
    if rest is None and has_health and health["rhr"].notna().any():
        rest = float(health[health["date"] <= asof].tail(7)["rhr"].mean())
    res.update(max_hr=None if mx is None else int(mx),
               max_hr_source="runner-reported" if prof.get("max_hr") else ("highest reading in data (12 months)" if mx_data else "none"),
               rest_hr=None if rest is None else round(rest))
    # Method B ceiling
    ceil = None
    if mx:
        c70 = round(S["hrmax_pct"] * mx)
        chrr = round(rest + S["hrr_pct"] * (mx - rest)) if rest else None
        ceil = min(c70, chrr) if chrr else c70
        res["easy_floor"] = round(S["floor_pct"] * mx)
    res["easy_ceiling"] = ceil
    # Method A pace or fallback
    candA = hr_runs[hr_runs["avg_hr"] <= ceil] if ceil else hr_runs.iloc[0:0]
    pool = win[win["moving_min"] < S["long_min"]]
    if len(candA) >= S["min_n"]:
        lo, hi = candA["pace"].quantile(0.25), candA["pace"].quantile(0.75)
        method, conf = "Method A: runs under the heart-rate ceiling", "High"
    elif len(pool):
        lo, hi = pool["pace"].quantile(0.625), pool["pace"].quantile(0.875)
        method = "Fallback: slowest half of non-long runs"
        conf = "Medium" if len(pool) >= S["min_n"] else "Low"
    else:
        lo = hi = None; method, conf = "Not enough runs", "Low"
    res["easy_pace"] = {"fast": fmt_pace(lo), "slow": fmt_pace(hi), "fast_min": lo, "slow_min": hi,
                        "method": method, "confidence": conf, "method_a_candidates": int(len(candA))}
    if ceil and len(hr_runs):
        share = float((hr_runs["avg_hr"] > ceil).mean())
        res["share_above_ceiling"] = round(share, 2)
        res["avg_hr_30_90"] = round(float(hr_runs["avg_hr"].mean()))
    # race pace
    rp = None
    if prof.get("race_date") and prof.get("race_dist") and prof.get("race_time"):
        age = (asof - pd.Timestamp(prof["race_date"])).days
        rd = float(prof["race_dist"]); rt = parse_dur(prof["race_time"])
        if age <= S["race_recent_days"] and S["riegel_min"] <= rd <= S["riegel_max"]:
            mar = rt * (26.2 / rd) ** S["riegel"]
            rp = {"marathon_pace": fmt_pace(mar / 26.2), "marathon_pace_min": mar / 26.2,
                  "half_pace": fmt_pace(rt * (13.1 / rd) ** S["riegel"] / 13.1),
                  "source": f"{prof.get('race_name', 'race')} ({rd} mi in {prof['race_time']})", "confidence": "High"}
    sustained = win[win["moving_min"] >= S["effort_min"]]
    if len(sustained):
        best = sustained.loc[sustained["pace"].idxmin()]
        res["best_sustained_effort"] = {"date": str(best["date"].date()), "dist_mi": round(best["dist_mi"], 2),
                                        "pace": fmt_pace(best["pace"]), "minutes": round(best["moving_min"], 1)}
        if rp is None:
            mar = best["moving_min"] * (26.2 / best["dist_mi"]) ** S["riegel"]
            rp = {"marathon_pace": fmt_pace(mar / 26.2), "marathon_pace_min": mar / 26.2,
                  "half_pace": fmt_pace(best["moving_min"] * (13.1 / best["dist_mi"]) ** S["riegel"] / 13.1),
                  "source": "best 45+ min effort in window (estimate)", "confidence": "Medium"}
    res["race_pace"] = rp
    # consistency (last 52 weeks)
    wk0 = asof - pd.Timedelta(days=asof.weekday()) - pd.Timedelta(weeks=51)
    last52 = runs[runs["date"] >= wk0].copy()
    last52["wk"] = last52["date"] - pd.to_timedelta(last52["date"].dt.weekday, unit="D")
    res["weeks_with_run_of_52"] = int(last52["wk"].nunique())
    res["avg_miles_per_week"] = round(float(last52["dist_mi"].sum()) / 52, 1)
    if prof.get("key_run_mi"):
        k = last52[last52["dist_mi"] >= float(prof["key_run_mi"]) * S["key_tol"]]
        res["weeks_with_key_run_of_52"] = int(k["wk"].nunique())
    res["longest_run_mi"] = round(float(runs["dist_mi"].max()), 1) if len(runs) else None
    rides = a[(a["type"] == "Ride") & (a["date"] <= asof) & (a["dist_mi"].fillna(0) > 0)]
    if len(rides):
        rides = rides.assign(mph=rides["dist_mi"] / (rides["moving_min"] / 60))
        res["longest_ride_mi"] = round(float(rides["dist_mi"].max()), 1)
        res["ride_mph_median_90d"] = round(float(rides[rides["date"] > asof - pd.Timedelta(days=90)]["mph"].median()), 1) if (rides["date"] > asof - pd.Timedelta(days=90)).any() else None
    swims = a[(a["type"] == "Swim") & (a["date"] <= asof) & (a["dist_mi"].fillna(0) > 0)]
    if len(swims):
        p100 = swims["moving_min"] / (swims["dist_mi"] * 1760) * 100
        res["swim_pace_per_100yd_60d"] = fmt_pace(float(p100[swims["date"] > asof - pd.Timedelta(days=60)].median())) if (swims["date"] > asof - pd.Timedelta(days=60)).any() else None
    dow = win["date"].dt.day_name().value_counts(normalize=True).round(2).to_dict()
    res["weekly_rhythm"] = dow
    # stress sensitivity from life events
    ev_p = rpath(args.dir, "events.csv")
    sens = {"status": "Not calibrated: log life events or daily check-ins"}
    if os.path.exists(ev_p) and len(win):
        ev = pd.read_csv(ev_p, parse_dates=["start", "end"])
        med = win["pace"].median(); mph = 60 / med
        steady = hr_runs[(hr_runs["pace"] / med - 1).abs() <= S["steady_band"]].copy()
        steady["cost"] = steady["avg_hr"] / (steady["dist_mi"] / (steady["moving_min"] / 60))
        def post(d):
            return any((d >= e.start) and (d <= e.end + pd.Timedelta(days=S["post_days"])) for e in ev.itertuples())
        steady["post"] = steady["date"].apply(post)
        n_post, n_norm = int(steady["post"].sum()), int((~steady["post"]).sum())
        if n_post >= 3 and n_norm >= 3:
            rise = (steady[steady["post"]]["cost"].median() - steady[~steady["post"]]["cost"].median()) * mph
            lvl = "Low" if rise < S["sens_low"] else ("Moderate" if rise <= S["sens_high"] else "High")
            sens = {"bpm_rise": round(float(rise), 1), "level": lvl, "post_event_runs": n_post,
                    "confidence": "High" if n_post >= S["min_n"] else "Medium"}
    res["stress_sensitivity"] = sens
    # habits
    habits = []
    if res.get("share_above_ceiling") is not None and res["share_above_ceiling"] > S["too_hard"]:
        habits.append(f"Easy days likely run too hard: {int(res['share_above_ceiling'] * 100)}% of normal-length runs above {ceil} bpm")
    if res["easy_pace"]["method_a_candidates"] < S["min_n"] and ceil:
        habits.append("Too few truly easy runs for a heart-rate-based easy pace yet")
    res["habits"] = habits
    prof["calibration"] = res
    prof["calibrated_on"] = str(dt.date.today())
    save_json(rpath(args.dir, "profile.json"), prof)
    out(res)


# ------------------------------------------------------------------ readiness / check-in
def mental_score(r):
    vals = [r[k] for k in RATING_KEYS if r.get(k) is not None]
    return None if not vals else round((np.mean(vals) - 1) / 6 * 100)


def physio_score(today, health, log, date):
    """HRV vs 7-day baseline (40), RHR vs baseline (30), sleep score (30); uses what is present."""
    S = SETTINGS
    hist = health[(health["date"] < date) & (health["date"] >= date - pd.Timedelta(days=7))] if not health.empty else health
    # add check-in history values as a fallback baseline
    prior = [x for x in log if x.get("kind") == "checkin" and x.get("date") < str(date.date())][-7:]
    def base(col, key):
        vals = list(hist[col].dropna()) if (not hist.empty and col in hist) else []
        vals += [x[key] for x in prior if x.get(key) is not None]
        return np.mean(vals) if len(vals) >= 3 else None
    pts, possible, notes = 0, 0, []
    hrv, rhr, sl = today.get("hrv"), today.get("rhr"), today.get("sleep_score")
    hb, rb = base("hrv", "hrv"), base("rhr", "rhr")
    if today.get("hrv_baseline"):  # the watch's own 7-day average wins over our estimate
        hb = today["hrv_baseline"]
    if hrv is not None and hb:
        possible += 40
        pts += 40 if hrv >= hb * S["hrv_full"] else (20 if hrv >= hb * S["hrv_part"] else 0)
        if hrv < hb * S["hrv_part"]:
            notes.append(f"HRV {hrv:.0f} ms vs your {hb:.0f} baseline")
    if rhr is not None and rb:
        possible += 30
        pts += 30 if rhr <= rb + S["rhr_full"] else (15 if rhr <= rb + S["rhr_part"] else 0)
        if rhr > rb + S["rhr_part"]:
            notes.append(f"resting HR {rhr:.0f} vs your {rb:.0f} baseline")
    if sl is not None:
        possible += 30
        pts += 30 if sl >= S["sleep_full"] else (15 if sl >= S["sleep_part"] else 0)
        if sl < S["sleep_part"]:
            notes.append(f"sleep score {sl:.0f}")
    return (None if possible == 0 else round(pts / possible * 100)), notes


def targets(prof, wtype, miles, call):
    c = prof.get("calibration", {})
    ep = c.get("easy_pace", {})
    ceil = c.get("easy_ceiling")
    t = {"type": wtype, "planned_mi": miles}
    mult = {"GO": SETTINGS["m_go"], "MODIFY": SETTINGS["m_modify"], "RECOVER": SETTINGS["m_recover"]}.get(call, 1)
    if wtype == "race":
        t.update(miles=miles, effort="Race: execute the race plan")
        rp = c.get("race_pace") or {}
        if rp:
            t["pace"] = rp.get("half_pace") if miles and miles <= 13.2 else rp.get("marathon_pace")
        return t
    if wtype in ("rest", "cross"):
        t.update(miles=0, effort="Rest day: recover, sleep well and fuel well" if wtype == "rest" else "Easy cross-training only"); return t
    easy = {"pace": f"{ep.get('fast')}–{ep.get('slow')} /mi" if ep.get("fast") else None,
            "hr_cap": f"under {ceil} bpm" if ceil else None}
    if call == "GO":
        t.update(miles=miles, effort="As planned" if wtype != "easy" else "Easy, conversational")
        if wtype == "easy": t.update(easy)
    elif call == "MODIFY":
        t.update(miles=round((miles or 0) * mult, 1), effort="Easy effort instead of the planned intensity" if wtype == "quality" else "Shorter, easy effort", **easy)
    else:
        t.update(miles=round((miles or 0) * mult, 1), effort="Rest, or very easy movement only", **easy)
    return t


def cmd_checkin(args):
    S = SETTINGS
    prof = load_json(rpath(args.dir, "profile.json"), {})
    health = load_health(args.dir)
    log = load_log(args.dir)
    date = pd.Timestamp(args.date or dt.date.today()).normalize()
    r = {k: getattr(args, k) for k in RATING_KEYS}
    today = {"hrv": args.hrv, "rhr": args.rhr, "sleep_score": args.sleep_score, "stress_watch": args.watch_stress,
             "body_battery": args.body_battery,
             # baseline order: what the runner says is normal for them, then today's input, then our 7-day estimate
             "hrv_baseline": prof.get("hrv_normal") or args.hrv_baseline}
    if not health.empty:
        row = health[health["date"] == date]
        if len(row):
            row = row.iloc[0]
            for k, col in [("hrv", "hrv"), ("rhr", "rhr"), ("sleep_score", "sleep_score"), ("stress_watch", "stress"), ("body_battery", "body_battery")]:
                if today[k] is None and col in row and pd.notna(row[col]):
                    today[k] = float(row[col])
    ms = mental_score(r)
    ps, pnotes = physio_score(today, health, log, date)
    ss = None if today["stress_watch"] is None else 100 - today["stress_watch"]
    parts = [(ms, S["w_mental"]), (ps, S["w_physio"]), (ss, S["w_stress"])]
    parts = [(v, w) for v, w in parts if v is not None]
    ready = None if not parts else round(sum(v * w for v, w in parts) / sum(w for _, w in parts))
    # yesterday's effort-gap penalty
    penalty = 0
    y = [x for x in log if x.get("kind") == "debrief" and x.get("date") == str((date - pd.Timedelta(days=1)).date())]
    if y and y[-1].get("effort_gap") is not None and y[-1]["effort_gap"] >= S["gap_trigger"]:
        penalty = S["gap_penalty"]
    if ready is not None:
        ready = max(0, ready - penalty)
    call = None if ready is None else ("GO" if ready >= S["go"] else ("MODIFY" if ready >= S["modify"] else "RECOVER"))
    wtype, wmi, wname, wmin = args.workout_type, args.workout_mi, args.workout_name, None
    if wtype is None:  # pull today's session from the training plan
        prow = plan_rows_for(args.dir, date)
        if prow is not None:
            wmi = None if pd.isna(prow["miles"]) else float(prow["miles"])
            wname = wname or prow["name"]
            wmin = None if pd.isna(prow.get("minutes")) else float(prow["minutes"])
            wtype = prow["type"] if prow["sport"] == "run" else "cross"
        else:
            wtype = "easy"
    if wtype == "easy" and not wmi and not wmin:  # nothing planned and no distance given: it's a rest day
        wtype = "rest"
    if wtype == "race":
        call = "RACE"
    tg = targets(prof, wtype, wmi, call)
    if wmin:
        tg["minutes"] = wmin if call in ("GO", "RACE") else round(wmin * {"MODIFY": S["m_modify"], "RECOVER": S["m_recover"]}.get(call, 1))
    # reason line: biggest drivers, in plain words
    reasons = []
    low = [k for k in RATING_KEYS if r.get(k) is not None and r[k] <= 3]
    if low:
        reasons.append("you rated " + ", ".join(f"{RATING_LABELS[k]} {r[k]:g}/7" for k in low) + " (7 = your best)")
    reasons += pnotes
    if penalty:
        reasons.append("yesterday felt harder than planned")
    gap = None if (ps is None or ms is None) else ps - ms
    if gap is not None and gap >= 30:
        reasons.append(f"your watch looks ready ({ps}) but you don't feel it ({ms}), so feel wins")
    elif gap is not None and gap <= -30:
        reasons.append(f"you feel good ({ms}) but your body numbers lag ({ps})")
    if not reasons:
        reasons.append("body and mind both look ready" if call == "GO" else "a mixed picture today")
    rec = {"kind": "checkin", "date": str(date.date()), **r, **today, "mental": ms, "physio": ps, "stress_score": ss,
           "penalty": penalty, "readiness": ready, "call": call, "body_mind_gap": gap,
           "workout": {"name": wname, **tg}, "reason": "; ".join(reasons), "note": args.note}
    append_log(args.dir, rec)
    out(rec)


# ------------------------------------------------------------------ debrief
def cmd_debrief(args):
    log = load_log(args.dir)
    date = str(pd.Timestamp(args.date or dt.date.today()).date())
    planned = args.planned_rpe
    if planned is None:
        ci = [x for x in log if x.get("kind") == "checkin" and x.get("date") == date]
        wt = ci[-1]["workout"]["type"] if ci else None
        planned = {"easy": 3, "quality": 7, "long": 5, "race": 9, "cross": 3, "rest": 1}.get(wt)
    gap = None if (args.rpe is None or planned is None) else args.rpe - planned
    flags = []
    if args.pain_kind == "sharp":
        flags.append("Sharp pain reported: skip hard training on it and get it checked if it persists or worsens")
    if args.dizzy:
        flags.append("Dizziness or near-fainting: stop, rehydrate, and see a professional if it repeats")
    rec = {"kind": "debrief", "date": date, "sport": args.sport, "mi": args.mi, "minutes": args.minutes,
           "avg_hr": args.avg_hr, "rpe": args.rpe, "planned_rpe": planned, "effort_gap": gap,
           "limiter": args.limiter, "mind": args.mind, "pain_where": args.pain_where, "pain_kind": args.pain_kind,
           "low_point": args.low_point, "belief": args.belief, "fuel": args.fuel, "tags": args.tags,
           "word": args.word, "note": args.note, "flags": flags}
    tomorrow = []
    if gap is not None and gap >= SETTINGS["gap_trigger"]:
        tomorrow.append(f"Felt {gap:g} points harder than planned: tomorrow's readiness is reduced by {SETTINGS['gap_penalty']}")
    if args.limiter == "legs":
        tomorrow.append("Legs were the limiter: favor an easy or rest day and check soreness in the morning")
    if args.limiter == "head":
        tomorrow.append("Head was the limiter: pick a route, partner or music that you enjoy for the next easy run")
    rec["tomorrow"] = tomorrow
    # a run reported in the debrief (screenshot or words) becomes part of the runner's history
    # unless a synced or exported activity already covers it
    if args.mi and args.minutes:
        a = load_activities(args.dir)
        typ = norm_type(args.sport)
        day = pd.Timestamp(date)
        have = len(a) and ((a["date"] == day) & (a["type"] == typ)).any()
        if not have:
            row = dict(start=day + pd.Timedelta(hours=7), type=typ, setting="", session=args.word or "", dist_mi=args.mi,
                       moving_min=args.minutes, avg_hr=args.avg_hr, max_hr=args.max_hr, elev_ft=None,
                       note="Logged from debrief", source="debrief")
            a = pd.concat([a, pd.DataFrame([row])], ignore_index=True) if len(a) else pd.DataFrame([row])
            a["start"] = pd.to_datetime(a["start"])
            clean(a).to_csv(rpath(args.dir, "activities.csv"), index=False)
            rec["added_to_history"] = True
        rec["plan_updates"] = match_plan(args.dir)
    append_log(args.dir, rec)
    out(rec)


# ------------------------------------------------------------------ briefing card
# ------------------------------------------------------------------ card design system
CARD_FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
              '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@500;600;700'
              '&family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500;600&display=swap">')
CARD_CSS = """
:root{--bg:#F3F4F1;--bib:#FBFBF9;--onk:#FFFFFF;--card:#FFFFFF;--ink:#15181D;--mut:#667085;--line:#DCE0E4;--soft:#EEF0F2;--acc:#1F6F8B;
--go:#1E8E5A;--mod:#C77A12;--rec:#C2412D;--race:#1F6F8B;--z1:#F6E3DF;--z2:#F7EBD8;--z3:#DDEFE5;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0F1216;--bib:#1B2027;--onk:#0F1216;--card:#171B21;--ink:#E9EDF1;--mut:#8B95A3;--line:#262C34;--soft:#1E232A;
--acc:#5BB3CF;--go:#4CC38A;--mod:#F0A93B;--rec:#F07A62;--race:#5BB3CF;--z1:#3A2522;--z2:#3A2F1E;--z3:#1D3328;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#0F1216;--bib:#1B2027;--onk:#0F1216;--card:#171B21;--ink:#E9EDF1;--mut:#8B95A3;--line:#262C34;--soft:#1E232A;
--acc:#5BB3CF;--go:#4CC38A;--mod:#F0A93B;--rec:#F07A62;--race:#5BB3CF;--z1:#3A2522;--z2:#3A2F1E;--z3:#1D3328;color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 "IBM Plex Sans",-apple-system,"Segoe UI",Roboto,sans-serif;
display:flex;justify-content:center;padding-block:24px;padding-inline:16px;-webkit-font-smoothing:antialiased}
.c{width:100%;max-width:400px;background:var(--card);border:1px solid var(--line);border-radius:6px;overflow:hidden}
.sec{padding:18px 22px;border-top:1px solid var(--line)} .sec:first-child{border-top:0}
.lab{font:600 11px/1 "IBM Plex Sans",sans-serif;letter-spacing:.12em;text-transform:uppercase;color:var(--mut)}
.num{font-family:"Barlow Condensed","Arial Narrow",sans-serif;font-weight:600;letter-spacing:.01em;line-height:.9}
.mono{font-family:"IBM Plex Mono",ui-monospace,Menlo,monospace;font-variant-numeric:tabular-nums}
.head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.who{font-weight:600;font-size:15px;margin-top:6px}
.call{font:700 13px/1 "Barlow Condensed","Arial Narrow",sans-serif;letter-spacing:.14em;padding:7px 10px 6px;border-radius:2px;color:var(--onk);background:var(--k)}
.pulse{display:block;width:100%;height:22px;margin-top:14px}
.pulse path{fill:none;stroke:var(--k);stroke-width:1.5;stroke-linejoin:round;stroke-linecap:round}
.dist{display:flex;align-items:baseline;gap:8px;margin-top:10px}
.dist .num{font-size:64px} .dist .u{font:600 20px/1 "Barlow Condensed",sans-serif;letter-spacing:.08em;color:var(--mut)}
.wname{font-weight:600;font-size:16px;margin-top:2px} .eff{color:var(--mut);font-size:14px}
table.sp{width:100%;border-collapse:collapse;margin-top:14px}
table.sp td{padding:9px 0;border-top:1px solid var(--line);font-size:14px} table.sp td:first-child{width:64px}
table.sp td:last-child{text-align:right;font-size:15px}
.rd{display:flex;align-items:flex-end;justify-content:space-between;gap:12px}
.rd .num{font-size:48px} .rd .of{font:500 13px "IBM Plex Mono",monospace;color:var(--mut)}
.gauge{position:relative;margin:14px 0 4px;height:10px;display:grid;grid-template-columns:45fr 25fr 30fr;gap:2px}
.gauge span{display:block;height:100%} .gauge .a{background:var(--z1)} .gauge .b{background:var(--z2)} .gauge .g{background:var(--z3)}
.gauge .on.a{background:var(--rec)} .gauge .on.b{background:var(--mod)} .gauge .on.g{background:var(--go)}
.mk{position:absolute;top:-5px;width:2px;height:20px;background:var(--ink);transform:translateX(-1px)}
.zl{display:grid;grid-template-columns:45fr 25fr 30fr;gap:2px;font:600 10px/1 "IBM Plex Sans",sans-serif;letter-spacing:.1em;color:var(--mut);margin-top:6px}
.zl span:nth-child(2),.zl span:nth-child(3){border-left:1px solid var(--line);padding-left:5px}
.mb{display:grid;grid-template-columns:48px 1fr 32px;align-items:center;gap:12px;margin-top:12px;font-size:13px}
.mb .tr{height:4px;background:var(--soft)} .mb .tr i{display:block;height:100%;background:var(--ink)}
.mb .v{text-align:right}
.why{font-size:14px;line-height:1.55;margin:8px 0 0;text-wrap:pretty}
.clh{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
.clh .mono{font-size:12px;color:var(--mut)}
ul.ck{list-style:none;padding:0;margin:10px 0 0}
ul.ck li{display:grid;grid-template-columns:18px 1fr;gap:12px;align-items:start;padding:8px 0;border-top:1px solid var(--line);font-size:14px}
ul.ck li:first-child{border-top:0}
ul.ck .bx{width:16px;height:16px;margin-top:2px;border:1.5px solid var(--mut);border-radius:2px;display:grid;place-items:center}
ul.ck li.y .bx{background:var(--ink);border-color:var(--ink)} ul.ck li.y .bx:after{content:"";width:8px;height:4px;border:solid var(--card);border-width:0 0 2px 2px;transform:translateY(-1px) rotate(-45deg)}
ul.ck li.y .t{color:var(--mut)}
.note{margin-top:12px;padding-top:10px;border-top:1px dashed var(--line);font-size:13px;color:var(--mut)}
.note b{color:var(--mod);font-weight:600}
.foot{display:flex;justify-content:space-between;padding:10px 22px;background:var(--soft);font:500 11px/1.2 "IBM Plex Mono",monospace;color:var(--mut);letter-spacing:.04em}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:0;margin-top:14px;border-top:1px solid var(--line)}
.stats div{padding:12px 0 0;border-left:1px solid var(--line);padding-left:10px} .stats div:first-child{border-left:0;padding-left:0}
.stats .num{font-size:34px;display:block} .stats .lab{font-size:10px;margin-top:4px;display:block}
ol.fx{margin:10px 0 0;padding:0;list-style:none;counter-reset:f}
ol.fx li{counter-increment:f;display:grid;grid-template-columns:22px 1fr;gap:10px;padding:8px 0;border-top:1px solid var(--line);font-size:14px}
ol.fx li:first-child{border-top:0}
ol.fx li:before{content:counter(f,decimal-leading-zero);font:500 12px/1.9 "IBM Plex Mono",monospace;color:var(--acc)}
table.nx{width:100%;border-collapse:collapse;margin-top:10px;font-size:14px}
table.nx td{padding:7px 0;border-top:1px solid var(--line)} table.nx tr:first-child td{border-top:0}
table.nx td:first-child{width:48px;color:var(--mut)} table.nx td:last-child{text-align:right}
.bib{position:relative;background:var(--bib);border:1px solid var(--line);border-radius:4px;overflow:hidden}
.bib .strip{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:9px 30px;background:var(--k);color:var(--onk);
font:700 14px/1 "Barlow Condensed","Arial Narrow",sans-serif;letter-spacing:.16em;text-transform:uppercase}
.bib .strip b{font-weight:700;padding:3px 7px 2px;border:1.5px solid currentColor;border-radius:2px}
.bib .face{position:relative;padding:14px 30px 16px;text-align:center}
.bib .pin{position:absolute;width:9px;height:9px;border-radius:50%;background:var(--bg);box-shadow:inset 0 0 0 1.5px var(--line)}
.bib .pin.tl{left:10px;top:10px}.bib .pin.tr{right:10px;top:10px}.bib .pin.bl{left:10px;bottom:10px}.bib .pin.br{right:10px;bottom:10px}
.bib .big{font:700 104px/.86 "Barlow Condensed","Arial Narrow",sans-serif;letter-spacing:-.01em;font-variant-numeric:tabular-nums;color:var(--ink)}
.bib .big small{font-size:30px;letter-spacing:.06em;margin-left:4px;color:var(--mut)}
.bib .nm{font:700 22px/1 "Barlow Condensed","Arial Narrow",sans-serif;letter-spacing:.2em;text-transform:uppercase;margin-top:8px}
.bib .wk{font-size:14px;color:var(--mut);margin-top:6px}
.bib .tab{display:flex;justify-content:space-between;gap:10px;padding:9px 30px 10px;border-top:1.5px dashed var(--line);
font:500 11px/1.2 "IBM Plex Mono",monospace;letter-spacing:.06em;color:var(--mut);text-transform:uppercase;white-space:nowrap}
@media (max-width:380px){.bib .big{font-size:84px}.bib .strip,.bib .face,.bib .tab{padding-inline:22px}}
@media (max-width:380px){.sec{padding:16px 16px}.dist .num{font-size:54px}.stats .num{font-size:28px}}
"""
CALL_VAR = {"GO": "var(--go)", "MODIFY": "var(--mod)", "RECOVER": "var(--rec)", "RACE": "var(--race)"}
PULSE = ('<svg class="pulse" viewBox="0 0 356 22" preserveAspectRatio="none" aria-hidden="true">'
         '<path d="M0 13 H120 L128 13 L133 4 L139 20 L145 1 L151 16 L156 13 H240 L246 13 L250 8 L255 16 L259 13 H356"/></svg>')


def card_fonts():
    """Embed the bundled fonts so cards look right offline; fall back to Google Fonts."""
    import base64
    fd = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "fonts")
    faces = [("Barlow Condensed", 600, "barlow-condensed-latin-600"), ("Barlow Condensed", 700, "barlow-condensed-latin-700"),
             ("IBM Plex Sans", 400, "ibm-plex-sans-latin-400"), ("IBM Plex Sans", 600, "ibm-plex-sans-latin-600"),
             ("IBM Plex Mono", 500, "ibm-plex-mono-latin-500")]
    css = ""
    for fam, wt, fn in faces:
        fp = os.path.join(fd, fn + "-normal.woff2")
        if not os.path.exists(fp):
            return CARD_FONTS
        b = base64.b64encode(open(fp, "rb").read()).decode()
        css += f"@font-face{{font-family:'{fam}';font-weight:{wt};font-style:normal;font-display:swap;src:url(data:font/woff2;base64,{b}) format('woff2')}}"
    return f"<style>{css}</style>"


def card_page(title, body, accent="var(--acc)"):
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)}</title>{card_fonts()}<style>{CARD_CSS}</style></head>'
            f'<body style="--k:{accent}"><main class="c">{body}</main></body></html>')



def cmd_card(args):
    log = load_log(args.dir)
    prof = load_json(rpath(args.dir, "profile.json"), {})
    date = str(pd.Timestamp(args.date or dt.date.today()).date())
    ci = [x for x in log if x.get("kind") == "checkin" and x.get("date") == date]
    if not ci:
        out({"error": f"no check-in for {date}: run checkin first"}); return
    c = ci[-1]; w = c["workout"]
    call = c.get("call") or "CHECK-IN"
    k = CALL_VAR.get(call, "var(--mut)")
    ready = c.get("readiness")
    e = html.escape
    miles = w.get("miles")
    if miles:
        big, unit, wname = f"{miles:g}", "MI", (w.get("name") or w.get("type", "")).strip() or "Run"
    elif w.get("minutes"):
        big, unit, wname = f"{w['minutes']:g}", "MIN", (w.get("name") or w.get("type", "")).strip()
    else:
        big, unit, wname = "Rest", "", (w.get("name") or "").strip() or "Recovery day"
    eff = w.get("effort", "")
    rest_day = not miles and not w.get("minutes")
    tab_r = "As planned" if call in ("GO", "RACE") else "Adjusted by coach"
    badge = call
    if rest_day:  # a rest day is never "GO": show how recovered the runner is instead
        badge = {"GO": "READY", "MODIFY": "OK", "RECOVER": "RECOVER"}.get(call, call)
        tab_r = f"Readiness {ready}" if ready is not None else "Recovery read"
    if w.get("planned_mi") and miles is not None and miles != w.get("planned_mi"):
        tab_r = f"Planned {w['planned_mi']:g} mi"
    rows = "".join(f'<tr><td class="lab">{lab}</td><td class="mono">{e(v)}</td></tr>'
                   for lab, v in [("Pace", w.get("pace")), ("Heart", w.get("hr_cap"))] if v)
    split = f'<table class="sp">{rows}</table>' if rows else ""
    zone = None if ready is None else ("a" if ready < SETTINGS["modify"] else ("b" if ready < SETTINGS["go"] else "g"))
    seg = "".join(f'<span class="{z}{" on" if z == zone else ""}"></span>' for z in ("a", "b", "g"))
    mk = f'<i class="mk" style="left:{max(0, min(100, ready))}%"></i>' if ready is not None else ""
    def mb(label, v):
        return (f'<div class="mb"><span class="lab">{label}</span><span class="tr"><i style="width:{v or 0}%"></i></span>'
                f'<span class="v mono">{"—" if v is None else v}</span></div>')
    mind, body = c.get("mental"), c.get("physio")
    cl = checklist(args.dir, date)
    items = "".join(f'<li class="{"y" if i["done"] else "n"}"><span class="bx"></span><span class="t">{e(i["item"])}</span></li>'
                    for i in cl["items"])
    meta = []
    if cl["streak_days"] >= 2:
        meta.append(f'Day {cl["streak_days"]} streak')
    wk = cl.get("week_sessions")
    if wk:
        meta.append(f'Week {wk["done"]}/{wk["planned"]}')
    exp = cl["monthly_export"]
    exp_t = ("<b>Monthly export due.</b> Reply “ready” when you’re at a computer." if exp.get("status") == "due" else
             (f"Monthly export in {EXPORT_DUE - exp['days_since']} days." if exp.get("status") == "soon" else ""))
    when = pd.Timestamp(date)
    reason = (c.get("reason") or "").strip()
    reason = reason[:1].upper() + reason[1:] + ("" if reason.endswith(".") else ".") if reason else ""
    body_html = f"""
<section class="sec">
 <div class="bib">
  <div class="strip"><span>{'Rest day' if rest_day else 'Morning briefing'}</span><b>{e(badge)}</b></div>
  <div class="face"><i class="pin tl"></i><i class="pin tr"></i><i class="pin bl"></i><i class="pin br"></i>
   <div class="big">{e(big)}{f'<small>{unit}</small>' if unit else ''}</div>
   <div class="nm">{e(prof.get('name', 'Runner'))}</div>
   <div class="wk">{e(wname)}</div></div>
  <div class="tab"><span>{when:%a %d %b}</span><span>{e(tab_r)}</span></div>
 </div>
 <p class="eff" style="margin:14px 0 0">{e(eff)}</p>
 {split}
</section>
<section class="sec">
 <div class="rd"><div><div class="lab">Readiness</div></div><div><span class="num">{'—' if ready is None else ready}</span><span class="of"> /100</span></div></div>
 <div class="gauge">{seg}{mk}</div>
 <div class="zl"><span>RECOVER</span><span>MODIFY 45</span><span>GO 70</span></div>
 {mb('Mind', mind)}{mb('Body', body)}
 <p class="why">{e(reason)}</p>
</section>
<section class="sec">
 <div class="clh"><span class="lab">Today · {cl['done']} of {cl['total']}</span><span class="mono">{e(' · '.join(meta))}</span></div>
 <ul class="ck">{items}</ul>
 {f'<div class="note">{exp_t}</div>' if exp_t else ''}
</section>
<div class="foot"><span>MIND 50 · BODY 35 · WATCH 15</span><span>{when:%Y-%m-%d}</span></div>"""
    page = card_page(f"Briefing {when:%d %b}", body_html, k)
    path = args.out or rpath(args.dir, f"briefing_{date}.html")
    with open(path, "w") as f:
        f.write(page)
    out({"card": path})


# ------------------------------------------------------------------ forecast
EVENTS = {"5k": ("run", 3.107), "10k": ("run", 6.214), "half": ("run", 13.109), "marathon": ("run", 26.219),
          "70.3": ("tri", (2112, 56, 13.1)), "140.6": ("tri", (4224, 112, 26.2))}


def cmd_forecast(args):
    S = SETTINGS
    prof = load_json(rpath(args.dir, "profile.json"), {})
    c = prof.get("calibration")
    if not c:
        out({"error": "calibrate first"}); return
    kind, spec = EVENTS[args.event]
    best = c.get("best_sustained_effort")
    rp = c.get("race_pace") or {}
    def run_time(dist, fatigue=(1.0, 1.0)):
        if prof.get("race_dist") and prof.get("race_time") and rp.get("confidence") == "High":
            base = parse_dur(prof["race_time"]) * (dist / float(prof["race_dist"])) ** S["riegel"]
        elif best:
            base = best["minutes"] * (dist / best["dist_mi"]) ** S["riegel"]
        else:
            return None
        return base * fatigue[0], base * fatigue[1]
    res = {"event": args.event, "made_on": str(dt.date.today())}
    if kind == "run":
        lo, hi = run_time(spec)
        res.update(finish_range=[fmt_dur(lo), fmt_dur(hi * 1.03)], pace_range=[fmt_pace(lo / spec), fmt_pace(hi * 1.03 / spec)])
        out(res); return
    yd, bike_mi, run_mi = spec
    # swim
    sp = args.swim_pace or c.get("swim_pace_per_100yd_60d")
    sw = parse_dur(sp) if sp else None
    swim = None if sw is None else (sw * yd / 100 * 1.08, sw * yd / 100 * 1.25)  # open water, sighting, easy start
    # bike
    mph = args.bike_mph or c.get("ride_mph_median_90d")
    longest = c.get("longest_ride_mi") or 0
    ratio = longest / bike_mi if bike_mi else 1
    undertrained = ratio < 0.75
    # (slow mph factor, fast mph factor, run fatigue low, run fatigue high) by longest-ride readiness
    tier = (0.98, 1.05, 1.05, 1.09) if ratio >= 0.75 else ((0.92, 1.00, 1.06, 1.13) if ratio >= 0.5 else (0.88, 0.97, 1.08, 1.16))
    bike = None if not mph else (bike_mi / (mph * tier[1]) * 60, bike_mi / (mph * tier[0]) * 60)
    fat = (tier[2], tier[3])
    run = run_time(run_mi, fat)
    trans = (8, 10) if args.event == "70.3" else (10, 15)
    legs = [swim, trans, bike, run]
    if any(x is None for x in legs):
        res["error"] = "missing leg data: pass --swim-pace and/or --bike-mph"
    else:
        lo = sum(x[0] for x in legs); hi = sum(x[1] for x in legs)
        res.update(finish_range=[fmt_dur(lo), fmt_dur(hi)], mid=fmt_dur((lo + hi) / 2),
                   swim=[fmt_dur(swim[0]), fmt_dur(swim[1])], transitions_min=list(trans),
                   bike=[fmt_dur(bike[0]), fmt_dur(bike[1])], bike_mph_used=mph,
                   run=[fmt_dur(run[0]), fmt_dur(run[1])], run_pace=[fmt_pace(run[0] / run_mi), fmt_pace(run[1] / run_mi)])
        if prof.get("target_time"):
            tgt = parse_dur(prof["target_time"])
            res["target"] = prof["target_time"]
            res["target_outlook"] = "likely" if hi <= tgt else ("coin flip" if lo <= tgt else "unlikely")
    flags = []
    if undertrained:
        flags.append(f"Longest ride {longest} mi vs {bike_mi} mi race: ride the first half easy and fuel on a clock")
    mx = c.get("max_hr")
    if mx:
        flags.append(f"Run off the bike under ~{round(mx * 0.82)} bpm for the first half, then build")
    res["flags"] = flags
    out(res)



# ------------------------------------------------------------------ training plan
EVENT_PLAN = {  # peak weekly run miles floor, long-run cap, taper weeks, race miles
    "5k": (20, 8, 1, 3.1), "10k": (25, 10, 1, 6.2), "half": (30, 12, 2, 13.1), "marathon": (40, 20, 3, 26.2),
    "70.3": (22, 11, 2, 13.1), "140.6": (32, 16, 3, 26.2)}
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
LAYOUT = {3: {1: "q1", 3: "easy", 5: "long"}, 4: {1: "q1", 3: "easy", 5: "long", 6: "easy"},
          5: {1: "q1", 2: "easy", 3: "q2", 5: "long", 6: "easy"}, 6: {0: "easy", 1: "q1", 2: "easy", 3: "q2", 5: "long", 6: "easy"}}


def paces_from(prof):
    c = prof.get("calibration", {})
    rp = (c.get("race_pace") or {}).get("marathon_pace_min")
    ep = c.get("easy_pace", {})
    P = {"easy": f"{ep.get('fast')}–{ep.get('slow')}/mi" if ep.get("fast") else "conversational",
         "ceil": c.get("easy_ceiling")}
    if rp:
        M = rp * 26.2
        for k, d in (("I", 3.107), ("T10", 6.214), ("HM", 13.109)):
            P[k] = M * (d / 26.2) ** SETTINGS["riegel"] / d
        P["T"] = (P["T10"] + P["HM"]) / 2
        P["MP"] = rp
    return P


def session(kind, phase, miles, P, event):
    easy_t = f"{P['easy']}" + (f", HR under {P['ceil']}" if P.get("ceil") else "")
    fp = lambda k: fmt_pace(P[k]) + "/mi" if k in P else "by effort"
    if kind == "easy":
        return "easy", "Easy run", easy_t
    if kind == "long":
        if phase == "Peak" and event in ("half", "marathon") and "MP" in P:
            return "long", "Long run with race-pace finish", f"easy, last third @ {fp('HM' if event == 'half' else 'MP')}"
        return "long", "Long run", easy_t
    if phase == "Base":
        return "easy", "Easy + 6×20 s strides", easy_t
    if kind == "q1":
        return ("quality", "Intervals: 5×1 km, 2 min jog", f"@ {fp('I')}") if phase == "Build" else ("quality", "Cruise intervals: 3×1.5 mi, 2 min jog", f"@ {fp('T')}")
    if phase == "Build":
        return "quality", "Tempo: 20 min steady", f"@ {fp('T')}"
    return "quality", "Race-pace run", f"middle miles @ {fp('HM' if event in ('half', '70.3', '5k', '10k') else 'MP')}"


def cmd_plan(args):
    prof = load_json(rpath(args.dir, "profile.json"), {})
    if "calibration" not in prof:
        out({"error": "calibrate first"}); return
    a = load_activities(args.dir)
    start = pd.Timestamp(args.start or dt.date.today()).normalize()
    start = start - pd.Timedelta(days=start.weekday())  # Monday
    r4 = a[(a["type"] == "Run") & (a["date"] > a["date"].max() - pd.Timedelta(days=28))]
    current = float(r4["dist_mi"].sum()) / 4 if len(r4) else 10.0
    P = paces_from(prof)
    event = prof.get("event") or ("consistency" if prof.get("goal_type") == "consistency" else "half")
    rows = []
    days = args.days_per_week
    if event == "consistency":
        weeks = args.weeks or 8
        key = float(prof.get("key_run_mi") or round(max(current * 0.3, 4)))
        for w in range(weeks):
            wk_mi = round(current * (0.85 if (w + 1) % 4 == 0 else 1.0), 1)
            lay = LAYOUT[max(3, min(6, days))]
            rest_mi = max(wk_mi - key, 0); n_other = len(lay) - 1
            for di, kind in lay.items():
                d = start + pd.Timedelta(weeks=w, days=di)
                if kind == "long":
                    rows.append((d, w + 1, "Steady", "run", "long", "Key run", key, None, P["easy"]))
                elif kind == "q1" and w % 2 == 1:
                    rows.append((d, w + 1, "Steady", "run", "quality", "Steady 20 min in the middle", round(rest_mi / n_other, 1), None, "comfortably hard, 6/10"))
                else:
                    rows.append((d, w + 1, "Steady", "run", "easy", "Easy run", round(rest_mi / n_other, 1), None, P["easy"]))
    else:
        peak_floor, long_cap, taper, race_mi = EVENT_PLAN[event]
        race_date = pd.Timestamp(prof.get("race_date") or args.race_date).normalize()
        weeks = max(1, int(np.ceil(((race_date - start).days + 1) / 7)))
        peak = max(peak_floor, current * 1.4) if not args.peak_mi else args.peak_mi
        startmi = min(peak * 0.55, max(current * 1.25, current + 6, 8))
        tri = event in ("70.3", "140.6")
        prev, max_hit, warn = None, 0, None
        for w in range(weeks):
            left = weeks - w  # 1 = race week
            if left <= taper:
                frac = [0.35, 0.6, 0.75][left - 1]; phase = "Taper" if left > 1 else "Race week"
                wk_mi = (max_hit or peak) * frac
            else:
                build_weeks = max(1, weeks - taper)
                wk_mi = startmi + (peak - startmi) * (w / max(1, build_weeks - 1))
                if prev is not None:
                    wk_mi = min(wk_mi, prev * 1.12 + 1)  # cap the weekly increase
                prev = wk_mi
                max_hit = max(max_hit, wk_mi)
                if (w + 1) % 4 == 0:
                    wk_mi *= 0.8
                phase = "Base" if w < build_weeks * 0.3 else ("Build" if w < build_weeks * 0.7 else "Peak")
            lay = LAYOUT[max(3, min(6, days))]
            long_mi = min(long_cap, 0.3 * wk_mi) if phase != "Race week" else 0
            others = [k for k in lay.values() if k != "long"]
            share = {"q1": 1.0, "q2": 1.1, "easy": 0.9}
            tot = sum(share[k] for k in others)
            for di, kind in lay.items():
                d = start + pd.Timedelta(weeks=w, days=di)
                if d > race_date:
                    continue
                if phase == "Race week" and d == race_date:
                    rows.append((d, w + 1, phase, "run", "race", prof.get("race_name") or "Race", race_mi, None, "race plan"))
                    continue
                if phase == "Race week" and d > race_date - pd.Timedelta(days=2):
                    rows.append((d, w + 1, phase, "run", "easy", "Shakeout: 15–20 min + 4 strides", 2, None, P["easy"])) if d == race_date - pd.Timedelta(days=1) else None
                    continue
                mi = long_mi if kind == "long" else (wk_mi - long_mi) * share[kind] / tot
                if phase == "Race week" and kind == "q1":
                    typ, name, tgt = "easy", "Easy + 3×2 min at race effort", P["easy"] + " between efforts"
                else:
                    typ, name, tgt = session("easy" if phase == "Race week" and kind != "long" else kind, phase, mi, P, event)
                if phase == "Race week" and kind == "long":
                    continue
                rows.append((d, w + 1, phase, "run", typ, name, round(mi, 1), None, tgt))
            if tri:  # swim and bike sessions by time
                bike_long = [60, 75, 90, 105, 120, 150, 165, 180][min(w, 7)] if phase not in ("Taper", "Race week") else (90 if phase == "Taper" else 30)
                for di, sport, name, mins in ((0, "swim", "Swim: technique + steady sets", 45), (2, "bike", "Bike: steady endurance", 60),
                                              (4, "swim", "Swim: race-pace sets", 40), (5, "bike", "Long ride + 10 min brick run", bike_long)):
                    d = start + pd.Timedelta(weeks=w, days=di)
                    if d >= race_date - pd.Timedelta(days=1):
                        continue
                    if phase == "Race week":
                        mins = round(mins * 0.4)
                    rows.append((d, w + 1, phase, sport, "cross", name, None, mins, "easy-steady, conversational"))
    plan = pd.DataFrame(rows, columns=["date", "week", "phase", "sport", "type", "name", "miles", "minutes", "target"]).sort_values(["date", "sport"])
    plan["status"] = ""; plan["actual"] = ""
    plan.to_csv(rpath(args.dir, "plan.csv"), index=False)
    upd = match_plan(args.dir)
    wk = plan.groupby("week").agg(start=("date", "min"), phase=("phase", "first"), run_mi=("miles", "sum"))
    notes = []
    if event != "consistency" and 'max_hit' in dir() and max_hit and max_hit < peak * 0.9:
        notes.append(f"Short build: peak reaches {max_hit:.0f} mi/week vs a {peak:.0f} mi target. Consider a later race or a finish-focused goal.")
    out({"weeks": int(plan["week"].max()), "sessions": len(plan), "current_weekly_mi": round(current, 1), "notes": notes,
         "by_week": [{"week": int(i), "start": str(r.start.date()), "phase": r.phase, "run_mi": round(r.run_mi, 1)} for i, r in wk.iterrows()],
         "matched": upd, "file": rpath(args.dir, "plan.csv")})


def load_plan(d):
    p = rpath(d, "plan.csv")
    if not os.path.exists(p):
        return None
    return pd.read_csv(p, parse_dates=["date"], keep_default_na=True)


def plan_rows_for(d, date):
    plan = load_plan(d)
    if plan is None:
        return None
    today = plan[plan["date"] == date]
    if not len(today):
        return None
    runs = today[today["sport"] == "run"]
    return (runs if len(runs) else today).iloc[0]


def match_plan(d):
    """Check completed activities against plan.csv: Done / Cut short / Skipped."""
    plan = load_plan(d)
    if plan is None:
        return None
    a = load_activities(d)
    last = a["date"].max() if len(a) else pd.Timestamp(dt.date.today())
    today = pd.Timestamp(dt.date.today()).normalize()
    sport_type = {"run": "Run", "bike": "Ride", "swim": "Swim"}
    counts = {"Done": 0, "Cut short": 0, "Skipped": 0}
    stat, act = [], []
    for r in plan.itertuples():
        same = a[(a["date"] == r.date) & (a["type"] == sport_type.get(r.sport, "Other"))]
        if r.sport == "run":
            got, want, unit = float(same["dist_mi"].sum()), r.miles, "mi"
        else:
            got, want, unit = float(same["moving_min"].sum()), r.minutes, "min"
        if got > 0:
            st_ = "Done" if (pd.isna(want) or got >= want * SETTINGS["cut"]) else "Cut short"
            act.append(f"{got:.1f} {unit}")
        elif r.date < min(today, last + pd.Timedelta(days=1)):
            st_ = "Skipped"; act.append("")
        else:
            st_ = ""; act.append("")
        stat.append(st_)
        if st_:
            counts[st_] += 1
    plan["status"], plan["actual"] = stat, act
    plan.to_csv(rpath(d, "plan.csv"), index=False)
    return counts


# ------------------------------------------------------------------ daily checklist + reminders
EXPORT_SOON, EXPORT_DUE = 25, 30


def checklist(d, date):
    date = pd.Timestamp(date).normalize()
    ds = str(date.date())
    prof = load_json(rpath(d, "profile.json"), {})
    log = load_log(d)
    a = load_activities(d)
    plan = load_plan(d)
    ci = any(x.get("kind") == "checkin" and x.get("date") == ds for x in log)
    db = any(x.get("kind") == "debrief" and x.get("date") == ds for x in log)
    todays = plan[plan["date"] == date] if plan is not None else None
    items = [{"item": "Morning check-in", "done": ci}]
    if todays is not None and len(todays):
        for r in todays.itertuples():
            amt = f"{r.miles:g} mi" if not pd.isna(r.miles) else f"{r.minutes:g} min"
            typ = {"run": "Run", "bike": "Ride", "swim": "Swim"}.get(r.sport, "Other")
            logged = bool(len(a) and ((a["date"] == date) & (a["type"] == typ)).any())
            items.append({"item": f"{r.name} ({amt})", "done": logged})
            items.append({"item": "Log it: screenshot of the summary, or say distance + time", "done": logged})
        items.append({"item": "Quick debrief: how'd it go?", "done": db})
    else:
        items.append({"item": "Rest day (nothing planned)", "done": True})
    # streak: consecutive days with a check-in, counting back from today (or yesterday if today isn't done yet)
    days = {x["date"] for x in log if x.get("kind") == "checkin"}
    cur = date if ds in days else date - pd.Timedelta(days=1)
    streak = 0
    while str(cur.date()) in days:
        streak += 1; cur -= pd.Timedelta(days=1)
    week = None
    if plan is not None:
        wk0 = date - pd.Timedelta(days=date.weekday())
        pw = plan[(plan["date"] >= wk0) & (plan["date"] <= wk0 + pd.Timedelta(days=6))]
        week = {"done": int((pw["status"] == "Done").sum()), "planned": int(len(pw))}
    last = prof.get("last_export")
    exp = {"last_export": last, "source": prof.get("export_source")}
    if last:
        n = (date - pd.Timestamp(last)).days
        exp["days_since"] = n
        exp["status"] = "due" if n >= EXPORT_DUE else ("soon" if n >= EXPORT_SOON else "ok")
    else:
        exp["status"] = "none yet"
    return {"date": ds, "items": items, "done": sum(i["done"] for i in items), "total": len(items),
            "streak_days": streak, "week_sessions": week, "monthly_export": exp}


def cmd_today(args):
    res = checklist(args.dir, args.date or dt.date.today())
    res["text"] = "\n".join(("✅ " if i["done"] else "⬜ ") + i["item"] for i in res["items"])
    e = res["monthly_export"]
    if e["status"] == "due":
        res["reminder"] = f"Monthly export is due ({e['days_since']} days since the last one). Reply 'ready' when you're at a computer and I'll walk you through it."
    elif e["status"] == "soon":
        res["reminder"] = f"Monthly export coming up in {EXPORT_DUE - e['days_since']} days."
    out(res)


# ------------------------------------------------------------------ weekly recap
def cmd_recap(args):
    d = args.dir
    date = pd.Timestamp(args.week_of or dt.date.today()).normalize()
    wk0 = date - pd.Timedelta(days=date.weekday()); wk1 = wk0 + pd.Timedelta(days=6)
    prof = load_json(rpath(d, "profile.json"), {})
    match_plan(d)
    plan = load_plan(d)
    a = load_activities(d)
    log = load_log(d)
    inwk = lambda s: (s >= wk0) & (s <= wk1)
    res = {"week": f"{wk0.date()} to {wk1.date()}"}
    acts = a[inwk(a["date"])] if len(a) else a
    res["run_miles"] = round(float(acts[acts["type"] == "Run"]["dist_mi"].sum()), 1) if len(acts) else 0
    res["sessions_by_sport"] = acts["type"].value_counts().to_dict() if len(acts) else {}
    if plan is not None:
        pw = plan[inwk(plan["date"])]
        res["planned_run_miles"] = round(float(pw[pw["sport"] == "run"]["miles"].sum()), 1)
        res["plan_status"] = pw["status"].replace("", "Upcoming").fillna("Upcoming").value_counts().to_dict()
        nxt = plan[(plan["date"] > wk1) & (plan["date"] <= wk1 + pd.Timedelta(days=7))]
        res["next_week"] = [f"{r.date:%a} {r.name}" + (f" {r.miles:g} mi" if not pd.isna(r.miles) else f" {r.minutes:g} min") for r in nxt.itertuples()]
    ci = [x for x in log if x.get("kind") == "checkin" and wk0.date() <= pd.Timestamp(x["date"]).date() <= wk1.date()]
    db = [x for x in log if x.get("kind") == "debrief" and wk0.date() <= pd.Timestamp(x["date"]).date() <= wk1.date()]
    mean = lambda xs: None if not xs else round(float(np.mean(xs)))
    res["checkins"] = len(ci)
    res["avg_readiness"] = mean([x["readiness"] for x in ci if x.get("readiness") is not None])
    res["avg_mental"] = mean([x["mental"] for x in ci if x.get("mental") is not None])
    res["avg_physio"] = mean([x["physio"] for x in ci if x.get("physio") is not None])
    gaps = [x for x in ci if x.get("body_mind_gap") is not None]
    if gaps:
        g = max(gaps, key=lambda x: abs(x["body_mind_gap"]))
        res["biggest_body_mind_gap"] = {"date": g["date"], "physio": g["physio"], "mental": g["mental"], "gap": g["body_mind_gap"]}
    lim = pd.Series([x.get("limiter") for x in db if x.get("limiter")]).value_counts().to_dict()
    res["debriefs"] = len(db); res["limiters"] = lim
    res["words"] = [x["word"] for x in db if x.get("word")]
    res["flags"] = [f for x in db for f in x.get("flags", [])]
    bel = [x["belief"] for x in db if x.get("belief") is not None]
    res["belief_latest"] = bel[-1] if bel else None
    focus = []
    ps = res.get("plan_status", {})
    if ps.get("Skipped", 0) >= 2:
        focus.append("Two or more sessions skipped: next week drops one easy run so the plan fits the week you actually have")
    if res.get("avg_physio") is not None and res.get("avg_mental") is not None and res["avg_physio"] - res["avg_mental"] >= 20:
        focus.append("Your body looked more ready than you felt: protect sleep and lower stress before adding intensity")
    if res.get("avg_mental") is not None and res["avg_mental"] < 50:
        focus.append("Mind was the limiter this week: keep runs short and enjoyable until check-ins recover")
    if lim.get("legs", 0) >= 2:
        ceil = prof.get("calibration", {}).get("easy_ceiling")
        focus.append("Legs limited 2+ runs: keep easy days truly easy" + (f" (under {ceil} bpm)" if ceil else ""))
    g = res.get("biggest_body_mind_gap")
    if g and abs(g["gap"]) >= 40:
        side = "your watch looked ready but you didn't feel it" if g["gap"] > 0 else "you felt good but your body numbers lagged"
        focus.append(f"{pd.Timestamp(g['date']):%A}: {side} ({abs(g['gap'])} points apart). Worth asking what was going on that day")
    if res["flags"]:
        focus.append("A pain or safety flag was logged: resolve it before any hard session")
    res["focus"] = focus or ["Solid week: keep the same rhythm"]
    # card
    e = html.escape
    dash = lambda v: "—" if v is None else f"{v:g}" if isinstance(v, float) else str(v)
    fx = "".join(f"<li><span>{e(x)}.</span></li>" if not x.endswith(".") else f"<li><span>{e(x)}</span></li>" for x in res["focus"])
    nrows = ""
    for x in res.get("next_week", [])[:7]:
        day, rest = x.split(" ", 1)
        m = re.search(r"\s(\d+(?:\.\d+)?\s(?:mi|min))$", rest)
        name, amt = (rest[:m.start()], m.group(1)) if m else (rest, "")
        nrows += f'<tr><td class="lab">{e(day)}</td><td>{e(name)}</td><td class="mono">{e(amt)}</td></tr>'
    gap = res.get("biggest_body_mind_gap")
    planned = res.get("planned_run_miles")
    ps = res.get("plan_status", {})
    done_n = ps.get("Done", 0); tot = sum(ps.values()) if ps else 0
    gap_html = ""
    if gap:
        gd = pd.Timestamp(gap["date"])
        gap_html = (f'<div class="note">Widest body–mind gap: <span class="mono">{gd:%a %d %b}</span> · body '
                    f'<span class="mono">{gap["physio"]}</span>, mind <span class="mono">{gap["mental"]}</span></div>')
    body_html = f"""
<section class="sec">
 <div class="bib">
  <div class="strip"><span>Weekly recap</span>{f'<b>{done_n}/{tot} done</b>' if tot else ''}</div>
  <div class="face"><i class="pin tl"></i><i class="pin tr"></i><i class="pin bl"></i><i class="pin br"></i>
   <div class="big">{res['run_miles']:g}<small>MI</small></div>
   <div class="nm">{e(prof.get('name', 'Runner'))}</div>
   <div class="wk">{f"of {planned:g} mi planned" if planned else "run miles this week"}</div></div>
  <div class="tab"><span>{wk0:%d %b}–{wk1:%d %b}</span><span>Week {wk0.isocalendar()[1]:02d}</span></div>
 </div>
 <div class="stats">
  <div><span class="num">{dash(res['avg_readiness'])}</span><span class="lab">Readiness</span></div>
  <div><span class="num">{dash(res['avg_mental'])}</span><span class="lab">Mind</span></div>
  <div><span class="num">{dash(res['avg_physio'])}</span><span class="lab">Body</span></div>
  <div><span class="num">{res['checkins']}</span><span class="lab">Check-ins</span></div>
 </div>
 {gap_html}
</section>
<section class="sec"><div class="lab">Focus for next week</div><ol class="fx">{fx}</ol></section>
{f'<section class="sec"><div class="lab">Next week</div><table class="nx">{nrows}</table></section>' if nrows else ''}
<div class="foot"><span>AVERAGES OF DAILY CHECK-INS</span><span>{wk0:%Y}-W{wk0.isocalendar()[1]:02d}</span></div>"""
    page = card_page(f"Recap {wk0:%d %b}", body_html, "var(--acc)")
    path = args.out or rpath(d, f"recap_{wk0.date()}.html")
    with open(path, "w") as f:
        f.write(page)
    res["card"] = path
    out(res)


def cmd_status(args):
    prof = load_json(rpath(args.dir, "profile.json"), {})
    log = load_log(args.dir)
    out({"profile": {k: v for k, v in prof.items() if k != "calibration"}, "calibration": prof.get("calibration"),
         "last_entries": log[-10:]})


# ------------------------------------------------------------------ cli
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("ingest"); s.add_argument("--dir", required=True); s.add_argument("files", nargs="+")
    s.add_argument("--units", default="mi", choices=["mi", "km"], help="Garmin CSV distance units")
    s.add_argument("--tz", default="America/Chicago", help="Strava dates are UTC; convert to this zone")
    s = sub.add_parser("profile"); s.add_argument("--dir", required=True)
    for k in ["name", "goal_type", "goal", "race_name", "race_date", "race_time", "target_time", "event", "watch", "asof"]:
        s.add_argument("--" + k.replace("_", "-"), dest=k)
    for k in ["race_dist", "max_hr", "rest_hr", "key_run_mi", "hrv_normal"]:
        s.add_argument("--" + k.replace("_", "-"), dest=k, type=float)
    s = sub.add_parser("calibrate"); s.add_argument("--dir", required=True)
    s = sub.add_parser("checkin"); s.add_argument("--dir", required=True); s.add_argument("--date")
    for k in RATING_KEYS:
        flags = ["--" + RATING_LABELS[k]] + (["--" + k] if RATING_LABELS[k] != k else [])
        s.add_argument(*flags, dest=k, type=float, help="1 = feel horrible ... 7 = feel your best (higher is always better)")
    for k in ["hrv", "hrv_baseline", "rhr", "sleep_score", "watch_stress", "body_battery"]:
        s.add_argument("--" + k.replace("_", "-"), dest=k, type=float)
    s.add_argument("--workout-type", default=None, choices=["easy", "quality", "long", "race", "rest", "cross"],
                   help="omit to use today's session from plan.csv")
    s.add_argument("--workout-mi", type=float); s.add_argument("--workout-name"); s.add_argument("--note")
    s = sub.add_parser("debrief"); s.add_argument("--dir", required=True); s.add_argument("--date")
    s.add_argument("--sport", default="run"); s.add_argument("--mi", type=float); s.add_argument("--minutes", type=float)
    s.add_argument("--avg-hr", type=float); s.add_argument("--max-hr", type=float); s.add_argument("--rpe", type=float); s.add_argument("--planned-rpe", type=float)
    s.add_argument("--limiter", choices=["lungs", "legs", "head"]); s.add_argument("--mind", choices=["flow", "boredom", "doubt", "wandering"])
    s.add_argument("--pain-where"); s.add_argument("--pain-kind", choices=["tight", "sore", "sharp"])
    s.add_argument("--low-point"); s.add_argument("--belief", type=float); s.add_argument("--fuel"); s.add_argument("--tags")
    s.add_argument("--word"); s.add_argument("--note"); s.add_argument("--dizzy", action="store_true")
    s = sub.add_parser("card"); s.add_argument("--dir", required=True); s.add_argument("--date"); s.add_argument("--out")
    s = sub.add_parser("forecast"); s.add_argument("--dir", required=True); s.add_argument("--event", required=True, choices=list(EVENTS))
    s.add_argument("--swim-pace", help="per 100 yd, e.g. 1:45"); s.add_argument("--bike-mph", type=float)
    s = sub.add_parser("status"); s.add_argument("--dir", required=True)
    s = sub.add_parser("plan"); s.add_argument("--dir", required=True); s.add_argument("--start", help="default: this week")
    s.add_argument("--days-per-week", type=int, default=5); s.add_argument("--weeks", type=int); s.add_argument("--peak-mi", type=float)
    s.add_argument("--race-date")
    s = sub.add_parser("match"); s.add_argument("--dir", required=True)
    s = sub.add_parser("today"); s.add_argument("--dir", required=True); s.add_argument("--date")
    s = sub.add_parser("recap"); s.add_argument("--dir", required=True); s.add_argument("--week-of"); s.add_argument("--out")
    a = p.parse_args()
    {"ingest": cmd_ingest, "profile": cmd_profile, "calibrate": cmd_calibrate, "checkin": cmd_checkin,
     "debrief": cmd_debrief, "card": cmd_card, "forecast": cmd_forecast, "status": cmd_status,
     "plan": cmd_plan, "match": lambda x: out(match_plan(x.dir)), "recap": cmd_recap, "today": cmd_today}[a.cmd](a)


if __name__ == "__main__":
    main()
