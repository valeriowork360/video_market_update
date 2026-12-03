"""What one author thinks and does with his own money, video after video (config.yaml > thesis).

After every collection:
  1. Storico: watches a few past videos from data/thesis/plan.json, with the hours left over
     by the normal collection (oldest first).
  2. Aggiornamento: every new note of the author (the collection already reads them, so they
     cost no extra video hours) is compared with the record built so far. The newest video
     always wins, but every change of mind is kept with its reason.
  3. Consegna: data/thesis/<file>.xlsx in the repository, a Telegram message per video with
     what changed, and the Excel file on Telegram once a week.

Videos are applied strictly in date order: a new video waits until the older videos of the
starting picture are done, so a change is always measured against what came before it.
Run with:  python -m mp.thesis
"""
import os
import sys
import traceback
from datetime import datetime, timedelta

os.environ.setdefault("MP_ROLE", "thesis")

from . import llm, quota, telegram, watch, youtube   # noqa: E402
from .core import CFG, DATA, NOTES, TZ, UTC, clean, log, now, parse_iso, read_json, write_json  # noqa: E402

T = CFG.get("thesis") or {}
B = T.get("backfill") or {}
DIR = DATA / "thesis"
PLAN = DIR / "plan.json"
LEDGER = DIR / "ledger.json"
TNOTES = DIR / "notes"
XLSX = DIR / T.get("file_name", "portafoglio.xlsx")
FINAL = ("done", "gave_up")
ACTION_IT = {"buy": "Acquisto", "add": "Aumento", "trim": "Riduzione", "sell": "Vendita",
             "sell_all": "Vendita totale", "short": "Short", "options": "Opzioni"}
STANCE_IT = {"strong buy": "Molto positivo", "buy": "Positivo", "hold": "Tenere", "cautious": "Prudente",
             "sell": "Negativo", "avoid": "Da evitare"}
STATUS_IT = {"owned": "In portafoglio", "sold": "Venduto", "watching": "In osservazione", "avoid": "Evitato"}

UPDATE = """You keep the record of what the investor and YouTuber "{author}" THINKS and DOES with his
own money, built video after video. Below is the record so far and the notes of his NEW video
published on {date}. Update the record.

Rules:
- The new video is the most recent truth. When he now says something different from the record,
  the new view replaces the old one and you log the change in "changes" with HIS reason.
- "trades": only trades that are NEW in this video. A trade already listed in RECENT TRADES (same
  ticker and direction in the last ~10 days) or marked "earlier (re-told)" is not new.
- "tickers": only the tickers this video adds or changes. Keep the fields you do not know as null:
  they will keep their old value. status: "owned" (he holds it), "sold" (he exited), "watching"
  (he likes it but does not own it), "avoid".
- "changes": a real change compared with the record: a different stance, a new position, a full
  exit, a new target or a different market view. Not a repetition of the same idea. Empty when the
  record is empty (first video).
- News clips, TV segments and other people's opinions shown in the video are NOT his view.
- Use only what is in the notes. Never invent numbers.

RECORD SO FAR (tickers):
{tickers}

RECENT TRADES:
{trades}

HIS LAST MARKET VIEW: {market}

NEW VIDEO - "{title}" ({channel}, {date}):
{note}

Return ONE JSON object:
{{
 "trades": [{{"ticker": "AMD", "action": "buy|add|trim|sell|sell_all|short|options", "quantity": null,
             "price": null, "amount_usd": null, "reason": "his reason, 1 sentence", "source": "shown|said"}}],
 "tickers": [{{"ticker": "AMD", "name": "Advanced Micro Devices", "status": "owned|sold|watching|avoid",
              "stance": "strong buy|buy|hold|cautious|sell|avoid", "thesis": "his reasons now, 1-2 sentences",
              "target": null, "horizon": null, "risks": null, "plan": "his next move, or null",
              "shares": null, "avg_cost": null, "weight_pct": null}}],
 "changes": [{{"ticker": "AMD or MARKET", "before": "what the record said", "after": "what he says now",
              "why": "his reason"}}],
 "market_view": "his overall view of the market now, 1-2 sentences, or null",
 "digest_it": "3-5 frasi in italiano semplice: cosa pensa ora, cosa ha fatto con i suoi soldi e cosa e' cambiato rispetto ai video precedenti"
}}"""


# ---------------------------------------------------------------- helpers
def channels():
    """Names of the author's channels we follow (Clips and the like excluded)."""
    return {c["name"] for c in CFG["channels"]
            if (c.get("group") or c["name"]) == T.get("group") and c["name"] not in (T.get("skip_channels") or [])}


def blank():
    return {"tickers": {}, "trades": [], "changes": [], "market": [], "videos": [], "applied": [], "meta": {}}


def when(note):
    return parse_iso(note.get("published")) or parse_iso(note.get("analysed_at")) or now()


def _num(x):
    try:
        if x in (None, "", "null"):
            return None
        return float(str(x).replace(",", "").replace("$", "").replace("%", ""))
    except Exception:
        return None


def _txt(x):
    s = clean(x or "")
    return "" if s.lower() in ("null", "none", "n/a") else s


# ---------------------------------------------------------------- 1. storico
def _seconds_today():
    return quota._mine().get("video_seconds", 0)


def backfill():
    """Watch the next past videos of the plan. Returns (done_now, still_to_do)."""
    plan = read_json(PLAN, {}) or {}
    items = sorted(plan.get("items", []), key=lambda x: x.get("published") or "9")
    todo = [x for x in items if x.get("status") not in FINAL]
    if not todo:
        return 0, 0
    cap = CFG["video"]["daily_hours_cap"] * 3600
    allowed = min(B.get("hours_per_day", 4) * 3600 - _seconds_today(),
                  cap - B.get("reserve_hours", 3) * 3600 - quota.video_seconds())
    by_name = {c["name"]: c for c in CFG["channels"]}
    live = {}
    for f in NOTES.glob("*/*.json"):
        n = read_json(f, {}) or {}
        if isinstance(n.get("portfolio"), dict):
            live[n.get("video_id")] = n
    done = 0
    for x in todo:
        if live.get(x["id"]):                      # the collection already read it with the extra block
            write_json(TNOTES / f"{x['id']}.json", live[x["id"]])
            x["status"] = "done"
            continue
        if done >= B.get("videos_per_run", 3):
            break
        cost = min(x.get("duration") or 45 * 60, CFG["video"]["max_minutes"] * 60)
        if cost > allowed:
            log(f"  storico: ore di oggi finite ({allowed / 3600:.1f}h libere, ne servono {cost / 3600:.1f})")
            break
        ch = dict(by_name.get(x.get("channel")) or {"name": x.get("channel") or T["group"], "group": T["group"]})
        ch["_track"] = True
        pub = parse_iso(x.get("published") + "T12:00:00+00:00") if x.get("published") else None
        v = {"id": x["id"], "url": f"https://www.youtube.com/watch?v={x['id']}", "duration": x.get("duration"),
             "published": pub, "title": youtube.original_title(x["id"], x.get("title")) or x.get("title") or ""}
        log(f"  storico: {x.get('published')} \"{v['title'][:60]}\" ({(x.get('duration') or 0) // 60} min)")
        before = _seconds_today()
        try:
            note = watch.analyse(v, ch)
        except llm.KeyProblem:
            raise
        except Exception as e:
            x["attempts"] = x.get("attempts", 0) + 1
            x["last_error"] = str(e)[:200]
            log(f"    rimandato: {x['last_error']}")
            if x["attempts"] >= 4:
                x["status"] = "gave_up"
            if isinstance(e, llm.LLMError) and not llm.chain("watch"):
                break
            continue
        finally:
            allowed -= max(0, _seconds_today() - before)
            write_json(PLAN, {**plan, "items": items})
        write_json(TNOTES / f"{x['id']}.json", note)
        x["status"] = "done"
        x.pop("last_error", None)
        done += 1
        write_json(PLAN, {**plan, "items": items})
    write_json(PLAN, {**plan, "items": items})
    return done, len([x for x in items if x.get("status") not in FINAL])


# ---------------------------------------------------------------- 2. aggiornamento
def candidates(led):
    """Notes not applied yet, oldest first, that can be applied now."""
    names = channels()
    notes = {}
    for f in NOTES.glob("*/*.json"):
        n = read_json(f, {}) or {}
        if n.get("author") in names and isinstance(n.get("portfolio"), dict):
            notes[n["video_id"]] = n
    for f in TNOTES.glob("*.json"):
        n = read_json(f, {}) or {}
        if n.get("video_id"):
            n["_backfill"] = True
            notes[n["video_id"]] = n
    plan = read_json(PLAN, {}) or {}
    waiting = [parse_iso(x["published"] + "T00:00:00+00:00") for x in plan.get("items", [])
               if x.get("status") not in FINAL and x.get("published")]
    barrier = min(waiting) if waiting else None
    gap = timedelta(hours=T.get("min_hours_between_videos", 0) or 0)
    last = parse_iso(led["meta"].get("last_live_at"))
    out = []
    for vid, n in sorted(notes.items(), key=lambda kv: when(kv[1])):
        if vid in led["applied"]:
            continue
        if barrier and when(n) >= barrier:
            break                                   # an older video of the plan is still missing
        if gap and not n.get("_backfill") and last and when(n) - last < gap:
            led["applied"].append(vid)              # too close to the previous one: skipped on purpose
            continue
        out.append(n)
        if not n.get("_backfill"):
            last = when(n)
    return out


def _record_text(led):
    rows = []
    for t, r in sorted(led["tickers"].items(), key=lambda kv: kv[1].get("updated", ""), reverse=True)[:60]:
        bits = [f"{t}: {r.get('status') or '?'}, {r.get('stance') or '?'}"]
        if r.get("shares"):
            bits.append(f"{r['shares']:g} shares")
        if r.get("target"):
            bits.append(f"target {r['target']}")
        bits.append(f"since {r.get('updated', '')[:10]}")
        rows.append("- " + ", ".join(bits) + f" | {(r.get('thesis') or '')[:220]}")
    return "\n".join(rows) or "(empty: this is the first video)"


def _trades_text(led, day):
    cut = (day - timedelta(days=14)).strftime("%Y-%m-%d")
    rows = [f"- {t['date']} {t['ticker']} {t['action']} {t.get('quantity') or ''} {t.get('reason', '')[:100]}"
            for t in led["trades"] if t["date"] >= cut]
    return "\n".join(rows[-25:]) or "(none)"


def _note_text(n):
    keep = {k: n.get(k) for k in ("summary", "author_tone", "key_points", "predictions", "portfolio")}
    keep["moments"] = [{k: m.get(k) for k in ("timestamp", "topic", "claim", "details", "conclusion") if m.get(k)}
                       for m in (n.get("moments") or [])][:20]
    import json
    return json.dumps(keep, ensure_ascii=False)


def apply(led, n):
    """Ask the AI what this video changes, then write it into the record. Returns the update."""
    day = when(n)
    d = day.astimezone(TZ).strftime("%Y-%m-%d")
    market = led["market"][-1]["view"] if led["market"] else "(unknown)"

    def prompt(limit):
        body = _note_text(n)
        return UPDATE.format(author=T["group"], date=d, tickers=_record_text(led)[:limit // 3],
                             trades=_trades_text(led, day), market=market, title=n.get("title", ""),
                             channel=n.get("author", ""), note=body[:max(3000, limit // 2)])
    up, meta = llm.ask("write", prompt, temperature=0.2, patience=1)
    src = {"video": n["video_id"], "title": n.get("title", ""), "url": n.get("url", "")}
    for t in up.get("trades") or []:
        if not isinstance(t, dict) or not _txt(t.get("ticker")):
            continue
        led["trades"].append({"date": d, "ticker": _txt(t["ticker"]).upper(), "action": _txt(t.get("action")).lower(),
                              "quantity": _num(t.get("quantity")), "price": _num(t.get("price")),
                              "amount_usd": _num(t.get("amount_usd")), "reason": _txt(t.get("reason")),
                              "source": _txt(t.get("source")), **src})
    for t in up.get("tickers") or []:
        if not isinstance(t, dict) or not _txt(t.get("ticker")):
            continue
        key = _txt(t["ticker"]).upper()
        r = led["tickers"].setdefault(key, {"first_seen": d, "history": []})
        for k in ("name", "status", "stance", "thesis", "target", "horizon", "risks", "plan"):
            v = _txt(t.get(k))
            if v:
                r[k] = v.lower() if k in ("status", "stance") else v
        for k in ("shares", "avg_cost", "weight_pct"):
            v = _num(t.get(k))
            if v is not None:
                r[k] = v
        r["updated"] = d
        r["video"] = n["video_id"]
        r["url"] = n.get("url", "")
        if not r["history"] or r["history"][-1].get("stance") != r.get("stance"):
            r["history"].append({"date": d, "stance": r.get("stance"), "status": r.get("status")})
    for c in up.get("changes") or []:
        if isinstance(c, dict) and _txt(c.get("after")):
            led["changes"].append({"date": d, "ticker": _txt(c.get("ticker")).upper() or "MARKET",
                                   "before": _txt(c.get("before")), "after": _txt(c.get("after")),
                                   "why": _txt(c.get("why")), **src})
    if _txt(up.get("market_view")):
        led["market"].append({"date": d, "view": _txt(up["market_view"]), **src})
    led["videos"].append({"date": d, "channel": n.get("author", ""), "minutes": n.get("duration_min"),
                          "digest_it": _txt(up.get("digest_it")), "backfill": bool(n.get("_backfill")),
                          "model": meta.get("model", ""), **src})
    led["applied"].append(n["video_id"])
    return up


# ---------------------------------------------------------------- 3. consegna
def excel(led):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    head = PatternFill("solid", fgColor="1F2A36")

    def sheet(title, cols, rows, widths, first=False):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(cols)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = head
            c.alignment = Alignment(vertical="center", wrap_text=True)
        for r in rows:
            ws.append(r)
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(vertical="top", wrap_text=True)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        return ws

    order = {"owned": 0, "watching": 1, "sold": 2, "avoid": 3}
    tick = sorted(led["tickers"].items(), key=lambda kv: (order.get(kv[1].get("status"), 4), kv[0]))
    sheet("Posizioni e tesi",
          ["Ticker", "Nome", "Stato", "Giudizio", "Tesi attuale", "Obiettivo", "Orizzonte", "Rischi",
           "Prossima mossa", "Azioni", "Prezzo medio $", "Peso %", "Visto la prima volta", "Aggiornato il",
           "Giudizio nel tempo"],
          [[t, r.get("name", ""), STATUS_IT.get(r.get("status"), r.get("status", "")),
            STANCE_IT.get(r.get("stance"), r.get("stance", "")), r.get("thesis", ""), r.get("target", ""),
            r.get("horizon", ""), r.get("risks", ""), r.get("plan", ""), r.get("shares"), r.get("avg_cost"),
            r.get("weight_pct"), r.get("first_seen", ""), r.get("updated", ""),
            " → ".join(f"{h['date'][5:]} {STANCE_IT.get(h.get('stance'), h.get('stance') or '?')}"
                       for h in r.get("history", []))] for t, r in tick],
          [9, 22, 15, 14, 60, 16, 14, 40, 40, 10, 12, 8, 13, 13, 50], first=True)
    sheet("Movimenti", ["Data", "Ticker", "Operazione", "Quantità", "Prezzo $", "Importo $", "Motivo", "Fonte", "Video"],
          [[t["date"], t["ticker"], ACTION_IT.get(t["action"], t["action"]), t.get("quantity"), t.get("price"),
            t.get("amount_usd"), t.get("reason", ""), "mostrato" if t.get("source") == "shown" else "detto",
            t.get("url", "")] for t in sorted(led["trades"], key=lambda t: t["date"], reverse=True)],
          [11, 9, 15, 10, 10, 12, 60, 10, 45])
    sheet("Cambi di idea", ["Data", "Ticker / mercato", "Prima", "Dopo", "Perché", "Video"],
          [[c["date"], "MERCATO" if c["ticker"] == "MARKET" else c["ticker"], c["before"], c["after"], c["why"],
            c.get("url", "")] for c in sorted(led["changes"], key=lambda c: c["date"], reverse=True)],
          [11, 14, 45, 45, 55, 45])
    sheet("Visione del mercato", ["Data", "Cosa pensa del mercato", "Video"],
          [[m["date"], m["view"], m.get("url", "")] for m in sorted(led["market"], key=lambda m: m["date"], reverse=True)],
          [11, 90, 45])
    sheet("Video analizzati", ["Data", "Canale", "Titolo", "Minuti", "Cosa è cambiato (riassunto)", "Storico", "Link"],
          [[v["date"], v["channel"], v["title"], v.get("minutes"), v.get("digest_it", ""),
            "sì" if v.get("backfill") else "", v.get("url", "")]
           for v in sorted(led["videos"], key=lambda v: v["date"], reverse=True)],
          [11, 24, 45, 8, 80, 8, 45])
    XLSX.parent.mkdir(parents=True, exist_ok=True)
    wb.save(XLSX)


def _lines(up, n, short=False):
    esc = telegram.esc
    d = when(n).astimezone(TZ).strftime("%d/%m")
    out = [f"<b>{d}</b> · <a href=\"{n.get('url', '')}\">{esc(n.get('title', ''))}</a>"]
    if not short and up.get("digest_it"):
        out.append(esc(up["digest_it"]))
    for t in up.get("trades") or []:
        if isinstance(t, dict) and t.get("ticker"):
            icon = "🟢" if t.get("action") in ("buy", "add") else "🔴"
            qty = f" {_num(t.get('quantity')):g} az." if _num(t.get("quantity")) else ""
            out.append(f"{icon} {ACTION_IT.get(t.get('action'), t.get('action'))} {esc(t['ticker'])}{qty}"
                       + ("" if short else f" - {esc(t.get('reason', ''))}"))
    for c in up.get("changes") or []:
        if isinstance(c, dict) and c.get("after"):
            who = "Mercato" if str(c.get("ticker", "")).upper() in ("", "MARKET") else c["ticker"]
            out.append(f"🔄 {esc(who)}: {esc(c.get('before', ''))} → {esc(c['after'])}"
                       + ("" if short else f" <i>({esc(c.get('why', ''))})</i>"))
    return out


def main():
    if not T.get("enabled"):
        log("thesis: spento in config.yaml")
        return
    led = read_json(LEDGER, None) or blank()
    log("== Storico ==")
    done_now, left = backfill()
    log(f"  {done_now} video dello storico letti in questo giro, {left} ancora da leggere")
    log("== Aggiornamento ==")
    live_msgs, back_msgs, changed = [], [], False
    for n in candidates(led):
        log(f"  {when(n):%Y-%m-%d} {n.get('author')}: \"{n.get('title', '')[:60]}\"")
        try:
            up = apply(led, n)
        except llm.KeyProblem:
            raise
        except llm.LLMError as e:
            log(f"    rimandato al prossimo giro: {str(e)[:120]}")
            break                                   # keep the date order: stop here
        changed = True
        write_json(LEDGER, led)
        (back_msgs if n.get("_backfill") else live_msgs).append((up, n))
    if changed or not XLSX.exists():
        excel(led)
    write_json(LEDGER, led)

    name = telegram.esc(T["group"])
    for up, n in live_msgs:
        telegram.message("\n".join([f"📒 <b>{name}</b>: nuovo video"] + _lines(up, n)), html_mode=True)
    if back_msgs:
        body = [f"📚 <b>{name}</b>: storico, {len(back_msgs)} video aggiunti"
                + (f" ({left} ancora da leggere)" if left else "")]
        for up, n in back_msgs:
            body += [""] + _lines(up, n, short=True)
        telegram.message("\n".join(body), html_mode=True)

    meta = led["meta"]
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    weekly = datetime.now(TZ).strftime("%A").lower() == str(T.get("excel_on_telegram", "saturday")).lower()
    plan_ids = [x["id"] for x in (read_json(PLAN, {}) or {}).get("items", []) if x.get("status") == "done"]
    finished = (not left and plan_ids and all(i in led["applied"] for i in plan_ids)
                and not meta.get("backfill_announced"))
    if XLSX.exists() and led["videos"] and ((weekly and meta.get("excel_sent") != today) or finished):
        owned = sum(1 for r in led["tickers"].values() if r.get("status") == "owned")
        cap = (f"📊 {T['group']}: {owned} titoli in portafoglio, {len(led['trades'])} movimenti, "
               f"{len(led['changes'])} cambi di idea, {len(led['videos'])} video analizzati.")
        if finished:
            cap = "✅ Storico completato. " + cap
            meta["backfill_announced"] = today
        if telegram.document(XLSX, cap):
            meta["excel_sent"] = today
        write_json(LEDGER, led)
    log(f"== Fatto: {len(live_msgs)} video nuovi e {len(back_msgs)} dello storico applicati ==")


if __name__ == "__main__":
    try:
        main()
    except llm.KeyProblem as e:
        telegram.message(f"❌ Pensiero di {T.get('group')}: {e}")
        sys.exit(1)
    except Exception as e:
        traceback.print_exc()
        telegram.message(f"❌ Pensiero di {T.get('group')}: errore imprevisto {str(e)[:300]}\n{telegram.run_link()}")
        sys.exit(1)
