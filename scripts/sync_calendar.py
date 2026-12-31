"""把 Google 行事曆中標記「【公開】」的活動寫進 events.json。

只輸出名稱、日期時間、地點；日曆裡的說明、與會者等欄位一律不輸出。
還沒有任何活動加上標記時，保留 events.json 原本的內容（live 為 false）。
"""
import json
import os
import re
import sys
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr

ICS = "https://calendar.google.com/calendar/ical/jcitheport%40gmail.com/public/basic.ics"
OUT = os.path.join(os.path.dirname(__file__), "..", "events.json")
TZ = ZoneInfo("Asia/Taipei")
DAYS = 365
PUBLIC = re.compile(r"[【\[]\s*公開\s*[】\]]")
STAR = re.compile(r"[【\[]\s*主打\s*[】\]]")


def lines(text):
    return re.sub(r"\r?\n[ \t]", "", text).splitlines()


def unescape(v):
    return re.sub(r"\\(.)", lambda m: "\n" if m[1] in "nN" else m[1], v).strip()


def parse(text):
    events, cur, nested = [], None, 0
    for line in lines(text):
        if line == "BEGIN:VEVENT":
            cur, nested = {"EXDATE": [], "RDATE": []}, 0
        elif line == "END:VEVENT" and cur is not None:
            events.append(cur)
            cur = None
        elif cur is not None and line.startswith("BEGIN:"):
            nested += 1
        elif cur is not None and line.startswith("END:"):
            nested -= 1
        elif cur is not None and not nested and ":" in line:
            m = re.match(r'((?:[^:"]|"[^"]*")+):(.*)$', line)
            if not m:
                continue
            name, *params = m[1].split(";")
            p = dict(x.split("=", 1) for x in params if "=" in x)
            if name in ("EXDATE", "RDATE"):
                cur[name] += [when(v, p) for v in m[2].split(",")]
            elif name in ("DTSTART", "DTEND", "RECURRENCE-ID"):
                cur[name] = when(m[2], p)
            else:
                cur[name] = m[2]
    return events


def when(v, p):
    """全天活動回傳 date，其他回傳帶時區的 datetime。"""
    if len(v) == 8:
        return datetime.strptime(v, "%Y%m%d").date()
    if v.endswith("Z"):
        return datetime.strptime(v, "%Y%m%dT%H%M%SZ").replace(tzinfo=ZoneInfo("UTC"))
    zone = ZoneInfo(p["TZID"].strip('"')) if "TZID" in p else TZ
    return datetime.strptime(v, "%Y%m%dT%H%M%S").replace(tzinfo=zone)


def key(d):
    return d.isoformat() if not isinstance(d, datetime) else d.astimezone(ZoneInfo("UTC")).isoformat()


def day(d):
    return d.astimezone(TZ).date() if isinstance(d, datetime) else d


def starts(ev, lo, hi):
    s = ev["DTSTART"]
    if "RRULE" not in ev:
        return [s] + ev["RDATE"]
    timed = isinstance(s, datetime)
    # 以活動當地時間展開，避免日光節約時間造成偏移
    naive = s.replace(tzinfo=None) if timed else datetime(s.year, s.month, s.day)
    rule = ev["RRULE"]
    m = re.search(r"UNTIL=(\d{8})(T\d{6}Z)?", rule)
    if m:
        u = when(m[1] + (m[2] or ""), {})
        if timed and isinstance(u, datetime):
            u = u.astimezone(s.tzinfo).replace(tzinfo=None)
        else:
            u = datetime(u.year, u.month, u.day, 23, 59, 59)
        rule = rule.replace(m[0], "UNTIL=" + u.strftime("%Y%m%dT%H%M%S"))
    a = datetime(lo.year, lo.month, lo.day) - timedelta(days=2)
    b = datetime(hi.year, hi.month, hi.day) + timedelta(days=2)
    found = rrulestr(rule, dtstart=naive).between(a, b, inc=True)
    return [x.replace(tzinfo=s.tzinfo) if timed else x.date() for x in found] + ev["RDATE"]


def kind(t):
    if re.search("課程|講習|培訓|講座|工作坊", t):
        return "課程"
    if "交接" in t and not re.search("理事長|總會長|巨港", t):
        return "友會"
    if re.search("交接|典禮|晚會|週年|周年", t):
        return "典禮"
    if re.search("會議|理事會|監事會|聯席會|籌備", t):
        return "會議"
    return "活動"


def build(text, today):
    """回傳 (曾經有任何標記, 未來活動清單)。"""
    evs = parse(text)
    moved = {(e.get("UID"), key(e["RECURRENCE-ID"])) for e in evs if "RECURRENCE-ID" in e}
    hi, out, tagged = today + timedelta(days=DAYS), [], False
    for e in evs:
        title = unescape(e.get("SUMMARY", ""))
        if not PUBLIC.search(title) or "DTSTART" not in e:
            continue
        tagged = True
        if e.get("STATUS") == "CANCELLED":
            continue
        star = bool(STAR.search(title))
        title = re.sub(r"\s+", " ", STAR.sub("", PUBLIC.sub("", title))).strip()
        s0 = e["DTSTART"]
        timed = isinstance(s0, datetime)
        length = e["DTEND"] - s0 if "DTEND" in e else timedelta(0 if timed else 1)
        skip = {key(x) for x in e["EXDATE"]}
        loc = [x.strip() for x in unescape(e.get("LOCATION", "")).replace("\n", ",").split(",") if x.strip()]
        for s in [s0] if "RECURRENCE-ID" in e else starts(e, today, hi):
            if key(s) in skip or ("RECURRENCE-ID" not in e and (e.get("UID"), key(s)) in moved):
                continue
            end = s + length
            last = day(end - timedelta(seconds=1)) if timed and length else day(end) if timed else end - timedelta(days=1)
            last = max(last, day(s))
            if last < today or day(s) > hi:
                continue
            out.append({
                "date": day(s).isoformat(),
                "endDate": last.isoformat(),
                "start": s.astimezone(TZ).strftime("%H:%M") if timed else "",
                "end": end.astimezone(TZ).strftime("%H:%M") if timed and length else "",
                "title": title,
                "place": loc[0] if loc else "",
                "address": re.sub(r"^(\d{3,6})?\s*台灣", "", " ".join(loc[1:])).strip(),
                "type": kind(title),
                "featured": star,
            })
    seen, uniq = set(), []
    for x in sorted(out, key=lambda x: (x["date"], x["start"], x["title"])):
        k = (x["date"], x["start"], x["title"])
        if k not in seen:
            seen.add(k)
            uniq.append(x)
    return tagged, uniq


def main():
    now = datetime.now(TZ)
    with open(OUT, encoding="utf-8") as f:
        old = json.load(f)
    req = urllib.request.Request(ICS, headers={"User-Agent": "jci-the-port-website-sync"})
    with urllib.request.urlopen(req, timeout=60) as r:
        text = r.read().decode("utf-8")
    if "BEGIN:VCALENDAR" not in text or "END:VCALENDAR" not in text:
        sys.exit("讀到的內容不是完整的行事曆，這次不更新")
    tagged, events = build(text, now.date())
    print(f"行事曆共 {text.count('BEGIN:VEVENT')} 筆，未來一年公開活動 {len(events)} 場")
    if not tagged and not old["live"]:
        print("還沒有任何活動標記【公開】，保留原本的活動")
        return
    age = now - datetime.fromisoformat(old["updated"])
    if old["live"] and events == old["events"] and age < timedelta(days=20):
        print("活動沒有變動")
        return
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"live": True, "updated": now.isoformat(timespec="minutes"), "events": events}, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("已更新 events.json")


if __name__ == "__main__":
    main()
