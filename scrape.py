#!/usr/bin/env python3
"""Scrape l'EDT ADE de l'UPVD (edt.univ-perp.fr) et génère un fichier .ics."""
import urllib.request, datetime as dt, hashlib, json, math, os, re, sys
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

BASE = "https://edt.univ-perp.fr/edt/gwtdirectplanning/"
HOME = "https://edt.univ-perp.fr/"
TZ = ZoneInfo("Europe/Paris")
WIDTH, HEIGHT = 1277, 920  # taille de grille demandée au serveur (sert à retrouver le jour)
NB_DAYS = 6               # lundi -> samedi

CFG = json.load(open(os.environ.get("EDT_CONFIG", os.path.join(os.path.dirname(__file__), "config.json"))))


# ---------- décodage de la réponse GWT-RPC ----------
class Reader:
    def __init__(self, text):
        arr = json.loads(re.sub(r"\\x([0-9a-fA-F]{2})", r"\\u00\1", text[4:]))
        self.strings = arr[-3]
        self.data = arr[:-3][::-1]
        self.i = 0
        self.objs = []

    def int(self):
        v = self.data[self.i]; self.i += 1; return v

    def str(self):
        v = self.int(); return None if v == 0 else self.strings[v - 1]

    def obj(self):
        v = self.int()
        if v < 0: return self.objs[-v - 1]
        if v == 0: return None
        t = self.strings[v - 1].split("/")[0]
        slot = len(self.objs); self.objs.append(None)
        if t in ("java.lang.Integer", "java.lang.Boolean"): o = self.int()
        elif t == "java.lang.String": o = self.str()
        elif t == "java.util.ArrayList": o = [self.obj() for _ in range(self.int())]
        elif t.endswith("SquareEvent"): o = self.square()
        else: raise ValueError("type inconnu " + t)
        self.objs[slot] = o
        return o

    def square(self):
        ids = self.obj(); self.obj(); self.str()
        [self.int() for _ in range(6)]           # couleurs
        ids2 = self.obj(); [self.int() for _ in range(3)]
        self.obj()                                # booléens
        texts = self.obj()
        [self.str() for _ in range(3)]; self.int()
        h, w, x, y = (self.int() for _ in range(4))
        return {"id": (ids or [None])[0], "id2": (ids2 or [None])[0], "texts": texts, "x": x}


def parse_timetable(text):
    if not text.startswith("//OK"):
        raise RuntimeError("Réponse ADE inattendue : " + text[:300])
    return Reader(text).obj() or []


# ---------- session ADE via navigateur headless ----------
def fetch_events(resources, weeks):
    out = {}
    with sync_playwright() as p:
        kw = {"args": ["--no-sandbox"]}
        if os.environ.get("CHROME_PATH"): kw["executable_path"] = os.environ["CHROME_PATH"]
        b = p.chromium.launch(**kw)
        pg = b.new_page(viewport={"width": 1600, "height": 1000})
        st = {}
        def onreq(r):
            if r.method == "POST" and "getCalendar" in (r.post_data or ""):
                st["perm"] = r.headers.get("x-gwt-permutation"); st["tok"] = r.post_data.split("|")[-5]
        pg.on("request", onreq)
        home = urllib.request.urlopen(HOME, timeout=60).read().decode()
        frame_url = re.search(r'iframe src="([^"]+)"', home).group(1).replace("&amp;", "&")
        pg.goto(frame_url, wait_until="networkidle", timeout=90000)
        pg.wait_for_timeout(2000)

        def post(service, body):
            return pg.evaluate("""async ([b, perm, base, svc]) => {
                const r = await fetch(base + svc, {method: "POST",
                  headers: {"Content-Type": "text/x-gwt-rpc; charset=UTF-8", "X-GWT-Permutation": perm, "X-GWT-Module-Base": base}, body: b});
                return await r.text(); }""", [body, st["perm"], BASE, service])

        # getLegends enregistre la sélection (groupes + semaine) côté serveur,
        # getTimetable renvoie ensuite les cours de cette sélection.
        def legends(res, week):
            R = "|".join(f"10|{x}" for x in res)
            body = ("7|0|14|" + BASE + "|8830FFA0A2CBAF25FFF8C1E3EDA74E53|com.adesoft.gwt.directplan.client.rpc.DirectPlanningPlanningServiceProxy|method6getLegends|J|com.adesoft.gwt.core.client.rpc.data.planning.PlanningSelection/927838067|com.extjs.gxt.ui.client.data.SortInfo/1143517771|java.util.List|java.util.ArrayList/4159755760|java.lang.Integer/3438268394|Cumulative Costs|moving|com.extjs.gxt.ui.client.Style$SortDir/3873584144|NAME|1|2|3|4|4|5|6|7|8|"
                    f"{st['tok']}|6|9|6|10|0|10|1|10|2|10|3|10|4|10|5|61|11|12|0|0|9|{len(res)}|{R}|9|1|10|{week}|7|13|1|14|9|0|")
            return post("DirectPlanningPlanningServiceProxy", body)

        def rpc(res, week):
            legends(res, week)
            R = "|".join(f"11|{x}" for x in res)
            body = ("7|0|13|" + BASE + "|8830FFA0A2CBAF25FFF8C1E3EDA74E53|com.adesoft.gwt.directplan.client.rpc.DirectPlanningPlanningServiceProxy|method10getTimetable|J|com.adesoft.gwt.core.client.rpc.data.planning.PlanningSelection/927838067|I|Z|java.util.List|java.util.ArrayList/4159755760|java.lang.Integer/3438268394|Cumulative Costs|moving|1|2|3|4|7|5|6|7|7|8|9|9|"
                    f"{st['tok']}|6|10|6|11|0|11|1|11|2|11|3|11|4|11|5|61|12|13|0|0|10|{len(res)}|{R}|10|1|11|{week}|{WIDTH}|{HEIGHT}|1|10|0|10|0|")
            return post("DirectPlanningPlanningServiceProxy", body)

        for w in weeks:
            raw = rpc(resources, w)
            if os.environ.get("EDT_DEBUG"): print(raw[:500], file=sys.stderr)
            evs = parse_timetable(raw)
            out[w] = evs
            print(f"semaine {w}: {len(evs)} cours", file=sys.stderr)
        b.close()
    return out


# ---------- génération ICS ----------
def esc(s): return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

def fold(line):
    b = line.encode(); out = []
    while len(b) > 74:
        cut = 74
        while (b[cut] & 0xC0) == 0x80: cut -= 1
        out.append(b[:cut].decode()); b = b[cut:]
    out.append(b.decode()); return "\r\n ".join(out)

def build_ics(by_week):
    week0 = dt.date.fromisoformat(CFG["week0_monday"])
    colw = WIDTH / NB_DAYS
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//edt-ical//UPVD ADE//FR", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{esc(CFG.get('name', 'EDT'))}", "X-WR-TIMEZONE:Europe/Paris",
             "REFRESH-INTERVAL;VALUE=DURATION:PT2H", "X-PUBLISHED-TTL:PT2H"]
    seen = set()
    for w, evs in sorted(by_week.items()):
        for e in evs:
            t = [x for x in (e["texts"] or []) if x]
            m = re.match(r"(\d\d)h(\d\d) - (\d\d)h(\d\d)", t[0] if t else "")
            if not m: continue
            day = week0 + dt.timedelta(weeks=w, days=min(NB_DAYS - 1, math.floor(e["x"] / colw + 0.01)))
            start = dt.datetime.combine(day, dt.time(int(m[1]), int(m[2])), TZ)
            end = dt.datetime.combine(day, dt.time(int(m[3]), int(m[4])), TZ)
            title = re.sub(r"\s*-\s*$", "", t[1]).strip() if len(t) > 1 else "Cours"
            extra = [x for x in t[2:] if not re.fullmatch(r"\d+/\d+", x)]
            uid_src = f"{e['id']}-{e['id2']}-{start.isoformat()}"
            if uid_src in seen: continue
            seen.add(uid_src)
            uid = hashlib.sha1(uid_src.encode()).hexdigest()[:20] + "@edt-ical"
            lines += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{now}",
                      f"DTSTART;TZID=Europe/Paris:{start:%Y%m%dT%H%M%S}",
                      f"DTEND;TZID=Europe/Paris:{end:%Y%m%dT%H%M%S}",
                      fold("SUMMARY:" + esc(title))]
            if extra: lines.append(fold("DESCRIPTION:" + esc("\n".join(extra))))
            lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    # Fuseau Europe/Paris
    vtz = ["BEGIN:VTIMEZONE", "TZID:Europe/Paris",
           "BEGIN:DAYLIGHT", "TZOFFSETFROM:+0100", "TZOFFSETTO:+0200", "TZNAME:CEST", "DTSTART:19700329T020000", "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU", "END:DAYLIGHT",
           "BEGIN:STANDARD", "TZOFFSETFROM:+0200", "TZOFFSETTO:+0100", "TZNAME:CET", "DTSTART:19701025T030000", "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU", "END:STANDARD",
           "END:VTIMEZONE"]
    lines[9:9] = vtz
    return "\r\n".join(lines) + "\r\n"


if __name__ == "__main__":
    week0 = dt.date.fromisoformat(CFG["week0_monday"])
    today = dt.date.today()
    cur = (today - week0).days // 7
    first = max(0, cur - CFG.get("weeks_before", 2))
    last = min(CFG.get("max_week", 52), cur + CFG.get("weeks_after", 30))
    data = fetch_events(CFG["resources"], range(first, last + 1))
    ics = build_ics(data)
    out = sys.argv[1] if len(sys.argv) > 1 else "public/edt.ics"
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    open(out, "w", newline="").write(ics)
    print(f"{ics.count('BEGIN:VEVENT')} cours écrits dans {out}", file=sys.stderr)
