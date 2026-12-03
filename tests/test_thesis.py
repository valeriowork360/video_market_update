"""Offline checks of the author tracker (no network, no AI).  Run:  python -m tests.test_thesis"""
import os
import tempfile
from pathlib import Path

os.environ["MP_ROLE"] = "test"
os.environ["MP_SILENT"] = "1"
os.environ["GEMINI_API_KEY"] = "test"

from mp import llm, quota, thesis, watch   # noqa: E402
from mp.core import read_json, write_json   # noqa: E402

TMP = Path(tempfile.mkdtemp())
quota.STATE = TMP
thesis.DIR = TMP / "thesis"
thesis.PLAN = thesis.DIR / "plan.json"
thesis.LEDGER = thesis.DIR / "ledger.json"
thesis.TNOTES = thesis.DIR / "notes"
thesis.XLSX = thesis.DIR / "out.xlsx"
thesis.NOTES = TMP / "notes"


def note(vid, day, author="Jeremy Lefebvre Makes Money", portfolio=True):
    n = {"video_id": vid, "title": f"video {vid}", "author": author, "url": f"https://youtu.be/{vid}",
         "published": f"{day}T01:00:00+00:00", "summary": "s", "moments": [], "duration_min": 40}
    if portfolio:
        n["portfolio"] = {"moves": [], "views": [], "positions_shown": []}
    write_json(thesis.NOTES / day / f"{vid}.json", n)
    return n


def test_tracked_channels():
    assert watch.tracked({"name": "Jeremy Lefebvre Makes Money", "group": "Jeremy Lefebvre"})
    assert not watch.tracked({"name": "Jeremy Lefebvre Clips", "group": "Jeremy Lefebvre"})
    assert not watch.tracked({"name": "Jason Pizzino"})
    assert watch.tracked({"name": "Jeremy Lefebvre Clips", "group": "Jeremy Lefebvre", "_track": True})


def test_portfolio_parts_joined():
    p = watch._portfolio([{"portfolio": {"moves": [{"ticker": "AMD", "action": "buy"}], "market_view": "calm"}},
                          {"portfolio": {"moves": [{"ticker": "CAKE", "action": "trim"}, {"action": "x"}],
                                         "market_view": "null", "news_commented": ["Fed -> ignores it"]}}])
    assert [m["ticker"] for m in p["moves"]] == ["AMD", "CAKE"]
    assert p["market_view"] == "calm" and p["news_commented"] == ["Fed -> ignores it"]


def test_order_waits_for_older_plan_videos():
    note("new1", "2026-12-05")
    note("clip", "2026-12-04", author="Jeremy Lefebvre Clips")
    note("old_generic", "2026-11-01", portfolio=False)
    write_json(thesis.PLAN, {"items": [{"id": "p1", "published": "2026-11-20"}]})
    led = thesis.blank()
    assert thesis.candidates(led) == []                     # p1 not read yet: the new video waits
    write_json(thesis.TNOTES / "p1.json", {"video_id": "p1", "published": "2026-11-20T00:00:00+00:00",
                                           "author": "Jeremy Lefebvre Clips", "title": "p1"})
    write_json(thesis.PLAN, {"items": [{"id": "p1", "published": "2026-11-20", "status": "done"}]})
    got = [n["video_id"] for n in thesis.candidates(led)]
    assert got == ["p1", "new1"], got                       # oldest first, clips and generic notes out


def test_apply_and_excel():
    answers = [
        {"trades": [{"ticker": "amd", "action": "buy", "quantity": "100", "price": "$150", "reason": "cheap"}],
         "tickers": [{"ticker": "AMD", "status": "owned", "stance": "Buy", "thesis": "AI share", "shares": 100}],
         "changes": [], "market_view": "Correction is a gift", "digest_it": "Compra AMD."},
        {"trades": [{"ticker": "AMD", "action": "trim", "quantity": 40, "reason": "too fast"}],
         "tickers": [{"ticker": "AMD", "stance": "hold", "thesis": None, "shares": 60}],
         "changes": [{"ticker": "AMD", "before": "buy", "after": "hold", "why": "ran too fast"}],
         "market_view": None, "digest_it": "Riduce AMD."}]
    calls = []

    def fake_ask(task, make_prompt, **k):
        calls.append(make_prompt(400_000))
        return answers[len(calls) - 1], {"model": "fake"}
    llm.ask, real = fake_ask, llm.ask
    try:
        led = thesis.blank()
        thesis.apply(led, note("a", "2026-11-10"))
        thesis.apply(led, note("b", "2026-11-12"))
    finally:
        llm.ask = real
    r = led["tickers"]["AMD"]
    assert r["stance"] == "hold" and r["thesis"] == "AI share" and r["shares"] == 60, r
    assert [h["stance"] for h in r["history"]] == ["buy", "hold"]
    assert [t["action"] for t in led["trades"]] == ["buy", "trim"] and led["trades"][0]["price"] == 150
    assert led["changes"][0]["after"] == "hold" and led["applied"] == ["a", "b"]
    assert "AMD: owned, buy" in calls[1] and "AMD buy 100" in calls[1]   # the 2nd video sees the 1st
    thesis.excel(led)
    from openpyxl import load_workbook
    wb = load_workbook(thesis.XLSX)
    assert wb.sheetnames == ["Posizioni e tesi", "Movimenti", "Cambi di idea", "Visione del mercato",
                             "Video analizzati"]
    assert wb["Posizioni e tesi"]["A2"].value == "AMD" and wb["Movimenti"].max_row == 3


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("tutto ok")
