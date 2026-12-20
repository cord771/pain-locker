#!/usr/bin/env python3
"""Strava connector for the mind-body run coach.

Pulls new activities from the Strava API into a runner folder, then re-checks the
training plan so completed sessions are logged automatically.

Runs on the runner's own computer (Claude Code or a terminal). Standard library only.

  One-time setup:   python strava_sync.py setup  --dir coach-data/<name>
  Every day:        python strava_sync.py sync   --dir coach-data/<name>
  Connection check: python strava_sync.py status --dir coach-data/<name>

Credentials and tokens are stored in ~/.coach/strava_<name>.json (readable only by
the user), never in the runner folder and never printed.
"""
import argparse, getpass, http.server, json, os, socketserver, stat, sys, threading, time, urllib.parse, urllib.request, webbrowser
import datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import coach  # noqa: E402

AUTH_URL = "https://www.strava.com/oauth/authorize"
TOKEN_URL = "https://www.strava.com/oauth/token"
API = "https://www.strava.com/api/v3"
PORT = 8765
REDIRECT = f"http://localhost:{PORT}/exchange"
SCOPE = "read,activity:read_all"


def store_path(runner_dir):
    name = os.path.basename(os.path.normpath(runner_dir)) or "runner"
    d = os.path.join(os.path.expanduser("~"), ".coach")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"strava_{name}.json")


def load_store(runner_dir):
    p = store_path(runner_dir)
    if not os.path.exists(p):
        return {}
    with open(p) as f:
        return json.load(f)


def save_store(runner_dir, data):
    p = store_path(runner_dir)
    with open(p, "w") as f:
        json.dump(data, f, indent=2)
    try:
        os.chmod(p, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def post(url, fields):
    body = urllib.parse.urlencode(fields).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=body, method="POST"), timeout=30) as r:
        return json.load(r)


def get(path, token, params=None):
    url = f"{API}{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise SystemExit("Strava rate limit reached. Wait 15 minutes and sync again.")
        if e.code == 401:
            raise SystemExit("Strava rejected the token. Run `setup` again to reconnect.")
        raise


def access_token(runner_dir):
    s = load_store(runner_dir)
    if not s.get("refresh_token"):
        raise SystemExit("Not connected yet. Run: python strava_sync.py setup --dir " + runner_dir)
    if s.get("expires_at", 0) < time.time() + 120:
        t = post(TOKEN_URL, {"client_id": s["client_id"], "client_secret": s["client_secret"],
                             "grant_type": "refresh_token", "refresh_token": s["refresh_token"]})
        s.update(access_token=t["access_token"], refresh_token=t["refresh_token"], expires_at=t["expires_at"])
        save_store(runner_dir, s)
    return s["access_token"]


def cmd_setup(args):
    print("One-time Strava connection.\n"
          "1) On strava.com (logged in), open Settings > My API Application (strava.com/settings/api).\n"
          "2) Create an app: any name, website http://localhost, Authorization Callback Domain: localhost\n"
          "3) Copy the Client ID and Client Secret below. They stay on this computer.\n")
    s = load_store(args.dir)
    cid = args.client_id or os.environ.get("STRAVA_CLIENT_ID") or input("Client ID: ").strip()
    secret = os.environ.get("STRAVA_CLIENT_SECRET") or getpass.getpass("Client Secret (hidden): ").strip()
    got = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            got.update({k: v[0] for k, v in q.items()})
            self.send_response(200); self.end_headers()
            self.wfile.write(b"<h2>Strava connected. You can close this tab and go back to the terminal.</h2>")

        def log_message(self, *a):
            pass

    srv = socketserver.TCPServer(("localhost", PORT), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    url = AUTH_URL + "?" + urllib.parse.urlencode({"client_id": cid, "response_type": "code", "redirect_uri": REDIRECT,
                                                   "approval_prompt": "auto", "scope": SCOPE})
    print("Opening Strava to approve access. If nothing opens, paste this into a browser:\n" + url)
    webbrowser.open(url)
    for _ in range(300):
        if got:
            break
        time.sleep(1)
    srv.server_close()
    if "code" not in got:
        raise SystemExit("No approval received (" + got.get("error", "timed out") + "). Run setup again.")
    if "activity:read" not in got.get("scope", ""):
        raise SystemExit("Activity access wasn't granted. Run setup again and leave the activity box checked.")
    t = post(TOKEN_URL, {"client_id": cid, "client_secret": secret, "code": got["code"], "grant_type": "authorization_code"})
    s.update(client_id=cid, client_secret=secret, access_token=t["access_token"], refresh_token=t["refresh_token"],
             expires_at=t["expires_at"], athlete=(t.get("athlete") or {}).get("firstname"))
    save_store(args.dir, s)
    print(json.dumps({"connected": True, "athlete": s.get("athlete"), "tokens_saved_to": store_path(args.dir)}, indent=2))


def to_rows(acts, tz_name):
    rows = []
    for a in acts:
        st = a.get("start_date_local") or a.get("start_date")
        start = dt.datetime.fromisoformat(st.replace("Z", "")) if st else None
        rows.append(dict(start=start, type=coach.norm_type(a.get("sport_type") or a.get("type")),
                         setting="Treadmill" if a.get("trainer") else "", session=a.get("name") or "",
                         dist_mi=round((a.get("distance") or 0) / 1609.344, 3),
                         moving_min=(a.get("moving_time") or 0) / 60,
                         avg_hr=a.get("average_heartrate"), max_hr=a.get("max_heartrate"),
                         elev_ft=None if a.get("total_elevation_gain") is None else a["total_elevation_gain"] * 3.28084,
                         note="", source="strava-api", strava_id=a.get("id")))
    return rows


def fetch_since(runner_dir, after_epoch):
    tok = access_token(runner_dir)
    acts, page = [], 1
    while True:
        batch = get("/athlete/activities", tok, {"after": int(after_epoch), "per_page": 100, "page": page})
        acts += batch
        if len(batch) < 100 or page >= 20:
            break
        page += 1
    return acts


def cmd_sync(args):
    import pandas as pd
    d = args.dir
    os.makedirs(d, exist_ok=True)
    s = load_store(d)
    if args.from_json:  # offline testing / manual import of API JSON
        with open(args.from_json) as f:
            acts = json.load(f)
    else:
        if s.get("last_sync_epoch") and not args.days:
            after = s["last_sync_epoch"] - 2 * 86400  # small overlap catches late uploads and edits
        else:
            after = time.time() - (args.days or 120) * 86400
        acts = fetch_since(d, after)
    rows = to_rows(acts, args.tz)
    old = coach.load_activities(d)
    new = pd.DataFrame(rows)
    added = 0
    if len(new):
        a = pd.concat([old, new], ignore_index=True) if len(old) else new
        a["start"] = pd.to_datetime(a["start"])
        before = len(old)
        a = a.drop_duplicates(subset=["start", "type"], keep="last")
        a = coach.clean(a)
        a.to_csv(coach.rpath(d, "activities.csv"), index=False)
        added = max(0, len(a) - before)
    if not args.from_json:
        s["last_sync_epoch"] = int(time.time())
        save_store(d, s)
    matched = coach.match_plan(d)
    runs = [r for r in rows if r["type"] == "Run"]
    print(json.dumps({"fetched": len(rows), "new_rows": added, "runs_fetched": len(runs),
                      "latest": max((str(r["start"]) for r in rows), default=None),
                      "plan_updates": matched}, indent=2, default=str))


def cmd_status(args):
    s = load_store(args.dir)
    ok = bool(s.get("refresh_token"))
    last = s.get("last_sync_epoch")
    print(json.dumps({"connected": ok, "athlete": s.get("athlete"),
                      "last_sync": dt.datetime.fromtimestamp(last).isoformat(timespec="minutes") if last else None}, indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("setup"); a.add_argument("--dir", required=True); a.add_argument("--client-id")
    a = sub.add_parser("sync"); a.add_argument("--dir", required=True); a.add_argument("--days", type=int, help="first sync: how many days back (default 120)")
    a.add_argument("--tz", default="America/Chicago"); a.add_argument("--from-json", help="import saved Strava API JSON instead of calling the API")
    a = sub.add_parser("status"); a.add_argument("--dir", required=True)
    args = p.parse_args()
    {"setup": cmd_setup, "sync": cmd_sync, "status": cmd_status}[args.cmd](args)


if __name__ == "__main__":
    main()
