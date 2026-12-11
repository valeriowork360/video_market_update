#!/usr/bin/env python3
"""Decides what is due right now. Standard library only, so a tick with nothing to do costs seconds.

GitHub's scheduler is often hours late and skips runs, so nothing here depends on *which*
cron slot fired: every tick looks at the clock and at what has already been done.

Prints GitHub step outputs:  work, collect, produce (daily|weekly|''), day
"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def setting(text, key, default):
    m = re.search(rf"^\s*{key}:\s*\"?([^\"#\n]+?)\"?\s*(?:#.*)?$", text, re.M)
    return m.group(1).strip() if m else default


def load(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def hhmm(s):
    h, m = s.split(":")
    return int(h), int(m)


def age_minutes(iso, now):
    try:
        t = datetime.fromisoformat(iso)
        return (now - t).total_seconds() / 60
    except Exception:
        return 10 ** 9


def complete(produced, key, langs):
    rec = produced.get(key, {}).get("langs", {})
    return all(rec.get(l, {}).get("long") and rec.get(l, {}).get("social") for l in langs)


def decide(now_utc, cfg_text, clock, produced, queue_len=0):
    tz = ZoneInfo(setting(cfg_text, "timezone", "Europe/Rome"))
    langs = [x.strip() for x in setting(cfg_text, "languages", "[it, en]").strip("[]").split(",")]
    every = float(setting(cfg_text, "collect_every_hours", "4"))
    late = float(setting(cfg_text, "late_hours", "9"))
    now = now_utc.astimezone(tz)
    out = {"collect": False, "produce": "", "day": "", "upload": queue_len > 0}
    retry_ok = age_minutes(clock.get("last_produce_try", ""), now_utc) >= 40

    def window(day, at, key=""):
        """True if `now` is between that day's start time and start + late hours.

        A production that already delivered something but is not finished gets longer
        (30 hours): the scheduler can be hours late, and a half-delivered edition must
        always be completed.
        """
        h, m = hhmm(at)
        start = datetime(day.year, day.month, day.day, h, m, tzinfo=tz)
        started = any(v.get("long") for v in produced.get(key, {}).get("langs", {}).values())
        return start <= now <= start + timedelta(hours=30 if started else late)

    # daily: today's window, or yesterday's if we are still inside its late tail
    for day in (now.date(), now.date() - timedelta(days=1)):
        key = f"{day}_daily"
        if window(day, setting(cfg_text, "daily_time", "17:30"), key):
            if not complete(produced, key, langs):
                if retry_ok:
                    out.update(produce="daily", day=str(day))
                break
    # weekly: only once the daily of that moment is out of the way
    if not out["produce"]:
        wd = DAYS.index(setting(cfg_text, "weekly_day", "sunday").lower())
        for day in (now.date(), now.date() - timedelta(days=1)):
            key = f"{day}_weekly"
            if day.weekday() == wd and window(day, setting(cfg_text, "weekly_time", "19:00"), key):
                if not complete(produced, key, langs):
                    if retry_ok:
                        out.update(produce="weekly", day=str(day))
                    break
    since_ok = age_minutes(clock.get("last_collect_ok", ""), now_utc)
    since_try = age_minutes(clock.get("last_collect_try", ""), now_utc)
    if since_try >= 40 and (since_ok >= every * 60 - 10 or (out["produce"] == "daily" and since_ok >= 90)):
        out["collect"] = True
    out["work"] = bool(out["collect"] or out["produce"] or out["upload"])
    return out


def channel_slugs():
    out = []
    for f in sorted((ROOT / "channels").glob("*/channel.yaml")):
        if f.parent.name.startswith("_"):
            continue
        if setting(f.read_text(encoding="utf-8"), "enabled", "true").lower() != "false":
            out.append(f.parent.name)
    return out


def for_channel(slug, now_utc):
    text = (ROOT / "channels" / slug / "channel.yaml").read_text(encoding="utf-8") + "\n" + \
        (ROOT / "config.yaml").read_text(encoding="utf-8")
    base = ROOT / "data" / slug / "state"
    q = load(base / "yt_queue.json", {})
    tz = ZoneInfo(setting(text, "timezone", "Europe/Rome"))
    day = now_utc.astimezone(tz).strftime("%Y-%m-%d")
    cap = int(setting(text, "max_uploads_per_day", setting(text, "shorts_per_day", "3")))
    waiting = 0
    for lang in {i.get("lang") for i in q.get("items", [])}:
        until = q.get("blocked", {}).get(lang, "")
        blocked = bool(until) and age_minutes(until, now_utc) < 0          # a block still in the future
        if not blocked and q.get("uploaded", {}).get(f"{day}:{lang}", 0) < cap:
            waiting += 1
    d = decide(now_utc, text, load(base / "clock.json", {}), load(base / "produced.json", {}), waiting)
    d["slug"] = slug
    return d


if __name__ == "__main__":
    # one line of JSON for the workflow matrix: the channels that have something to do right now
    now_utc = datetime.now(timezone.utc)
    todo = [d for d in (for_channel(s, now_utc) for s in channel_slugs()) if d["work"]]
    print("matrix=" + json.dumps({"include": todo}))
    print("any=" + ("true" if todo else "false"))
    print(f"decisione: {todo}", file=sys.stderr)
