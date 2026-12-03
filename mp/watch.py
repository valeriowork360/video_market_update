"""Turn one YouTube video into a structured note: what the author says and with which tone.

Gemini watches the video straight from its URL (YouTube blocks transcript downloads from
cloud servers). To stay inside the free quota we read few frames (the audio is what
matters) and split long videos into chunks.
"""
import json

from . import llm, quota
from .core import CFG, clean, log, now

V = CFG["video"]
TONES = ["very bearish", "bearish", "cautious", "neutral", "optimistic", "bullish", "euphoric"]

FOCUS = {
    "levels": """WHAT OUR AUDIENCE VALUES MOST (capture these in full, they are the reason we watch):
1. CHART SETUPS: when the author draws or points at levels on a chart (support, resistance,
   ranges, highs/lows, trend lines, W / M shapes, retests, Fibonacci levels), record the asset,
   the timeframe, EVERY level with its number, the path he draws ("drop to 6.450, retest 7.000
   from below, then up to 7.500"), the condition ("if it loses 7.000...") and the conclusion he
   reaches, even when the conclusion comes minutes later.
2. HISTORICAL CASES: when he compares today with a past period (2000, 2008, 2011, 2022...),
   record the asset, the dates, what the chart did step by step (top, range, failed retest,
   depth of the fall in %, how long it took, how it ended) and the parallel he draws with today.
3. HIS OWN VIEW: what the author himself thinks will happen and why, in his words' meaning.
These are worth more than general commentary: never summarise them away.
""",
    "reasoning": """WHAT OUR AUDIENCE VALUES MOST in this author (capture these in full, they are the reason we watch).
We do NOT use his price levels or targets: we use HOW HE THINKS, so the viewer learns to think too.
1. REASONING: every time he builds an argument about the market, record the question he starts
   from, the evidence he uses (data, indicators, behaviour of people and money), the logical
   steps in order, and where he lands - also what would prove him wrong. Kind "reasoning".
2. FLASHBACKS TO THE PAST: he often goes back in time to explain what is happening now. Record
   the period with its years, what happened step by step (what people believed then, what the
   market and the economy did, with % and duration when said), how it ended, and the exact link
   he draws with today. Kind "history".
3. CORRELATIONS: when he links two things (an asset and liquidity, rates and property, a cycle of
   N years, sentiment and price, one market leading another), record what is linked to what,
   the mechanism that connects them, and the past evidence he gives. Kind "correlation".
4. ANTI-HERD POINTS: where he warns against doing what everybody does (chasing, panic, FOMO,
   headlines) and what he suggests looking at instead.
Price levels may be noted in "levels" only if they are central, but they are secondary here:
never let them replace the reasoning. Never summarise these away.
""",
}

PROMPT = """You are a sceptical financial research assistant. Watch this video by "{author}".
Published title (may be clickbait - judge the content, not the title): "{title}".
{hint}{part}
{focus}
Report what the author ACTUALLY says. Strip hype, self-promotion, sponsors, course/Discord/
newsletter pitches and referral links: none of that belongs in the notes.

Return ONE JSON object with exactly these keys:
{{
 "empty": false,                      // true only if this portion has no content at all
 "market_relevance": 0-10,            // 0 = not about markets/economy/investing at all
 "scope": "global" | "italy",         // "italy" = matters only to people living in Italy
                                      // (Italian taxes, pensions, Italian politics/banks)
 "kind": "market update|stock pick|macro|crypto|personal finance|interview|other",
 "summary": "4-6 neutral sentences in English",
 "digest_it": "2-3 frasi in italiano semplice: cosa dice l'autore e cosa si aspetta",
 "author_tone": one of {tones},
 "tone_evidence": "one sentence: what in voice and wording shows that tone",
 "key_points": [{{"point": "concrete claim, with numbers/levels if given", "timestamp": "mm:ss"}}],  // max 8
 "moments": [                         // EVERY salient part of this portion, in order: as many as the
                                      // content really has (a dense portion of this length can have up
                                      // to {moments}; a thin one only 2 or 3 - never pad). Each one
                                      // must stand alone as the subject of a 20-second short
   {{"timestamp": "mm:ss", "topic": "what this part is about, max 8 words",
     "claim": "the point the author makes, one sentence",
     "details": "2-3 sentences with ALL the numbers, levels, dates and the reasoning given",
     "surprise": "the most striking fact or number of this part",
     "kind": "setup" | "history" | "reasoning" | "correlation" | "news" | "opinion",
     "reasoning": "the chain of logic in 2-4 steps: question -> evidence -> conclusion (what would prove it wrong)",
     "correlation": "what he links to what, and the mechanism, or null",
     "question": "the question this part leaves the viewer to think about, or null",
     "ticker": "Yahoo Finance symbol of the chart discussed (^GSPC, ES=F, BTC-USD, NVDA) or null",
     "levels": [{{"value": 7000, "label": "support|resistance|target|low|high|range"}}],   // setups only
     "scenario": "setups: the path he draws, step by step, with the levels and the condition",
     "history": {{"symbol": "^GSPC", "start": "YYYY-MM", "end": "YYYY-MM",
                  "story": "what happened step by step, with % and duration",
                  "parallel": "how he links it to today"}} or null,
     "conclusion": "where he lands on this point, also if said later in the video"}}],
   // Cover the whole portion: no gap of more than 3 minutes between two moments unless that
   // stretch is only greetings or ads. Every chart setup, every reasoning, every correlation and
   // every historical case is its own moment.
 "tickers": ["NVDA", "BTC"],          // only assets actually discussed
 "predictions": ["explicit calls: direction, price levels, dates"],
 "catalysts": ["upcoming events the author flags, with date if said"],
 "rumors": ["unverified claims, worded as such"],
 "curiosities": ["odd or surprising facts mentioned, if any"],
 "promo": true/false,                 // contains sponsorship or self-promotion
 "language": "it" | "en"
}}
Paraphrase everything: never copy more than 8 consecutive words from the speaker.
Use only what is said or shown in the video. If a number is unclear, leave it out."""

PORTFOLIO = """
EXTRA FOR THIS AUTHOR - HIS OWN PORTFOLIO AND VIEWS (we track how his thinking changes over time).
He often plays news clips, TV segments and other people's videos and then comments on them:
the clips themselves are NOT his opinion. Keep each clip to one line (topic + his reaction) and
capture in full only what HE thinks and what HE does with his money.
Add to the JSON object one more key:
 "portfolio": {{
   "positions_shown": [{{"ticker": "AMD", "name": "", "shares": null, "avg_cost": null,
                         "value_usd": null, "weight_pct": null, "gain_pct": null}}],
        // only when he shows or reads his own holdings (brokerage screenshots, "I own X shares")
   "moves": [{{"ticker": "CAKE", "action": "buy|add|trim|sell|sell_all|short|options",
               "quantity": null, "price": null, "amount_usd": null,
               "when": "today | yesterday | this week | YYYY-MM-DD | earlier (re-told)",
               "reason": "why he did it, in his logic", "timestamp": "mm:ss"}}],
        // only trades HE made or says he is making now; a trade he already told in an earlier
        // video and only repeats is "when": "earlier (re-told)"
   "views": [{{"ticker": "NVDA", "stance": "strong buy|buy|hold|cautious|sell|avoid",
               "thesis": "his reasons in 1-2 sentences", "target": "price or growth he expects, or null",
               "horizon": "his time frame, or null", "risks": "what he says could go wrong, or null",
               "plan": "what he says he will do next (buy more under X, sell if Y), or null",
               "changed_mind": "if he says he changed his mind: from what, to what and why, else null",
               "timestamp": "mm:ss"}}],
   "market_view": "his own view of the overall market in 1-2 sentences, or null",
   "news_commented": ["one line each: the news topic -> his reaction"]
 }}
Use null for any number he does not say or show. Never invent quantities or prices.
"""

MERGE = """These are notes on consecutive parts of ONE video by "{author}" titled "{title}".
Merge them into a single JSON object with exactly the same keys as each part
(summary 4-6 sentences for the whole video, max 8 key_points, and ALL the moments of all parts in order (do not drop or merge moments), one
overall author_tone from {tones}, digest_it in Italian, union of the lists without duplicates,
"empty": false). Do not add anything that is not in the parts.

PARTS:
{parts}"""


def _tokens_per_second(fps):
    return 66 * (fps or 1.0) + 34


def style(ch):
    """How a channel's videos are told: "levels" (chart levels + the author's view, default)
    or "reasoning" (the author's reasoning, flashbacks to the past and correlations)."""
    s = str((ch or {}).get("style") or "levels").lower()
    return s if s in FOCUS else "levels"


def tracked(ch):
    """Channels whose author's portfolio and views we follow over time (config.yaml > thesis)."""
    t = CFG.get("thesis") or {}
    ch = ch or {}
    if ch.get("_track"):            # a video chosen by hand for the starting picture
        return True
    return bool(t.get("enabled")) and (ch.get("group") or ch.get("name")) == t.get("group") \
        and ch.get("name") not in (t.get("skip_channels") or [])


def _portfolio(parts):
    """Join the "portfolio" blocks of every part (the merge step must never lose a trade)."""
    out = {"positions_shown": [], "moves": [], "views": [], "market_view": "", "news_commented": []}
    for p in parts:
        b = p.get("portfolio")
        if not isinstance(b, dict):
            continue
        for k in ("positions_shown", "moves", "views"):
            out[k] += [x for x in (b.get(k) or []) if isinstance(x, dict) and x.get("ticker")]
        out["news_commented"] += [clean(x) for x in (b.get("news_commented") or []) if clean(x)]
        mv = clean(b.get("market_view") or "")
        if mv and mv.lower() not in ("null", "none"):
            out["market_view"] = (out["market_view"] + " " + mv).strip()
    return out


def _one(v, ch, start, end, fps, part_txt):
    hint = f'Channel note: {ch["hint"]}\n' if ch.get("hint") else ""
    span = (end - start) if end is not None else (v.get("duration") or 20 * 60)
    prompt = PROMPT.format(author=ch["name"], title=v["title"], hint=hint, part=part_txt, focus=FOCUS[style(ch)],
                           tones=json.dumps(TONES), moments=max(4, min(14, round(span / 60 / 2.5))))
    if tracked(ch):
        prompt += "\n" + PORTFOLIO.format()
    video ={"url": v["url"], "fps": fps, "start": start if start else None, "end": end,
             "est_tokens": int(span * _tokens_per_second(fps))}
    return llm.ask("watch", lambda _n: prompt, video=video, temperature=0.3, patience=0)


def _call(v, ch, start, end, part_txt):
    """Try with low frame rate; if Gemini rejects the parameters, fall back step by step."""
    try:
        return _one(v, ch, start, end, V.get("fps") or None, part_txt), True
    except llm.BadVideoRequest as e:
        log(f"    parametri video rifiutati ({str(e)[:90]}): riprovo senza fps")
    try:
        return _one(v, ch, start, end, None, part_txt), False
    except llm.BadVideoRequest as e:
        if start:
            raise
        log(f"    ancora rifiutato ({str(e)[:90]}): riprovo sul video intero")
    return _one(v, ch, None, None, None, ""), False


def _norm(n):
    n = dict(n or {})
    tone = str(n.get("author_tone", "neutral")).lower().strip()
    n["author_tone"] = tone if tone in TONES else "neutral"
    try:
        n["market_relevance"] = max(0, min(10, int(float(n.get("market_relevance", 5)))))
    except Exception:
        n["market_relevance"] = 5
    n["scope"] = "italy" if str(n.get("scope", "")).lower().startswith("ital") else "global"
    for k in ("summary", "digest_it", "tone_evidence", "kind"):
        n[k] = clean(n.get(k, ""))
    for k in ("tickers", "predictions", "catalysts", "rumors", "curiosities"):
        n[k] = [clean(x) for x in (n.get(k) or []) if clean(x)][:10]
    kp = []
    for p in (n.get("key_points") or [])[:8]:
        if isinstance(p, dict) and clean(p.get("point")):
            kp.append({"point": clean(p["point"]), "timestamp": clean(p.get("timestamp") or "")})
        elif isinstance(p, str) and clean(p):
            kp.append({"point": clean(p), "timestamp": ""})
    n["key_points"] = kp
    n["moments"] = [_moment(m) for m in (n.get("moments") or []) if isinstance(m, dict) and clean(m.get("claim"))][:30]
    n["promo"] = bool(n.get("promo"))
    return n


def _moment(m):
    out = {k: clean(m.get(k) or "") for k in ("timestamp", "topic", "claim", "details", "surprise",
                                              "kind", "ticker", "scenario", "conclusion",
                                              "reasoning", "correlation", "question")}
    for k in ("correlation", "question"):
        if out[k].lower() in ("null", "none", "n/a"):
            out[k] = ""
    lv = []
    for x in (m.get("levels") or [])[:8]:
        try:
            v = float(str(x.get("value") if isinstance(x, dict) else x).replace(",", ""))
            lv.append({"value": v, "label": clean((x.get("label") if isinstance(x, dict) else "") or "")})
        except Exception:
            pass
    if lv:
        out["levels"] = lv
    h = m.get("history")
    if isinstance(h, dict) and clean(h.get("story")):
        out["history"] = {k: clean(h.get(k) or "") for k in ("symbol", "start", "end", "story", "parallel")}
    return {k: v for k, v in out.items() if v}


def _merge_local(parts):
    base = dict(parts[0])
    base["summary"] = " ".join(p["summary"] for p in parts)
    base["digest_it"] = " ".join(p["digest_it"] for p in parts)[:600]
    for k in ("tickers", "predictions", "catalysts", "rumors", "curiosities"):
        seen = []
        for p in parts:
            for x in p[k]:
                if x not in seen:
                    seen.append(x)
        base[k] = seen[:10]
    kps = [k for p in parts for k in p["key_points"][:4]]
    base["key_points"] = kps[:8]
    base["moments"] = [m for p in parts for m in p.get("moments", [])][:30]
    base["market_relevance"] = max(p["market_relevance"] for p in parts)
    base["promo"] = any(p["promo"] for p in parts)
    return base


def analyse(v, ch):
    """v: {id,title,url,duration?}. Returns the note dict. Raises llm.LLMError to retry later."""
    dur = v.get("duration")
    limit = V["max_minutes"] * 60
    chunk = V["chunk_minutes"] * 60
    parts, start, partial, model = [], 0, False, ""
    raw_portfolio = []
    while True:
        end = start + chunk
        if dur:
            end = min(end, dur, limit)
            whole = start == 0 and end >= dur
        else:
            whole = False
        part_txt = "" if whole else (
            f"\nYou are given only the part from {start // 60} to {end // 60} minutes of a longer "
            f"video: describe this part only.\n")
        try:
            (data, meta), fps_ok = _call(v, ch, start, None if whole else end, part_txt)
        except llm.BadVideoRequest:
            if parts:           # we asked past the end of the video
                break
            raise llm.LLMError("video non leggibile da Gemini (privato, live in corso o non pronto)")
        except llm.LLMError:
            if not parts:
                raise
            partial = True      # keep what we already understood instead of starting over
            break
        model = meta["model"]
        if meta.get("audio_tokens"):
            seen_sec = meta["audio_tokens"] / 32
        elif meta.get("prompt_tokens"):
            seen_sec = meta["prompt_tokens"] / _tokens_per_second(V.get("fps") if fps_ok else 1.0)
        else:
            seen_sec = (end - start)
        if dur:
            seen_sec = min(seen_sec, end - start) if seen_sec else end - start
        quota.add_video_seconds(seen_sec)
        if data.get("empty") and parts:
            break
        parts.append(_norm({k: x for k, x in data.items() if k != "portfolio"}))
        if isinstance(data.get("portfolio"), dict):
            raw_portfolio.append({"portfolio": data["portfolio"]})
        if dur:
            if end >= min(dur, limit):
                partial = dur > limit
                break
        else:
            if seen_sec < (end - start) - 120:      # the video ended inside this chunk
                break
            if end >= limit:
                partial = True
                break
        start = end

    if len(parts) == 1:
        note = parts[0]
    else:
        try:
            body = MERGE.format(author=ch["name"], title=v["title"], tones=json.dumps(TONES),
                                parts=json.dumps(parts, ensure_ascii=False))
            merged, _ = llm.ask("light", lambda n: body[:n], temperature=0.2, patience=0)
            note = _norm(merged)
        except Exception as e:
            log(f"    unione note fatta in locale ({str(e)[:80]})")
            note = _merge_local(parts)
    note.pop("empty", None)
    note.pop("portfolio", None)
    if tracked(ch):
        note["portfolio"] = _portfolio(raw_portfolio)
    note.update({"video_id": v["id"], "title": v["title"], "author": ch["name"], "url": v["url"],
                 "published": v["published"].isoformat() if v.get("published") else None,
                 "duration_min": round(dur / 60) if dur else None, "partial": partial,
                 "analysed_at": now().isoformat(), "model": model})
    return note
