"""YouTube upload queue: Shorts only, newest first, with a daily limit per channel.

Why a queue: YouTube lets a project (and a channel) upload only so many videos a day. Every
Short that is ready is put in the queue; each run uploads as many as the limits allow, the most
recent source videos first, and what does not fit waits for the next run (or the next day).
Old items expire, because a news short loses its value after a day or two.

  state : data/<channel>/state/yt_queue.json   (list, counters, blocks)
  files : branch  upload-queue-<channel>  of this repository (rebuilt at every change, so the
          repository never grows: it only ever holds what is still waiting)

  python -m mp.ytqueue            upload what the limits allow
  python -m mp.ytqueue --status   show the queue
"""
import os
import sys
import tempfile
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ.setdefault("MP_ROLE", "ytqueue")

from . import publish, telegram   # noqa: E402
from .core import CFG, SHARED, SLUG, STATE, UTC, local_day, log, now, parse_iso, read_json, write_json   # noqa: E402

QUEUE = STATE / "yt_queue.json"
BLOCKS = SHARED / "yt_quota_block.json"        # project-wide: one Google project = one daily quota
BRANCH = f"upload-queue-{SLUG}"
YT = CFG.get("publish", {}).get("youtube", {})
_PT = ZoneInfo("America/Los_Angeles")           # YouTube quota resets at midnight Pacific time
_fetched = []


def _q():
    q = read_json(QUEUE, {}) or {}
    q.setdefault("items", [])
    q.setdefault("uploaded", {})
    q.setdefault("blocked", {})
    return q


def _save(q):
    for k in sorted(q["uploaded"])[:-14]:
        q["uploaded"].pop(k)
    write_json(QUEUE, q)


def limit_per_day(lang):
    """Uploads per day for one YouTube channel: channel setting, else the common one."""
    t = CFG.get("youtube", {}).get("targets", {}).get(lang, {})
    return int(t.get("max_uploads_per_day") or CFG.get("youtube", {}).get("max_uploads_per_day")
               or YT.get("shorts_per_day", 3))


def max_age_hours():
    return float(CFG.get("youtube", {}).get("queue_max_age_hours") or YT.get("queue_max_age_hours", 48))


# ------------------------------------------------------------------ files on the branch
def _fetch():
    if not _fetched:
        try:
            publish._git("fetch", "-q", "--depth=1", "origin", f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}")
        except Exception:
            pass                # no branch yet
        _fetched.append(1)


def _has(blob):
    try:
        publish._git("cat-file", "-e", blob)
        return True
    except Exception:
        return False


def _sync(items):
    """Make the branch hold exactly the files of the items still waiting."""
    if not os.environ.get("GITHUB_REPOSITORY"):
        return                  # outside GitHub there is nowhere to park the files
    live = [i for i in items if _has(i["blob"])]
    if not live:
        try:
            publish._git("push", "-q", "origin", "--delete", BRANCH)
        except Exception:
            pass
        return
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        for i in live:
            publish._git("update-index", "--add", "--cacheinfo", f"100644,{i['blob']},{i['id']}.mp4", env=env)
        tree = publish._git("write-tree", env=env)
        commit = publish._git("-c", "user.name=market-pulse-bot", "-c", "user.email=bot@users.noreply.github.com",
                              "commit-tree", tree, "-m", f"yt queue {SLUG}")
    publish._git("push", "-f", "-q", "origin", f"{commit}:refs/heads/{BRANCH}")


def _write_out(item, dest):
    data = publish.subprocess.run(["git", "cat-file", "blob", item["blob"]], capture_output=True)
    if data.returncode != 0:
        raise RuntimeError("file mancante nella coda")
    Path(dest).write_bytes(data.stdout)


# ------------------------------------------------------------------ queue
def enqueue(lang, mp4, title, description, tags, published=None, kind="short", ref=""):
    """Add one finished vertical video. Never raises: a queue problem must not stop production."""
    if not publish.active() or not publish.yt_ready(lang) or publish.yt_mode() == "off":
        return False
    try:
        ref = publish.slug_ref(ref or Path(mp4).stem)
        q = _q()
        if any(i["id"] == ref for i in q["items"]):
            return False
        _fetch()
        blob = publish._git("hash-object", "-w", str(mp4))
        q["items"].append({"id": ref, "lang": lang, "kind": kind, "title": title[:100], "description": description,
                           "tags": list(tags or []), "published": published, "added": now().isoformat(),
                           "blob": blob})
        _sync(q["items"])
        _save(q)
        log(f"    in coda per YouTube {lang.upper()}: {title[:60]}")
        return True
    except Exception as e:
        log(f"    coda YouTube: non riuscito ({publish._safe(e)[:120]})")
        return False


def _order(item):
    t = parse_iso(item.get("published") or "") or parse_iso(item["added"]) or now()
    return -t.timestamp()                       # newest first


def _blocked(q, lang):
    for until in (q["blocked"].get(lang), (read_json(BLOCKS, {}) or {}).get(publish.secret_name("client_id"))):
        t = parse_iso(until or "")
        if t and t > now():
            return until
    return None


def _next_pt_midnight():
    n = datetime.now(_PT)
    return (n.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).astimezone(UTC).isoformat()


def drain():
    if not publish.active():
        log("YouTube: pubblicazione spenta in questa esecuzione")
        return 0
    q = _q()
    cutoff = now() - timedelta(hours=max_age_hours())
    expired = [i for i in q["items"] if (parse_iso(i.get("published") or "") or parse_iso(i["added"])) < cutoff]
    q["items"] = [i for i in q["items"] if i not in expired]
    if expired:
        log(f"  scaduti e tolti dalla coda: {len(expired)}")
    if not q["items"]:
        _save(q)
        _sync([])
        return 0
    _fetch()
    day, report, notify = local_day(), [], False
    for lang in sorted({i["lang"] for i in q["items"]}):
        mine = sorted((i for i in q["items"] if i["lang"] == lang), key=_order)
        cap, done = limit_per_day(lang), q["uploaded"].get(f"{day}:{lang}", 0)
        sent, why = 0, ""
        for it in mine:
            if done >= cap:
                why = f"limite di {cap} al giorno raggiunto"
                break
            until = _blocked(q, lang)
            if until:
                why = f"YouTube e' pieno fino a {until[:16]} UTC"
                break
            if not _has(it["blob"]):
                log(f"  file perso, tolto dalla coda: {it['title'][:50]}")
                q["items"].remove(it)
                continue
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "v.mp4"
                try:
                    _write_out(it, path)
                    vid = publish.yt_upload(lang, path, it["title"], it["description"], it["tags"], short=True)
                except publish.YTLimit as e:
                    if e.reason == "quotaExceeded":
                        b = read_json(BLOCKS, {}) or {}
                        b[publish.secret_name("client_id")] = until = _next_pt_midnight()
                        write_json(BLOCKS, b)
                    else:                        # uploadLimitExceeded: the channel's own limit
                        q["blocked"][lang] = until = (now() + timedelta(hours=6)).isoformat()
                    why = f"YouTube ha detto {e.reason}: riprovo dopo {until[:16]} UTC"
                    notify = True
                    break
                except Exception as e:
                    report.append(f"{lang.upper()}: caricamento fallito: {publish._safe(e)[:140]}")
                    notify = True
                    log(f"  caricamento fallito: {publish._safe(e)[:160]}")
                    break
            q["items"].remove(it)
            done += 1
            sent += 1
            notify = True
            q["uploaded"][f"{day}:{lang}"] = done
            _save(q)                              # recorded at once: never upload twice
            log(f"  caricato su YouTube {lang.upper()}: {it['title'][:60]} ({vid})")
        left = len([i for i in q["items"] if i["lang"] == lang])
        if sent or why:
            report.append(f"{lang.upper()}: {sent} caricati ({publish.yt_mode()}), {left} in coda"
                          + (f" - {why}" if why else ""))
    _save(q)
    _sync(q["items"])
    if report and notify:
        telegram.message("▶️ YouTube Shorts\n- " + "\n- ".join(report))
    elif report:
        log("  " + " | ".join(report))
    return sum(1 for _ in report)


def main():
    if "--status" in sys.argv:
        q = _q()
        for i in sorted(q["items"], key=_order):
            print(f"{i['lang']} {i.get('published', '')[:16]} {i['title'][:70]}")
        print(f"{len(q['items'])} in coda; caricati: {q['uploaded']}; blocchi: {q['blocked']}")
        return 0
    drain()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        traceback.print_exc()
        telegram.message(f"❌ Coda YouTube interrotta: {publish._safe(e)[:300]}\n{telegram.run_link()}")
        sys.exit(1)
