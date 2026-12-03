#!/usr/bin/env python3
"""Chooses which past videos build the starting picture of the tracked author (config.yaml > thesis).

Rule (config.yaml > thesis > backfill):
  - last `recent_days` days: every long video of his channels (Clips excluded)
  - before that, for `weeks` weeks: one video per week, taking his channels in turn;
    two in a turbulent week (Nasdaq moved more than X% or VIX above Y)
  - in each week, titles that speak of his own trades or portfolio come first

Needs yt-dlp (not used by the bot):  pip install yt-dlp yfinance
Run once:  python scripts/thesis_plan.py   -> writes data/thesis/plan.json (commit it)
"""
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mp.core import CFG, DATA, log, read_json, write_json   # noqa: E402
from mp import youtube                                       # noqa: E402

T = CFG["thesis"]
B = T["backfill"]
OUT = DATA / "thesis"
CATALOG = OUT / "catalog.json"           # cache: id -> exact date, so a rerun is fast
PRIORITY = re.compile(r"\b(bought|buy|buying|sold|sell|selling|portfolio|spent|load|own|out|"
                      r"position|trim|new stock)\b", re.I)


def channels():
    seen, out = set(), []
    for ch in CFG["channels"]:
        if (ch.get("group") or ch["name"]) != T["group"] or ch["name"] in T.get("skip_channels", []):
            continue
        cid = youtube.channel_id(ch)
        if cid and cid not in seen:          # two config entries can point to the same channel
            seen.add(cid)
            out.append((ch, cid))
    return out


def listing(cid, since):
    """Ids, titles and lengths of the channel (newest first) with exact upload dates."""
    import yt_dlp
    cat = read_json(CATALOG, {}) or {}
    flat = {"quiet": True, "extract_flat": True, "playlistend": 120,
            "extractor_args": {"youtubetab": {"approximate_date": [""]}}}
    vids = []
    with yt_dlp.YoutubeDL(flat) as y:
        for tab in ("videos", "streams"):
            try:
                info = y.extract_info(f"https://www.youtube.com/channel/{cid}/{tab}", download=False)
            except Exception as e:
                log(f"  {cid}/{tab}: {str(e)[:80]}")
                continue
            for e in info.get("entries") or []:
                ts = e.get("timestamp")
                approx = e.get("upload_date") or (datetime.utcfromtimestamp(ts).strftime("%Y%m%d") if ts else "0")
                if approx < (since - timedelta(days=40)).strftime("%Y%m%d"):
                    continue
                vids.append({"id": e["id"], "title": e.get("title") or "", "duration": e.get("duration") or 0})
    full = {"quiet": True, "skip_download": True, "ignore_no_formats_error": True,
            "extractor_args": {"youtube": {"player_client": ["mweb"]}}, "sleep_interval_requests": 1}
    with yt_dlp.YoutubeDL(full) as y:
        for v in vids:
            if v["id"] not in cat:
                try:
                    cat[v["id"]] = y.extract_info(f"https://youtu.be/{v['id']}", download=False).get("upload_date")
                except Exception as e:
                    log(f"  data di {v['id']} non trovata: {str(e)[:60]}")
                    continue
            v["date"] = cat.get(v["id"])
    write_json(CATALOG, cat)
    return [v for v in vids if v.get("date") and v["date"] >= since.strftime("%Y%m%d")]


def extra(vid):
    import yt_dlp
    opts = {"quiet": True, "skip_download": True, "ignore_no_formats_error": True,
            "extractor_args": {"youtube": {"player_client": ["mweb"]}}}
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            i = y.extract_info(f"https://youtu.be/{vid}", download=False)
        names = {youtube.channel_id(c): c["name"] for c in CFG["channels"]}
        return {"id": vid, "title": i.get("title") or "", "duration": i.get("duration") or 0,
                "date": i.get("upload_date") or "", "channel": names.get(i.get("channel_id"), i.get("channel") or "")}
    except Exception as e:
        log(f"  video {vid} non letto: {str(e)[:60]}")
        return {"id": vid, "title": "", "duration": 0, "date": "", "channel": ""}


def turbulent_weeks(start):
    """Monday (YYYY-MM-DD) -> reason, for weeks with a big Nasdaq move or a VIX spike."""
    out = {}
    try:
        import yfinance as yf
        nq = yf.download("^IXIC", start=str(start - timedelta(days=7)), interval="1wk",
                         progress=False, auto_adjust=True)["Close"].squeeze().pct_change() * 100
        vix = yf.download("^VIX", start=str(start), interval="1wk", progress=False)["High"].squeeze()
        for d, ch in nq.items():
            if abs(ch) >= B["extra_if_nasdaq_move_pct"]:
                out[str(d.date())] = f"Nasdaq {ch:+.1f}% in settimana"
        for d, hi in vix.items():
            if hi >= B["extra_if_vix_above"] and str(d.date()) not in out:
                out[str(d.date())] = f"VIX fino a {hi:.0f}"
    except Exception as e:
        log(f"  prezzi non disponibili ({str(e)[:80]}): un video per ogni settimana")
    return out


def score(v):
    return (1 if PRIORITY.search(v["title"]) else 0) * 100 + min(v["duration"] / 60, 60)


def build(today=None):
    today = today or date.today()
    recent_from = today - timedelta(days=B["recent_days"])
    first_monday = recent_from - timedelta(days=recent_from.weekday()) - timedelta(weeks=B["weeks"])
    chans = channels()
    pool = []
    for ch, cid in chans:
        for v in listing(cid, first_monday):
            v.update(channel=ch["name"], cid=cid)
            pool.append(v)
    log(f"  {len(pool)} video trovati dal {first_monday}")
    hot = turbulent_weeks(first_monday)
    day = lambda v: datetime.strptime(v["date"], "%Y%m%d").date()   # noqa: E731
    items = []
    for v in pool:
        if day(v) >= recent_from:
            items.append({**v, "reason": f"ultimi {B['recent_days']} giorni"})
    week, i = first_monday, 0
    while week < recent_from:
        end = min(week + timedelta(days=7), recent_from)
        inside = [v for v in pool if week <= day(v) < end]
        turn = chans[i % len(chans)][1] if chans else None
        mine = sorted([v for v in inside if v["cid"] == turn], key=score, reverse=True)
        rest = sorted([v for v in inside if v["cid"] != turn], key=score, reverse=True)
        # his turn, unless that channel only has a weak pick this week (no trade/portfolio in the
        # title and short) while the other one has a clearly better video
        if mine and (not rest or score(mine[0]) >= score(rest[0]) - 30):
            picks = mine[:1]
        else:
            picks, mine, rest = rest[:1], [], rest[1:] + mine
            rest = sorted(rest, key=score, reverse=True)
            mine = []
        if picks and str(week) in hot:
            left = sorted([v for v in inside if v["id"] != picks[0]["id"] and v["date"] != picks[0]["date"]],
                          key=lambda v: (v["cid"] != picks[0]["cid"], score(v)), reverse=True)
            picks += left[:1]
        for n, v in enumerate(picks):
            why = f"settimana del {week:%d/%m}"
            if n == 1:
                why += f", seconda scelta: {hot[str(week)]}"
            items.append({**v, "reason": why})
        week, i = end, i + 1
    for vid in B.get("extra_videos") or []:
        if vid not in {x["id"] for x in items}:
            items.append({**extra(vid), "reason": "aggiunto a mano (config.yaml > extra_videos)"})
    for x in items:
        x.pop("cid", None)
        x["published"] = f"{x['date'][:4]}-{x['date'][4:6]}-{x['date'][6:]}" if x.get("date") else ""
        x.pop("date", None)
    items.sort(key=lambda x: x["published"] or "9")
    return {"built_at": str(today), "from": str(first_monday), "items": items}


if __name__ == "__main__":
    plan = build()
    old = read_json(OUT / "plan.json", {}) or {}
    done = {x["id"]: x for x in old.get("items", []) if x.get("status")}
    for x in plan["items"]:
        if x["id"] in done:
            x["status"] = done[x["id"]]["status"]
    write_json(OUT / "plan.json", plan)
    hours = sum(min(x["duration"], CFG["video"]["max_minutes"] * 60) for x in plan["items"]) / 3600
    log(f"Piano: {len(plan['items'])} video, ~{hours:.0f} ore di video")
    for x in plan["items"]:
        log(f"  {x['published']}  {x['channel'][:22]:22}  {x['duration'] // 60:4} min  {x['title'][:55]}  ({x['reason']})")
