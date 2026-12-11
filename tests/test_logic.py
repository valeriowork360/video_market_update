"""Offline checks of the decision logic (no network, no AI).  Run:  python -m tests.test_logic"""
import json
import os
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace as NS

os.environ["MP_ROLE"] = "test"
os.environ["GEMINI_API_KEY"] = "test"

from mp import llm, quota, watch, writer   # noqa: E402

TMP = Path(tempfile.mkdtemp())
quota.STATE = TMP
time.sleep = lambda s: None          # no real waiting in tests
quota.pace = lambda *a, **k: None


class Err(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


class FakeModels:
    def __init__(self, behaviour):
        self.behaviour, self.calls = behaviour, []

    def list(self):
        names = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
                 "gemini-3.8-flash-tts", "gemini-3.8-flash-preview-09", "gemini-4-argon", "gemini-flash-latest"]
        return [NS(name="models/" + n, supported_actions=["generateContent"]) for n in names]

    def generate_content(self, model, contents, config):
        self.calls.append(model)
        b = self.behaviour.get(model, "ok")
        if callable(b):
            b = b(contents)
        if isinstance(b, Exception):
            raise b
        text = b if b != "ok" else json.dumps({"ok": True, "model": model})
        return NS(text=text, usage_metadata=NS(prompt_token_count=1000, prompt_tokens_details=[]))


def fresh(behaviour):
    for f in TMP.glob("quota_*.json"):
        f.unlink()
    fm = FakeModels(behaviour)
    llm._client, llm._pools = NS(models=fm), None
    return fm


def test_router():
    fm = fresh({})
    assert llm.pools() == {"flash": ["gemini-3.8-flash", "gemini-3.6-flash"],
                           "lite": ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]}
    assert llm.chain("watch") == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash"]
    assert llm.chain("write")[0] == "gemini-3.8-flash"

    # 503 on the best writer -> one retry, then the next model answers
    fm = fresh({"gemini-3.8-flash": Err(503, "503 UNAVAILABLE high demand")})
    d, m = llm.ask("write", lambda n: "x", patience=0)
    assert m["model"] == "gemini-3.6-flash" and fm.calls == ["gemini-3.8-flash"] * 2 + ["gemini-3.6-flash"]

    # daily quota finished -> remembered, never called again today
    fm = fresh({"gemini-3.5-flash-lite": Err(429, "429 RESOURCE_EXHAUSTED quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier")})
    d, m = llm.ask("watch", lambda n: "x", video={"url": "u"}, patience=0)
    assert m["model"] == "gemini-3.1-flash-lite"
    assert quota.exhausted("gemini-3.5-flash-lite") and "gemini-3.5-flash-lite" not in llm.chain("watch")
    fm.calls.clear()
    llm.ask("watch", lambda n: "x", video={"url": "u"}, patience=0)
    assert fm.calls == ["gemini-3.1-flash-lite"]

    # per-minute limit -> wait and retry the same model
    seq = iter([Err(429, "429 RESOURCE_EXHAUSTED Please retry in 12.5s"), "ok"])
    fm = fresh({"gemini-3.8-flash": lambda c: next(seq)})
    d, m = llm.ask("write", lambda n: "x", patience=0)
    assert m["model"] == "gemini-3.8-flash" and len(fm.calls) == 2

    # everything down -> LLMError, and the request cap protects the quota
    fm = fresh({k: Err(503, "503 UNAVAILABLE") for k in
                ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]})
    try:
        llm.ask("write", lambda n: "x", patience=1)
        raise AssertionError("should fail")
    except llm.LLMError:
        pass
    assert len(fm.calls) == 16
    for _ in range(9):
        try:
            llm.ask("write", lambda n: "x", patience=0)
        except llm.LLMError:
            pass
    assert quota.used("gemini-3.8-flash") <= llm.AI["daily_caps"]["flash"]
    assert "gemini-3.8-flash" not in llm.chain("write")

    # broken JSON, then good JSON
    seq2 = iter(["not json", '```json\n{"a": 1}\n```'])
    fresh({"gemini-3.8-flash": lambda c: next(seq2)})
    d, m = llm.ask("write", lambda n: "x", patience=0)
    assert d == {"a": 1}

    # a 403 on one video is about that video: no key alarm, no other model burned
    fm = fresh({"gemini-3.5-flash-lite": Err(403, "403 PERMISSION_DENIED. The caller does not have permission")})
    try:
        llm.ask("watch", lambda n: "x", video={"url": "u"}, patience=1)
        raise AssertionError("should fail")
    except llm.VideoUnavailable:
        pass
    assert fm.calls == ["gemini-3.5-flash-lite"]
    try:
        fresh({"gemini-3.8-flash": Err(400, "400 API key not valid. API_KEY_INVALID")})
        llm.ask("write", lambda n: "x", patience=0)
        raise AssertionError("should fail")
    except llm.KeyProblem:
        pass

    # rejected video parameters surface as BadVideoRequest
    fresh({"gemini-3.5-flash-lite": Err(400, "400 INVALID_ARGUMENT fps")})
    try:
        llm.ask("watch", lambda n: "x", video={"url": "u", "fps": 0.2}, patience=0)
        raise AssertionError("should fail")
    except llm.BadVideoRequest:
        pass
    print("router ok")


NOTE = {"market_relevance": 8, "scope": "global", "kind": "market update", "summary": "S.", "digest_it": "D.",
        "author_tone": "cautious", "tone_evidence": "e", "key_points": [{"point": "p", "timestamp": "01:00"}],
        "tickers": ["NVDA"], "predictions": ["x"], "catalysts": [], "rumors": [], "curiosities": [], "promo": False}


def test_watch():
    calls = []

    def fake_ask(task, make, video=None, temperature=0.5, patience=1):
        calls.append((task, video))
        if task == "light":
            return dict(NOTE, summary="merged"), {"model": "lite", "prompt_tokens": 0, "audio_tokens": 0}
        span = (video["end"] or 0) - (video["start"] or 0)
        audio = min(span, max(0, state["real"] - (video["start"] or 0))) * 32 if state["real"] else 0
        return dict(NOTE), {"model": "lite", "prompt_tokens": 0, "audio_tokens": audio}

    state = {"real": 0}
    watch.llm.ask = fake_ask
    ch = {"name": "A"}
    watch.V["chunk_minutes"] = 40           # the test is written for 40-minute chunks
    # known length, 100 minutes -> 40 + 40 + 20, then one merge
    v = {"id": "x", "title": "t", "url": "u", "duration": 6000, "published": None}
    n = watch.analyse(v, ch)
    spans = [(c[1]["start"], c[1]["end"]) for c in calls if c[0] == "watch"]
    assert spans == [(None, 2400), (2400, 4800), (4800, 6000)], spans
    assert n["summary"] == "merged" and not n["partial"]
    # short video with known length -> one call, no offsets
    calls.clear()
    watch.analyse(dict(v, duration=600), ch)
    assert [(c[1]["start"], c[1]["end"]) for c in calls] == [(None, None)]
    # longer than the cap -> analysed up to max_minutes and flagged partial
    calls.clear()
    n = watch.analyse(dict(v, duration=4 * 3600), ch)
    assert n["partial"] and calls[-2][1]["end"] == watch.V["max_minutes"] * 60
    # unknown length: stops when the audio shows the video ended (55 minutes)
    calls.clear()
    state["real"] = 55 * 60
    n = watch.analyse(dict(v, duration=None), ch)
    spans = [(c[1]["start"], c[1]["end"]) for c in calls if c[0] == "watch"]
    assert spans == [(None, 2400), (2400, 4800)], spans
    print("watch ok")


def test_writer():
    notes = [dict(NOTE, author=f"A{i}", title="T" * 80, summary="S" * 500, video_id=str(i),
                  key_points=[{"point": "P" * 120, "timestamp": ""}] * 8) for i in range(12)]
    news = [{"title": f"Headline {i} " + "h" * 60, "source": "CNBC", "summary": "s" * 200} for i in range(80)]
    big = writer._fit(notes, news, 400_000)
    small = writer._fit(notes, news, 6000)
    assert len(big[0]) + len(big[1]) > 20000 and len(small[0]) + len(small[1]) <= 6000

    sample = json.loads((Path(__file__).parent / "sample_it.json").read_text(encoding="utf-8"))
    for seg in sample["segments"]:
        seg["narration"] = seg["narration"] + " " + seg["narration"]
    seen = {}

    def fake_ask(task, make, video=None, temperature=0.5, patience=1):
        seen["full"], seen["small"] = make(400_000), make(11_000)
        return sample, {"model": "m"}

    writer.llm.ask = fake_ask
    s, _ = writer.long_script(notes, news, [{"name": "S&P 500", "last": 1}], [], "it", "daily", "13/11/2026")
    assert len(seen["small"]) <= 11_500 and "@@" not in seen["full"] and "Italian" in seen["full"]
    assert s["mood"] == "urgent" and len(s["segments"]) == 5

    soc = json.loads((Path(__file__).parent / "sample_it_social.json").read_text(encoding="utf-8"))
    writer.llm.ask = lambda *a, **k: (soc, {"model": "m"})
    d, _ = writer.derivatives(s, "it", "daily")
    assert len(d["shorts"]) == 2 and len(d["carousels"]) == 2 and d["shorts"][0]["hashtags"][0].startswith("#")
    assert d["carousels"][0]["ticker"] is None or isinstance(d["carousels"][0]["ticker"], str)
    w, _ = writer.derivatives(s, "it", "weekly")
    assert w["shorts"] == []
    print("writer ok")


def test_channel_page():
    from mp import youtube
    card = ('"lockupViewModel":{"contentImage":{"thumbnailBadgeViewModel":{"text":"%s"}},"contentId":"%s",'
            '"metadata":{"lockupMetadataViewModel":{"title":{"content":"%s"},"rows":[{"text":{"content":"4.4K"}},'
            '{"text":{"content":"%s"}}]}}}')
    html = ("x" + card % ("25:43", "aNNrh4GJGuA", "Bitcoin \\u0026 Stocks", "2h ago")
            + card % ("1:31:05", "e36oHWwLK34", "Live recap", "Streamed 2d ago")
            + '"lockupViewModel":{"contentId":"PLAYLIST0001","metadata":{"lockupMetadataViewModel":{"title":{"content":"Playlist"}}}}')
    v = youtube.parse_tab(html)
    assert [(x["id"], x["duration"], x["age"]) for x in v] == [("aNNrh4GJGuA", 1543, 7200), ("e36oHWwLK34", 5465, 172800)], v
    assert v[0]["title"] == "Bitcoin & Stocks"
    print("channel page ok")


def test_schedule():
    import importlib.util
    from datetime import datetime, timezone
    spec = importlib.util.spec_from_file_location("due", Path(__file__).parent.parent / "scripts" / "due.py")
    due = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(due)
    root = Path(__file__).parent.parent
    cfg = (root / "channels/coin-ticker-360/channel.yaml").read_text(encoding="utf-8") + "\n" + \
        (root / "config.yaml").read_text(encoding="utf-8")   # Bangkok, 11:30, 9h

    def at(y, m, d, hh, mm):          # local Bangkok time -> UTC
        return datetime(y, m, d, hh, mm, tzinfo=due.ZoneInfo("Asia/Bangkok")).astimezone(timezone.utc)

    done = lambda day, kind="daily": {f"{day}_{kind}": {"langs": {l: {"long": True, "social": True} for l in ("it", "en")}}}
    fresh_clock = lambda t: {"last_collect_ok": t.isoformat(), "last_collect_try": t.isoformat()}
    # times in config: daily 11:30 Bangkok (04:30 UTC), weekly Saturday 14:00 (07:00 UTC), collect every 3h
    assert datetime(2026, 11, 14, 4, 30, tzinfo=timezone.utc) == at(2026, 11, 14, 11, 30)
    t = at(2026, 11, 14, 10, 0)                      # before the daily time -> nothing to produce
    assert due.decide(t, cfg, fresh_clock(t), done("2026-11-13"))["produce"] == ""
    t = at(2026, 11, 14, 11, 34)                     # daily, with a refresh of the videos if the last is old
    d = due.decide(t, cfg, fresh_clock(at(2026, 11, 14, 9, 30)), done("2026-11-13"))
    assert (d["produce"], d["day"], d["collect"]) == ("daily", "2026-11-14", True), d
    t = at(2026, 11, 14, 18, 40)                     # GitHub 7 hours late: still the same episode
    assert due.decide(t, cfg, fresh_clock(t), {})["day"] == "2026-11-14"
    assert due.decide(t, cfg, fresh_clock(t), done("2026-11-14"))["produce"] in ("", "weekly")
    assert due.decide(at(2026, 11, 13, 21, 0), cfg, fresh_clock(t), {})["produce"] == ""      # too late
    t = at(2026, 11, 14, 14, 10)                     # Saturday 14:10: daily first, then the weekly recap
    assert due.decide(t, cfg, fresh_clock(t), {})["produce"] == "daily"
    d = due.decide(t, cfg, fresh_clock(t), done("2026-11-14"))
    assert (d["produce"], d["day"]) == ("weekly", "2026-11-14"), d
    both = {**done("2026-11-14"), **done("2026-11-14", "weekly")}
    assert due.decide(t, cfg, fresh_clock(t), both)["work"] is False
    assert due.decide(at(2026, 11, 15, 14, 10), cfg, fresh_clock(t), done("2026-11-15"))["produce"] == ""   # Sunday: no weekly
    c = dict(fresh_clock(t), last_produce_try=at(2026, 11, 14, 14, 0).isoformat())    # retry not before 40 minutes
    assert due.decide(t, cfg, c, {})["produce"] == ""
    assert due.decide(at(2026, 11, 14, 14, 45), cfg, c, {})["produce"] == "daily"
    t = at(2026, 11, 14, 8, 0)                       # collection every 3 hours, never twice within 40 minutes
    assert due.decide(t, cfg, fresh_clock(at(2026, 11, 14, 4, 55)), {})["collect"] is True
    assert due.decide(t, cfg, fresh_clock(at(2026, 11, 14, 6, 0)), {})["collect"] is False
    assert due.decide(t, cfg, {"last_collect_try": at(2026, 11, 14, 7, 40).isoformat()}, {})["collect"] is False
    assert due.decide(t, cfg, {}, {})["collect"] is True
    print("schedule ok")


def test_publish():
    """Publishing: nothing twice, daily caps respected, YouTube held back until allowed."""
    from mp import publish
    publish.LEDGER = TMP / "published.json"
    publish.STATE = TMP
    publish.P["gap_seconds"] = 0
    os.environ.update(IG_TOKEN_IT="ig-token-123456789", YT_CLIENT_ID="id", YT_CLIENT_SECRET="secret-abcdefghijk",
                      YT_REFRESH_TOKEN_IT="refresh-abcdefghijk", GITHUB_REPOSITORY="o/r")
    os.environ.pop("IG_TOKEN_EN", None)
    calls = []

    class R:
        def __init__(self, j, status=200, headers=None):
            self._j, self.status_code, self.headers, self.ok, self.text = j, status, headers or {}, status < 300, str(j)

        def json(self):
            return self._j

    def http(method, url, **kw):
        calls.append((method, url.split("?")[0], kw.get("data") if isinstance(kw.get("data"), dict) else None))
        if "refresh_access_token" in url:
            return R({"access_token": "x", "expires_in": 5183944})
        if "rupload" in url:
            return R({"success": True})
        if url.endswith("me/media"):
            return R({"id": f"c{len(calls)}", "uri": "https://rupload.facebook.com/ig-api-upload/v1/c"})
        if url.endswith("media_publish"):
            return R({"id": f"post{len(calls)}"})
        if "oauth2.googleapis.com" in url:
            return R({"access_token": "ya29"})
        if "upload/youtube/v3/videos" in url:
            return R({}, headers={"Location": "https://upload.example/session"})
        if "upload.example" in url:
            return R({"id": "ytid"})
        return R({"status_code": "FINISHED"})

    publish._http = http
    publish.host = lambda files, tag: [f"https://raw.example/{tag}/{i}.jpg" for i, _ in enumerate(files)]
    mp4 = TMP / "v.mp4"
    mp4.write_bytes(b"0" * 100)
    from PIL import Image
    imgs = []
    for i in range(3):
        p = TMP / f"s{i}.png"
        Image.new("RGB", (10, 10)).save(p)
        imgs.append(p)
    s = {"title": "T", "caption": "C", "hashtags": ["#a", "#b"]}
    c = {"caption": "Cap", "hashtags": ["#x"]}
    key = "2026-11-16_daily"
    publish.prepare("it")
    for i in range(1, 6):
        publish.short(key, "it", i, s, mp4)
    for i in range(1, 5):
        publish.carousel(key, "it", i, c, imgs)
    publish.long_video(key, "it", {"title": "L", "description": "D", "tags": ["x"]}, mp4, None)
    led = publish._ledger()[key + "_it"]
    assert sorted(led) == ["ig:car1", "ig:car2", "ig:reel1", "ig:reel2", "ig:reel3"], led   # caps 3 + 2, YouTube off
    n = len(calls)
    publish.short(key, "it", 1, s, mp4)                      # already online: no second post
    assert len(calls) == n
    kids = [x for x in calls if x[2] and x[2].get("is_carousel_item")]
    assert len(kids) == 6 and any(x[2] and x[2].get("media_type") == "CAROUSEL" for x in calls)
    publish.short(key, "en", 1, s, mp4)                      # no English account configured: skipped
    assert key + "_en" not in publish._ledger()
    publish.YT["mode"] = "public"                            # after Google's approval
    publish.long_video(key, "it", {"title": "L", "description": "D", "tags": ["x"]}, mp4, None)
    assert "yt:long" not in publish._ledger()[key + "_it"]   # long videos never go to YouTube
    publish.YT["mode"] = "off"
    rep = publish.report(key, "it")
    assert "3 Reel, 2 caroselli" in rep and "ig-token" not in rep
    assert publish._safe("errore con ig-token-123456789 dentro") == "errore con *** dentro"
    print("publish ok")


def test_ytqueue():
    """Queue: newest first, daily cap per channel, expiry, stop on YouTube limits, never twice."""
    from datetime import timedelta
    from mp import publish, ytqueue
    ytqueue.QUEUE = TMP / "yt_queue.json"
    ytqueue.BLOCKS = TMP / "yt_blocks.json"
    ytqueue._sync = lambda items: None
    ytqueue._fetch = lambda: None
    ytqueue._has = lambda blob: True
    ytqueue._write_out = lambda item, dest: Path(dest).write_bytes(b"0")
    publish._git = lambda *a, **k: "blob" + str(len(a))
    publish.YT["mode"] = "public"
    os.environ.update(YT_CLIENT_ID="id", YT_CLIENT_SECRET="secret-abcdefghijk", YT_REFRESH_TOKEN_IT="refresh-abcdefghijk")
    os.environ.pop("MP_SILENT", None)
    ytqueue.telegram.message = lambda *a, **k: None
    sent = []

    def up(lang, path, title, desc, tags, short=False, thumb=None):
        assert short and lang == "it"
        sent.append(title)
        if len(sent) == 4 and ytqueue.FAIL:
            raise publish.YTLimit("quotaExceeded")
        return "vid" + str(len(sent))

    ytqueue.FAIL = False
    publish.yt_upload = up
    base = ytqueue.now()
    for n in range(6):                                         # video n is n hours old
        ytqueue.enqueue("it", TMP / "v.mp4", f"short{n}", "d", ["t"],
                        published=(base - timedelta(hours=n)).isoformat(), ref=f"r{n}")
    assert ytqueue.enqueue("it", TMP / "v.mp4", "dup", "d", [], ref="r0") is False
    ytqueue.drain()
    assert sent == ["short0", "short1", "short2"], sent        # cap 3/day, newest first
    ytqueue.drain()
    assert len(sent) == 3                                      # same day: nothing more
    q = ytqueue._q()
    assert len(q["items"]) == 3
    q["uploaded"] = {}                                         # next day, but YouTube refuses
    ytqueue._save(q)
    ytqueue.FAIL = True
    ytqueue.drain()
    assert sent[3:] == ["short3"]
    assert ytqueue._blocked(ytqueue._q(), "it")                # blocked until the quota resets
    ytqueue.drain()
    assert len(sent) == 4                                      # blocked: does not even try
    q = ytqueue._q()
    q["items"][0]["published"] = (base - timedelta(hours=100)).isoformat()   # too old: expires
    ytqueue._save(q)
    (ytqueue.BLOCKS).unlink()
    ytqueue.FAIL = False
    ytqueue.drain()
    assert all("short" in t for t in sent) and len(ytqueue._q()["items"]) <= 1
    publish.YT["mode"] = "off"
    print("ytqueue ok")


def test_video_shorts():
    """Several shorts from one creator video, in both languages, with one AI call."""
    beats = [{"say": "Bitcoin perde il 7% e scivola sotto i 70.000 dollari in una sola seduta.", "show": "Bitcoin sotto 70.000", "figure": "-7%"},
             {"say": "I volumi di acquisto restano molto bassi su tutti i principali exchange.", "show": "Volumi a terra", "figure": ""},
             {"say": "Il rimbalzo non è confermato finché i volumi non tornano a salire.", "show": "Rimbalzo fragile", "figure": ""},
             {"say": "Il livello da guardare è 67.000 dollari.", "show": "Il livello chiave", "figure": "67.000 $"},
             {"say": "Sotto quel livello si riapre la discesa. Segui per domani.", "show": "Lì si decide", "figure": ""}]
    block = {"title": "Bitcoin sotto 70.000", "beats": beats, "caption": "c", "hashtags": ["bitcoin"]}
    named = dict(block, beats=[dict(beats[0], say="Secondo Jason Pizzino Bitcoin perde il 7% e scivola sotto i 70.000 dollari.")] + beats[1:])
    seen = {}

    def fake(task, make, video=None, temperature=0.5, patience=1):
        seen["p"] = make(400_000)
        return {"shorts": [{"ticker": "BTC-USD", "sentiment": "bearish", "it": block, "en": block},
                           {"ticker": None, "sentiment": "neutral", "it": named, "en": block},
                           {"ticker": None, "sentiment": "neutral", "it": block, "en": block}]}, {"model": "m"}

    writer.llm.ask = fake
    note = {"author": "Financial Education 2", "title": "T", "summary": "s", "moments": [{"claim": "x"}, {"claim": "y"}, {"claim": "z"}],
            "key_points": [], "video_id": "v"}
    out, _ = writer.video_shorts(note, ["it", "en"])
    assert len(out["en"]) == 3 and len(out["it"]) == 2, (len(out["it"]), len(out["en"]))   # the named one is dropped
    assert out["it"][0]["origin"] == "Jeremy Lefebvre" and out["it"][0]["ticker"] == "BTC-USD"
    assert "Coin Ticker 360" in seen["p"] and "Italian, English" in seen["p"]
    from mp import motion
    assert motion.origin_color("Jeremy Lefebvre") == motion.origin_color("Financial Education")
    # reasoning style (Jason Pizzino): no levels, no FOMO, hook without a number is fine
    think = [{"say": "Nel 2000 tutti dicevano che questa volta era diverso.", "show": "Questa volta è diverso?", "figure": ""},
             {"say": "Oggi si sente la stessa frase sulle aziende dell'intelligenza artificiale.", "show": "La stessa frase", "figure": ""},
             {"say": "Allora i profitti non arrivarono e il Nasdaq perse gran parte del valore.", "show": "Profitti mancati", "figure": "2000"},
             {"say": "Il punto è capire se oggi gli utili crescono davvero insieme ai prezzi.", "show": "Utili e prezzi", "figure": ""},
             {"say": "Tu cosa guardi, il prezzo o gli utili? Segui per domani.", "show": "Cosa guardi?", "figure": ""}]
    calm = {"title": "Questa volta è diverso?", "beats": think, "caption": "c", "hashtags": ["borsa"]}
    fomo = dict(calm, beats=think[:4] + [dict(think[4], say="Non perdere questo treno prima che sia tardi. Segui per domani.")])
    slides = [{"title": "Questa volta è diverso?", "body": "Il 2000 insegna.", "say": "Nel 2000 la frase era la stessa."},
              {"title": "Gli utili", "body": "Contano gli utili.", "say": "Il prezzo da solo non basta a spiegare il mercato."},
              {"title": "La domanda", "body": "Tu cosa guardi?", "say": "Prova a guardare gli utili. Segui per domani."}]
    car = {"topic": "t", "caption": "c", "hashtags": ["#a"], "slides": slides}

    def fake2(task, make, video=None, temperature=0.5, patience=1):
        seen["p"] = make(400_000)
        return {"shorts": [{"ticker": "^IXIC", "sentiment": "neutral", "levels": [7000], "it": calm, "en": calm},
                           {"ticker": None, "sentiment": "neutral", "it": fomo, "en": calm}],
                "carousel": {"ticker": None, "sentiment": "neutral", "it": car, "en": car}}, {"model": "m"}

    writer.llm.ask = fake2
    out, _ = writer.video_shorts(dict(note, author="Jason Pizzino"), ["it", "en"])
    assert "HIS REASONING, NOT FOR HIS LEVELS" in seen["p"] and "NO FOMO" in seen["p"]
    assert len(out["it"]) == 1 and len(out["en"]) == 2, (len(out["it"]), len(out["en"]))   # FOMO one dropped
    assert out["it"][0]["levels"] == [] and out["it"][0]["origin"] == "Jason Pizzino"
    assert out["carousels"]["it"]["slides"][1]["say"].startswith("Il prezzo")
    writer.llm.ask = fake
    writer.video_shorts(dict(note, author="Michael Pizzino"), ["it"])
    assert "KEY LEVELS and THE AUTHOR'S OWN VIEW" in seen["p"] and "HIS REASONING" not in seen["p"]
    from mp import video
    assert video.slide_voice(slides[1], 1) == slides[1]["say"]
    assert video.slide_voice({"title": "Test", "body": "Il testo."}, 1) == "Il testo."
    assert video.slide_voice({"title": "Cover", "body": "Il testo."}, 0) == "Cover. Il testo."
    print("video shorts ok")


def test_speech():
    from mp import speech
    it = speech.speakable("L'S&P 500 chiude a 7.590 punti (-0,4%), BTC a $68.700 e ETH -6,6%. Conti del Q3 di Nvidia (NVDA).", "it")
    assert it == ("L'es en pi chiude a 7.590 punti (meno 0,4 per cento), Bitcoin a 68.700 dollari e "
                  "Ethereum meno 6,6 per cento. Conti del terzo trimestre di Nvidia."), it
    en = speech.speakable("The S&P 500 fell 0.4% and BTC hit $68,700; volume $5.6 billion.", "en")
    assert en == "The ess and pee fell 0.4 percent and Bitcoin hit 68,700 dollars; volume 5.6 billion dollars.", en
    assert speech.tidy("l's and p 500 sale dello 0,4 per cento, btc debole") == "l'S&P 500 sale dello 0,4%, BTC debole"
    written = "L'S&P 500 chiude a 7.590 punti (-0,4%) e BTC scende."
    said = speech.speakable(written, "it")
    ev = [{"t": i * 0.5, "d": 0.4, "w": w.strip(".,()")} for i, w in enumerate(said.split())]
    tm = speech.timings(written, said, ev, len(ev) * 0.5)
    assert [x["w"] for x in tm] == written.split() and tm[0]["t"] == 0.0
    assert all(a["t"] <= b["t"] for a, b in zip(tm, tm[1:]))
    try:
        writer._names_check("Secondo Marco Casario il mercato sale")
        raise AssertionError("name not caught")
    except llm.LLMError:
        pass
    writer._names_check("Secondo diversi analisti il mercato sale")
    for bad in ("Follow CoinTicker 360 for professional financial analysis.", "Segui gli esperti di Coin Ticker 360"):
        try:
            writer._voice_check(bad)
            raise AssertionError("authority claim not caught: " + bad)
        except llm.LLMError:
            pass
    writer._voice_check("This is not financial advice. Follow for tomorrow's update.")
    writer._voice_check("This content is for informational purposes and should not be considered financial advice.")
    writer._voice_check("Markets wait for Fed guidance on rates. Follow for tomorrow's update.")
    assert writer._strip_authority("Gold is up. Follow us for professional analysis.") == "Gold is up."
    writer._voice_check("Questo non è una consulenza finanziaria. Segui per l'aggiornamento di domani.")
    print("speech ok")


if __name__ == "__main__":
    test_speech()
    test_schedule()
    test_channel_page()
    test_router()
    test_watch()
    test_writer()
    test_video_shorts()
    test_publish()
    test_ytqueue()
    print("TUTTO OK")
