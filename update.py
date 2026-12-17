#!/usr/bin/env python3
"""
Football predictor - daily updater (runs on GitHub Actions).

1. Downloads free results, fixtures and odds from football-data.co.uk.
2. Picks the best settings per league (3/6/12 months of history, head-to-head
   on/off) by replaying the last 90 days.
3. Predicts every match in the next 14 days.
4. Moves finished matches into the public log, marked right or wrong.
5. Writes docs/data/site.json for the website.

Only the Python standard library is used.
"""
import csv, io, json, math, os, sys, time, urllib.request, datetime as dt

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, "cache")
OUT = os.path.join(ROOT, "docs", "data", "site.json")
BASE = "https://www.football-data.co.uk/"
OFFLINE = os.environ.get("FP_OFFLINE")          # folder of CSVs, for testing
TODAY = dt.date.fromisoformat(os.environ["FP_TODAY"]) if os.environ.get("FP_TODAY") else dt.datetime.now(dt.timezone.utc).date()
T = TODAY.toordinal()

LEAGUES = {"E0": "Premier League", "SP1": "La Liga", "I1": "Serie A", "D1": "Bundesliga", "DNK": "Danish Superliga"}
MONTHS = (3, 6, 12)
AHEAD = 14          # days of upcoming fixtures to predict
TUNE_DAYS = 90      # days replayed to choose settings
VOID_AFTER = 10     # days after kick-off with no result -> postponed


# ---------------------------------------------------------------- download
def season_code(d):
    y = d.year if d.month >= 7 else d.year - 1
    return f"{y % 100:02d}{(y + 1) % 100:02d}"

def fetch(name, url, always):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, name + ".csv")
    if OFFLINE:
        src = os.path.join(OFFLINE, name + ".csv")
        return open(src, "rb").read() if os.path.exists(src) else None
    if os.path.exists(path) and not always:
        return open(path, "rb").read()
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "football-predictor/1.0"})
            data = urllib.request.urlopen(req, timeout=60).read()
            if data.strip():
                open(path, "wb").write(data)
                return data
        except Exception as e:
            print(f"  {name}: {e}", file=sys.stderr)
            time.sleep(2)
    return open(path, "rb").read() if os.path.exists(path) else None

def rows_of(raw):
    if not raw:
        return []
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    rd = csv.reader(io.StringIO(text))
    try:
        head = [h.strip().lstrip("\ufeff") for h in next(rd)]
    except StopIteration:
        return []
    out = []
    for r in rd:
        if not any(c.strip() for c in r):
            continue
        d = {}
        for i, h in enumerate(head):
            if h and h not in d:
                d[h] = r[i].strip() if i < len(r) else ""
        out.append(d)
    return out

def parse_date(s):
    try:
        a, b, c = s.strip().split("/")
        y = int(c)
        y = y + 2000 if y < 100 else y
        return dt.date(y, int(b), int(a)).toordinal()
    except Exception:
        return None

def to_int(x):
    try:
        return int(float(x))
    except Exception:
        return None

ODDS_COLS = [("AvgH", "AvgD", "AvgA"), ("B365H", "B365D", "B365A"), ("PSH", "PSD", "PSA"),
             ("AvgCH", "AvgCD", "AvgCA"), ("PSCH", "PSCD", "PSCA"), ("B365CH", "B365CD", "B365CA"), ("BbAvH", "BbAvD", "BbAvA")]

def odds_of(r):
    for cols in ODDS_COLS:
        try:
            o = [float(r.get(c, "")) for c in cols]
            if all(x > 1 for x in o):
                return o
        except ValueError:
            pass
    return None

def to_match(r, lg):
    h = (r.get("HomeTeam") or r.get("Home") or "").strip()
    a = (r.get("AwayTeam") or r.get("Away") or "").strip()
    d = parse_date(r.get("Date", ""))
    if not h or not a or d is None:
        return None
    hg = to_int(r.get("FTHG", r.get("HG")))
    ag = to_int(r.get("FTAG", r.get("AG")))
    return {"lg": lg, "d": d, "t": r.get("Time", ""), "ko": uk_to_utc(d, r.get("Time", "")), "h": h, "a": a, "hg": hg, "ag": ag, "o": odds_of(r)}

def uk_to_utc(d, hhmm):
    """football-data.co.uk times are UK time; return ISO UTC or None."""
    try:
        from zoneinfo import ZoneInfo
        hh, mm = (int(x) for x in hhmm.strip().split(":")[:2])
        local = dt.datetime.combine(dt.date.fromordinal(d), dt.time(hh, mm), ZoneInfo("Europe/London"))
        return local.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None

def load():
    cur = season_code(TODAY)
    seasons = [season_code(TODAY.replace(year=TODAY.year - i)) for i in range(4, -1, -1)]
    played, fixtures, missing = {}, {}, []
    def add(m):
        if not m:
            return
        k = (m["lg"], m["d"], m["h"], m["a"])
        if m["hg"] is not None and m["ag"] is not None:
            played[k] = m
        else:
            fixtures[k] = m
    for s in seasons:
        for lg in ("E0", "SP1", "I1", "D1"):
            raw = fetch(f"{lg}_{s}", f"{BASE}mmz4281/{s}/{lg}.csv", s == cur)
            if raw is None:
                missing.append(f"{lg}_{s}")
            for r in rows_of(raw):
                add(to_match(r, lg))
    raw = fetch("DNK", BASE + "new/DNK.csv", True)
    if raw is None:
        missing.append("DNK")
    for r in rows_of(raw):
        if not r.get("League") or "superlig" in r.get("League", "").lower():
            add(to_match(r, "DNK"))
    for r in rows_of(fetch("fixtures", BASE + "fixtures.csv", True)):
        if r.get("Div") in ("E0", "SP1", "I1", "D1"):
            m = to_match(r, r["Div"])
            if m:
                m["hg"] = m["ag"] = None
                add(m)
    for r in rows_of(fetch("fixtures_new", BASE + "new_league_fixtures.csv", True)):
        if "denmark" in r.get("Country", "").lower() and (not r.get("League") or "superlig" in r["League"].lower()):
            m = to_match(r, "DNK")
            if m:
                m["hg"] = m["ag"] = None
                add(m)
    for k in list(fixtures):
        if k in played:
            del fixtures[k]
    # Full-season schedules (football-data's fixture list only covers the next few days)
    pl = list(played.values())
    for lg, slugs in SCHEDULES.items():
        for m in schedule_fixtures(lg, slugs, pl):
            k = (m["lg"], m["d"], m["h"], m["a"])
            dup = any(f["lg"] == lg and f["h"] == m["h"] and f["a"] == m["a"] and abs(f["d"] - m["d"]) <= 2 for f in fixtures.values())
            done = any(p["lg"] == lg and p["h"] == m["h"] and p["a"] == m["a"] and abs(p["d"] - m["d"]) <= 2 for p in pl if p["d"] > T - 30)
            if not dup and not done:
                fixtures[k] = m
    by_d = lambda m: (m["d"], m["h"])
    return sorted(played.values(), key=by_d), sorted(fixtures.values(), key=by_d), missing


# ---------------------------------------------------------------- full schedules
def season_year(d):
    return d.year if d.month >= 7 else d.year - 1

SY = season_year(TODAY)
SCHEDULES = {
    "E0": [f"epl-{SY}"],
    "SP1": [f"la-liga-{SY}"],
    "I1": [f"serie-a-{SY}"],
    "D1": [f"bundesliga-{SY}"],
    "DNK": [f"superliga-{SY}", f"danish-superliga-{SY}"],
}

def fetch_schedule(lg, slugs):
    """fixturedownload.com JSON view -> list of dicts, or None."""
    import html, re
    for slug in slugs:
        for url in (f"https://fixturedownload.com/feed/json/{slug}", f"https://fixturedownload.com/view/json/{slug}"):
            raw = fetch(f"schedule_{lg}", url, True)
            if not raw:
                continue
            text = raw.decode("utf-8", "replace").strip()
            if not text.startswith("["):      # HTML page: the JSON sits in a <textarea>
                m = re.search(r"<textarea[^>]*>(.*?)</textarea>", text, re.S)
                text = html.unescape(m.group(1)).strip() if m else ""
            try:
                data = json.loads(text)
                if isinstance(data, list) and data and "HomeTeam" in data[0]:
                    return data
            except ValueError:
                pass
    return None

def norm_name(s):
    import re, unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(fc|afc|cf|sc|ac|as|ss|ssc|calcio|club|de|bk|if|1\.|tsg|vfb|vfl|rcd|ud|cd|rc|ca)\b", " ", s)
    return re.sub(r"[^a-z0-9]", "", s)

def map_names(rows, played, lg):
    """Match the schedule's team names to the results files' names by lining up
    games with the same date and score; fall back to name similarity."""
    import difflib
    from collections import Counter, defaultdict
    ms = [m for m in played if m["lg"] == lg and m["d"] > T - 400]
    by_day = defaultdict(list)
    for m in ms:
        by_day[m["d"]].append(m)
    votes = defaultdict(Counter)
    for r in rows:
        if r.get("HomeTeamScore") is None or r.get("AwayTeamScore") is None:
            continue
        d = utc_day(r.get("DateUtc", ""))
        if d is None:
            continue
        cands = [m for dd in (d - 1, d, d + 1) for m in by_day.get(dd, []) if m["hg"] == r["HomeTeamScore"] and m["ag"] == r["AwayTeamScore"]]
        if len(cands) == 1:
            votes[r["HomeTeam"]][cands[0]["h"]] += 1
            votes[r["AwayTeam"]][cands[0]["a"]] += 1
    mapping = {}
    for name, c in votes.items():
        (best, n), = c.most_common(1)
        if n >= 2:
            mapping[name] = best
    known = {t for m in ms if m["d"] > T - 200 for t in (m["h"], m["a"])}
    free = known - set(mapping.values())
    for name in {r["HomeTeam"] for r in rows} | {r["AwayTeam"] for r in rows}:
        if name in mapping:
            continue
        if name in known:
            mapping[name] = name
            continue
        nn = norm_name(name)
        scored = sorted(((difflib.SequenceMatcher(None, nn, norm_name(t)).ratio() + (0.3 if nn and (nn in norm_name(t) or norm_name(t) in nn) else 0), t) for t in free), reverse=True)
        if scored and scored[0][0] >= 0.75:
            mapping[name] = scored[0][1]
            free.discard(scored[0][1])
    return mapping

def utc_day(s):
    try:
        return dt.date.fromisoformat(s[:10]).toordinal()
    except Exception:
        return None

def schedule_fixtures(lg, slugs, played):
    rows = fetch_schedule(lg, slugs)
    if not rows:
        print(f"  no full schedule for {lg}")
        return []
    mp = map_names(rows, played, lg)
    out, unmapped = [], set()
    for r in rows:
        if r.get("HomeTeamScore") is not None:
            continue
        d = utc_day(r.get("DateUtc", ""))
        if d is None or not (T < d <= T + AHEAD):
            continue
        h, a = mp.get(r["HomeTeam"]), mp.get(r["AwayTeam"])
        if not h or not a:
            unmapped |= {x for x, y in ((r["HomeTeam"], h), (r["AwayTeam"], a)) if not y}
            continue
        out.append({"lg": lg, "d": d, "t": "", "ko": r["DateUtc"].replace(" ", "T"), "h": h, "a": a, "hg": None, "ag": None, "o": None})
    print(f"  {lg}: {len(out)} scheduled matches in the next {AHEAD} days" + (f", unmatched names: {sorted(unmapped)}" if unmapped else ""))
    return out


# ---------------------------------------------------------------- model
def fit(ms, as_of, months):
    """Time-weighted Poisson model with home advantage, fitted on matches before as_of."""
    span = months * 30.44
    half = span / 2
    g = [m for m in ms if as_of - span <= m["d"] < as_of]
    if len(g) < 15:
        return None
    ids = {}
    for m in g:
        ids.setdefault(m["h"], len(ids))
        ids.setdefault(m["a"], len(ids))
    R = [(ids[m["h"]], ids[m["a"]], m["hg"], m["ag"], 0.5 ** ((as_of - m["d"]) / half)) for m in g]
    n = len(ids)
    A, D, H, c, K = [1.0] * n, [1.0] * n, 1.25, 1.3, 2.0
    def norm(v):
        mu = sum(v) / len(v)
        return [x / mu for x in v]
    for _ in range(40):
        nA, dA = [K * c] * n, [K * c] * n
        for h, a, hg, ag, w in R:
            nA[h] += w * hg; dA[h] += w * c * H * D[a]
            nA[a] += w * ag; dA[a] += w * c * D[h]
        A = norm([x / y for x, y in zip(nA, dA)])
        nD, dD = [K * c] * n, [K * c] * n
        for h, a, hg, ag, w in R:
            nD[a] += w * hg; dD[a] += w * c * H * A[h]
            nD[h] += w * ag; dD[h] += w * c * A[a]
        D = norm([x / y for x, y in zip(nD, dD)])
        sh = eh = st = et = 0.0
        for h, a, hg, ag, w in R:
            xh, xa = A[h] * D[a], A[a] * D[h]
            sh += w * hg; eh += w * c * xh
            st += w * (hg + ag); et += w * (H * xh + xa)
        H, c = sh / eh, st / et
    return {"ids": ids, "A": A, "D": D, "H": H, "c": c, "n": len(g)}

FACT = [math.factorial(i) for i in range(13)]

def score_probs(lh, la):
    rho = -0.08
    H = Dr = Aw = tot = 0.0
    sc = []
    for i in range(11):
        for j in range(11):
            p = math.exp(-lh) * lh ** i / FACT[i] * math.exp(-la) * la ** j / FACT[j]
            if i == 0 and j == 0: p *= 1 - lh * la * rho
            elif i == 0 and j == 1: p *= 1 + lh * rho
            elif i == 1 and j == 0: p *= 1 + la * rho
            elif i == 1 and j == 1: p *= 1 - rho
            p = max(p, 0.0)
            tot += p
            sc.append((i, j, p))
            if i > j: H += p
            elif i == j: Dr += p
            else: Aw += p
    sc.sort(key=lambda x: -x[2])
    return {"H": H / tot, "D": Dr / tot, "A": Aw / tot, "lh": lh, "la": la,
            "top": [[i, j, round(p / tot, 4)] for i, j, p in sc[:5]]}

def predict(F, h, a):
    if not F or h not in F["ids"] or a not in F["ids"]:
        return None
    i, j = F["ids"][h], F["ids"][a]
    return score_probs(F["c"] * F["H"] * F["A"][i] * F["D"][j], F["c"] * F["A"][j] * F["D"][i])

def h2h(ms, h, a, before, n=6):
    return [m for m in ms if m["d"] < before and {m["h"], m["a"]} == {h, a}][-n:]

def h2h_count(lst, h):
    w = d = l = 0
    for m in lst:
        gh, ga = (m["hg"], m["ag"]) if m["h"] == h else (m["ag"], m["hg"])
        if gh > ga: w += 1
        elif gh < ga: l += 1
        else: d += 1
    return w, d, l

def blend(p, lst, h):
    """Head-to-head nudge: smoothed towards the model, 25% weight."""
    if not p or not lst:
        return p
    w, d, l = h2h_count(lst, h)
    n, k, W = len(lst), 3, 0.25
    q = ((w + k * p["H"]) / (n + k), (d + k * p["D"]) / (n + k), (l + k * p["A"]) / (n + k))
    return {**p, "H": (1 - W) * p["H"] + W * q[0], "D": (1 - W) * p["D"] + W * q[1], "A": (1 - W) * p["A"] + W * q[2]}

def pick_of(p):
    return "H" if p["H"] >= p["D"] and p["H"] >= p["A"] else ("A" if p["A"] >= p["D"] else "D")

def res_of(hg, ag):
    return "H" if hg > ag else ("A" if hg < ag else "D")

def prob_of(p, r):
    return p[r]

def form(ms, team, before, n=5):
    out = []
    for m in [m for m in ms if m["d"] < before and team in (m["h"], m["a"])][-n:]:
        home = m["h"] == team
        f, g = (m["hg"], m["ag"]) if home else (m["ag"], m["hg"])
        out.append({"r": "W" if f > g else ("L" if f < g else "D"), "d": iso(m["d"]), "h": m["h"], "a": m["a"], "hg": m["hg"], "ag": m["ag"]})
    return out

def iso(o):
    return dt.date.fromordinal(o).isoformat()

def backtest(ms, start, end, months):
    test = [m for m in ms if start <= m["d"] < end]
    out = []
    for day in sorted({m["d"] for m in test}):
        F = fit(ms, day, months)
        for m in (x for x in test if x["d"] == day):
            p = predict(F, m["h"], m["a"])
            if p:
                out.append((m, p, blend(p, h2h(ms, m["h"], m["a"], day), m["h"])))
    return out

def logloss(rows, idx):
    if not rows:
        return None
    return sum(-math.log(max(r[idx][res_of(r[0]["hg"], r[0]["ag"])], 1e-6)) for r in rows) / len(rows)

def hits(rows, idx):
    return sum(pick_of(r[idx]) == res_of(r[0]["hg"], r[0]["ag"]) for r in rows)


# ---------------------------------------------------------------- main
def main():
    print(f"Football predictor update for {TODAY}")
    played, fixtures, missing = load()
    print(f"  {len(played)} results, {len(fixtures)} fixtures, missing: {missing or 'none'}")

    old = {}
    if os.path.exists(OUT):
        try:
            old = json.load(open(OUT, encoding="utf-8"))
        except Exception:
            old = {}
    entries = {e["key"]: e for e in old.get("entries", [])}

    leagues_out, details = {}, {}
    for lg, name in LEAGUES.items():
        ms = [m for m in played if m["lg"] == lg]
        if len(ms) < 30:
            continue
        # 1. choose settings by replaying the last 90 days
        grid, best, bt_best = [], None, []
        for mo in MONTHS:
            bt = backtest(ms, T - TUNE_DAYS, T + 1, mo)
            for idx, use_h2h in ((1, False), (2, True)):
                ll = logloss(bt, idx)
                cell = {"months": mo, "h2h": use_h2h, "n": len(bt), "hits": hits(bt, idx), "ll": round(ll, 4) if ll else None}
                grid.append(cell)
                if ll is not None and (best is None or ll < best["ll"]):
                    best, bt_best = cell, [(r[0], r[idx]) for r in bt]
        cfg = {"months": best["months"], "h2h": best["h2h"]} if best else {"months": 12, "h2h": False}
        # bookmaker benchmark over the same matches
        bn = bh = 0
        bll = 0.0
        for m, p in bt_best:
            if m["o"]:
                im = [1 / x for x in m["o"]]
                s = sum(im)
                f = dict(zip("HDA", [x / s for x in im]))
                r = res_of(m["hg"], m["ag"])
                bn += 1
                bh += max(f, key=f.get) == r
                bll -= math.log(max(f[r], 1e-6))
        recent = [m for m in ms if m["d"] > T - 120]
        leagues_out[lg] = {
            "name": name, "cfg": cfg, "grid": grid,
            "book": {"n": bn, "hits": bh, "ll": round(bll / bn, 4) if bn else None},
            "fitted_on": None,
            "teams": sorted({t for m in recent for t in (m["h"], m["a"])}),
            "check": [{"d": iso(m["d"]), "h": m["h"], "a": m["a"], "hg": m["hg"], "ag": m["ag"],
                       "p": [round(p["H"], 4), round(p["D"], 4), round(p["A"], 4)], "o": m["o"]} for m, p in bt_best],
        }

        # 2. predict upcoming fixtures (frozen from match day onwards)
        F = fit(ms, T + 1, cfg["months"])
        leagues_out[lg]["fitted_on"] = F["n"] if F else 0
        leagues_out[lg]["home_adv"] = round(F["H"], 3) if F else None
        for fx in (f for f in fixtures if f["lg"] == lg and T < f["d"] <= T + AHEAD):
            key = f"{lg}|{iso(fx['d'])}|{fx['h']}|{fx['a']}"
            if key not in entries:   # same match already tracked under a nearby date?
                same = next((e for e in entries.values() if e["lg"] == lg and e["h"] == fx["h"] and e["a"] == fx["a"]
                             and e.get("status") == "upcoming" and abs(dt.date.fromisoformat(e["d"]).toordinal() - fx["d"]) <= 2), None)
                if same:
                    entries.pop(same["key"])
                    same.update({"key": key, "d": iso(fx["d"])})
                    entries[key] = same
            p = predict(F, fx["h"], fx["a"])
            if not p:
                continue
            hl = h2h(ms, fx["h"], fx["a"], T + 1)
            if cfg["h2h"]:
                p = blend(p, hl, fx["h"])
            e = entries.get(key, {"key": key, "lg": lg, "d": iso(fx["d"]), "h": fx["h"], "a": fx["a"], "first": TODAY.isoformat()})
            e.update({"t": fx["t"], "ko": fx.get("ko"), "p": [round(p["H"], 4), round(p["D"], 4), round(p["A"], 4)],
                      "xg": [round(p["lh"], 2), round(p["la"], 2)], "top": p["top"], "pick": pick_of(p),
                      "o": fx["o"], "cfg": cfg, "updated": TODAY.isoformat(), "status": "upcoming"})
            entries[key] = e
            w, d, l = h2h_count(h2h(ms, fx["h"], fx["a"], T + 1, 10), fx["h"])
            details[key] = {"h2h": [{"d": iso(m["d"]), "h": m["h"], "a": m["a"], "hg": m["hg"], "ag": m["ag"]} for m in h2h(ms, fx["h"], fx["a"], T + 1, 10)][::-1],
                            "h2hc": [w, d, l], "fh": form(ms, fx["h"], T + 1), "fa": form(ms, fx["a"], T + 1)}

    # 3. settle finished matches
    for e in entries.values():
        if e.get("status") in ("right", "wrong", "void"):
            continue
        d = dt.date.fromisoformat(e["d"]).toordinal()
        m = next((m for m in played if m["lg"] == e["lg"] and m["h"] == e["h"] and m["a"] == e["a"] and d - 3 <= m["d"] <= d + 60), None)
        if m:
            r = res_of(m["hg"], m["ag"])
            e.update({"hg": m["hg"], "ag": m["ag"], "res": r, "status": "right" if r == e["pick"] else "wrong", "settled": TODAY.isoformat()})
        elif d <= T:
            e["status"] = "void" if d < T - VOID_AFTER else "waiting"

    ents = sorted(entries.values(), key=lambda e: (e["d"], e["lg"], e["h"]))
    done = [e for e in ents if e["status"] in ("right", "wrong")]
    out = {
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if not os.environ.get("FP_TODAY") else TODAY.isoformat() + " (test)",
        "today": TODAY.isoformat(),
        "latest_result": iso(played[-1]["d"]) if played else None,
        "missing": missing,
        "leagues": leagues_out,
        "entries": ents,
        "details": details,
        "summary": {"settled": len(done), "right": sum(e["status"] == "right" for e in done),
                    "upcoming": sum(e["status"] == "upcoming" for e in ents)},
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    s = out["summary"]
    print(f"  upcoming predictions: {s['upcoming']}, log: {s['right']} right of {s['settled']}")

if __name__ == "__main__":
    main()
