"""Builds showtimes/data.json for the Showtimes page.

Reads each theater's public listing once, keeps the next seven days, and
writes one JSON file. A theater that can't be read is marked ok: false so the
page links to its own listings instead of showing old or guessed times.
Run: python3 showtimes/scraper/scrape.py [output path]
"""
import datetime as dt
import json
import re
import sys
import time
import urllib.request
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

TZ = ZoneInfo("America/New_York")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Safari/605.1.15 (personal showtimes page; once a day)")
NOW = dt.datetime.now(TZ)
TODAY = NOW.date()
LAST = TODAY + dt.timedelta(days=6)
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            if attempt == 2:
                raise
            time.sleep(4)


def in_window(d):
    return TODAY <= d <= LAST


def guess_year(month, day):
    """Listings often give 'Dec 14' with no year: pick the year that puts it nearest today."""
    best = None
    for y in (TODAY.year - 1, TODAY.year, TODAY.year + 1):
        try:
            d = dt.date(y, month, day)
        except ValueError:
            continue
        if best is None or abs((d - TODAY).days) < abs((best - TODAY).days):
            best = d
    return best


def hm_from_ampm(text):
    """'7:30p', '7:30 pm', '2:00pm' -> '19:30'."""
    m = re.search(r"(\d{1,2}):(\d{2})\s*([ap])", text, re.I)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), m.group(2), m.group(3).lower()
    if ap == "p" and h != 12:
        h += 12
    if ap == "a" and h == 12:
        h = 0
    return "%02d:%s" % (h, mi)


def clean(text):
    return re.sub(r"\s+", " ", (text or "").replace(" ", " ").replace("‑", "-")).strip()


def nice_title(t):
    t = clean(t)
    if t.isupper():
        small = {"a", "an", "and", "the", "of", "in", "on", "at", "to", "for", "or"}
        words = t.lower().split(" ")
        t = " ".join(w if (i and w in small) else w[:1].upper() + w[1:] for i, w in enumerate(words))
    return t


def runtime_text(text):
    """'1h51m' or '1 hrs 51 mins' or '2 hours 8 mins' -> '1h 51m'."""
    m = re.search(r"(\d+)\s*h(?:ours?|rs?)?\s*(\d+)\s*m", text or "", re.I)
    return "%sh %02dm" % (m.group(1), int(m.group(2))) if m else ""


def meta(rating, runtime):
    return ", ".join(x for x in (rating, runtime) if x)


# ---------- CinemaClock (AMC Framingham, Showcase Dedham) ----------
def cinemaclock(slug):
    base = "https://www.cinemaclock.com"
    soup = BeautifulSoup(get(base + "/movie-theaters/" + slug), "html.parser")
    rows = []
    for block in soup.select("div.showtimeblock"):
        h3 = block.select_one("h3.movietitle")
        if not h3:
            continue
        title = clean(h3.get_text())
        a = h3.find("a")
        link = base + a["href"] if a and a.get("href", "").startswith("/movies/") else ""
        poster = ""
        sp = block.select_one(".smallposter[data-src]")
        if sp:
            poster = base + sp["data-src"]
        genre = block.select_one("p.moviegenre")
        rating = clean(genre.select_one(".rtUS").get_text()) if genre and genre.select_one(".rtUS") else ""
        run = runtime_text(genre.get_text(" ") if genre else "")
        for grp in block.select("div.filall"):
            cin = grp.select_one("h4.cinemaname a")
            if cin and slug not in cin.get("href", ""):
                continue
            also = grp.select_one("p.timesalso")
            fmt = clean(also.get_text(" ")) if also else ""
            fmt = fmt.replace("Standard auditorium", "Standard").strip(" •")
            for u in grp.find_all("u"):
                ds = u.select_one("span.timesdate")
                if not ds:
                    continue
                m = re.match(r"([A-Za-z]{3})\w*\s+(\d{1,2})", clean(ds.get_text()))
                if not m or m.group(1).lower() not in MONTHS:
                    continue
                d = guess_year(MONTHS[m.group(1).lower()], int(m.group(2)))
                if not in_window(d):
                    continue
                box = u.find_next_sibling("i")
                times = []
                for t in (box.select("span.tix[data-time]") if box else []):
                    v = t["data-time"].strip()
                    if re.fullmatch(r"\d{3,4}", v):
                        v = v.zfill(4)
                        times.append(v[:2] + ":" + v[2:])
                if times:
                    rows.append({"date": d.isoformat(), "title": title, "meta": meta(rating, run),
                                 "format": fmt, "times": times, "poster": poster, "link": link})
    if not rows:
        raise RuntimeError("no showtimes found on the CinemaClock page")
    return rows


# ---------- Maynard Fine Arts (RTS ticketing pages, one per date) ----------
RTS = "https://8156.formovietickets.com:2235/"


def maynard():
    first = BeautifulSoup(get(RTS), "html.parser")
    dates = []
    for opt in first.select("select option[value]"):
        m = re.search(r"SelectedDate=(\d{8})", opt["value"])
        if m:
            d = dt.datetime.strptime(m.group(1), "%Y%m%d").date()
            if in_window(d):
                dates.append((d, opt["value"]))
    if not first.select("select option[value]"):
        raise RuntimeError("no date list on the Maynard ticket page")
    rows = []
    for d, path in dates:
        time.sleep(1.5)
        soup = BeautifulSoup(get(RTS + path), "html.parser")
        for grp in soup.select("div.showings_group"):
            b = grp.find_previous_sibling("b")
            if not b:
                continue
            parts = [clean(x) for x in b.stripped_strings]
            if not parts:
                continue
            title = nice_title(parts[0])
            info = " ".join(parts[1:])
            rm = re.search(r"\(([^)]+)\)", info)
            rating = rm.group(1) if rm else ""
            am = grp.select_one(".show_amenities")
            fmt = clean(am.get_text(" ")) if am else ""
            times = [t for t in (hm_from_ampm(a.get_text()) for a in grp.select("a.showtime, .showings span")) if t]
            if times:
                rows.append({"date": d.isoformat(), "title": title, "meta": meta(rating, runtime_text(info)),
                             "format": fmt, "times": sorted(set(times)), "poster": "", "link": ""})
    return rows


# ---------- TCAN Natick (listing, then each film's page) ----------
def tcan():
    soup = BeautifulSoup(get("https://tcan.org/event-type/movie-screenings/"), "html.parser")
    cards = soup.select("#posts-wrap a.post-wrap[href]")
    if not cards:
        raise RuntimeError("no screenings list on the TCAN page")
    rows = []
    for card in cards:
        h1 = card.find("h1")
        title = clean(h1.get_text()) if h1 else ""
        img = card.select_one(".image[style]")
        pm = re.search(r"url\(([^)]+)\)", img["style"]) if img else None
        poster = pm.group(1).strip("'\"") if pm else ""
        # Skip films whose run plainly ends before today, to keep page loads low.
        when = clean(card.select_one(".event-details").get_text(" ")) if card.select_one(".event-details") else ""
        ends = re.findall(r"([A-Z][a-z]{2}) (\d{1,2})", when)
        if ends:
            mon, day = ends[-1]
            last = guess_year(MONTHS.get(mon.lower(), 0) or 1, int(day))
            if last < TODAY:
                continue
            first_day = guess_year(MONTHS.get(ends[0][0].lower(), 0) or 1, int(ends[0][1]))
            if first_day > LAST:
                continue
        time.sleep(1.5)
        page = BeautifulSoup(get(card["href"]), "html.parser")
        main = page.find("main") or page
        text = main.get_text("\n", strip=True)
        text = text.split("Related Events")[0]
        rm = re.search(r"Rating:\s*\n\s*([^\n]+)", text)
        run = re.search(r"Runtime:\s*\n\s*([^\n]+)", text)
        m_info = meta(clean(rm.group(1)) if rm else "", runtime_text(run.group(1)) if run else "")
        by_day = {}
        for m in re.finditer(r"(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,\s+([A-Z][a-z]+)\s+(\d{1,2}),\s+(\d{4})\s*\|\s*(\d{1,2}:\d{2}\s*[ap]m)", text):
            mon = MONTHS.get(m.group(1)[:3].lower())
            if not mon:
                continue
            d = dt.date(int(m.group(3)), mon, int(m.group(2)))
            if in_window(d):
                by_day.setdefault(d, set()).add(hm_from_ampm(m.group(4)))
        for d, times in sorted(by_day.items()):
            rows.append({"date": d.isoformat(), "title": title, "meta": m_info, "format": "TCAN Cinema Room",
                         "times": sorted(times), "poster": poster, "link": card["href"]})
    return rows


# ---------- Harvard Film Archive ----------
def hfa():
    base = "https://harvardfilmarchive.org"
    soup = BeautifulSoup(get(base + "/calendar"), "html.parser")
    events = soup.select("div.event")
    if not soup.select_one("#main_calendar"):
        raise RuntimeError("no calendar on the HFA page")
    rows = []
    for ev in events:
        tm = ev.select_one(".event__time time[datetime]")
        ttl = ev.select_one(".event__title")
        if not tm or not ttl:
            continue
        m = re.match(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})", tm["datetime"])
        if not m:
            continue
        d = dt.date.fromisoformat(m.group(1))
        if not in_window(d):
            continue
        a = ev.select_one("a.event__link[href]")
        img = ev.select_one(".event__image img[src]")
        info = ev.select_one(".event__info")
        series = ev.select_one(".event__series")
        rows.append({"date": d.isoformat(), "title": clean(ttl.get_text()),
                     "meta": clean(info.get_text(" ")) if info else "",
                     "format": clean(series.get_text(" ")) if series else "",
                     "times": [m.group(2)],
                     "poster": base + img["src"] if img and img["src"].startswith("/") else "",
                     "link": base + a["href"] if a and a["href"].startswith("/") else ""})
    return rows


THEATERS = [
    ("amc-framingham", "AMC Framingham 16", "Framingham",
     "https://www.cinemaclock.com/movie-theaters/amc-dine-in-framingham-16",
     lambda: cinemaclock("amc-dine-in-framingham-16"), "CinemaClock"),
    ("tcan", "TCAN Cinema", "Center for Arts in Natick",
     "https://tcan.org/event-type/movie-screenings/", tcan, "tcan.org"),
    ("maynard", "Fine Arts Theatre", "Maynard",
     "https://www.maynardfineartstheatre.com/", maynard, "the theater's ticket site"),
    ("hfa", "Harvard Film Archive", "Cambridge",
     "https://harvardfilmarchive.org/calendar", hfa, "harvardfilmarchive.org"),
    ("showcase-dedham", "Showcase Legacy Place", "Dedham",
     "https://www.cinemaclock.com/movie-theaters/showcase-cinema-de-lux-legacy-place",
     lambda: cinemaclock("showcase-cinema-de-lux-legacy-place"), "CinemaClock"),
]


def merge(rows):
    """One row per date, title and format, with unique sorted times."""
    out = {}
    for r in rows:
        key = (r["date"], r["title"], r["format"])
        if key in out:
            out[key]["times"] = sorted(set(out[key]["times"]) | set(r["times"]))
        else:
            out[key] = dict(r, times=sorted(set(r["times"])))
    return sorted(out.values(), key=lambda r: (r["date"], r["times"][0], r["title"]))


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "showtimes/data.json"
    data = {"updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "from": TODAY.isoformat(), "to": LAST.isoformat(), "theaters": []}
    for tid, name, where, url, fn, source in THEATERS:
        entry = {"id": tid, "name": name, "where": where, "url": url, "source": source}
        try:
            entry["shows"] = merge(fn())
            entry["ok"] = True
            print("%-16s ok  %d rows" % (tid, len(entry["shows"])))
        except Exception as e:  # keep going; the page links to the theater instead
            entry["ok"] = False
            entry["shows"] = []
            entry["note"] = "I couldn't read this theater's times today."
            print("%-16s FAIL %s" % (tid, e))
        data["theaters"].append(entry)
    with open(path, "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    if not any(t["ok"] for t in data["theaters"]):
        sys.exit("no theater could be read")


if __name__ == "__main__":
    main()
