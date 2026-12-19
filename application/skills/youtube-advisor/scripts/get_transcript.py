#!/usr/bin/env python3
"""Fetch a YouTube transcript, designed to keep working from AWS (cloud IPs).

YouTube blocks most datacenter IPs, so the fetch tries several routes in order:
  1. youtube-transcript-api, direct              (works from laptops / some IPs)
  2. youtube-transcript-api via proxy            (YT_PROXY_URL or WEBSHARE_* env)
  3. Supadata hosted transcript API              (SUPADATA_API_KEY env)
Each route is only attempted if it is configured; the report says which one won.

Output: JSON on stdout (video metadata + transcript) so the agent can read it.
"""
import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request

ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def parse_video_id(s: str) -> str:
    s = s.strip()
    if ID_RE.match(s):
        return s
    u = urllib.parse.urlparse(s)
    host = (u.hostname or "").lower()
    if host.endswith("youtu.be"):
        vid = u.path.lstrip("/").split("/")[0]
    elif host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
        q = urllib.parse.parse_qs(u.query)
        if "v" in q:
            vid = q["v"][0]
        else:
            m = re.match(r"^/(embed|shorts|live|v)/([^/?]+)", u.path)
            vid = m.group(2) if m else ""
    else:
        vid = ""
    if not ID_RE.match(vid):
        raise ValueError(f"Cannot parse a YouTube video id from: {s}")
    return vid


def fmt_ts(sec: float) -> str:
    sec = int(sec)
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"


def metadata(vid: str) -> dict:
    """Title/channel via oEmbed (no key, rarely blocked)."""
    url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(
        f"https://www.youtube.com/watch?v={vid}", safe="")
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            d = json.load(r)
        return {"title": d.get("title"), "channel": d.get("author_name")}
    except Exception:
        return {"title": None, "channel": None}


def proxy_config():
    try:
        from youtube_transcript_api.proxies import GenericProxyConfig, WebshareProxyConfig
    except Exception:
        return None, None
    user, pw = os.getenv("WEBSHARE_PROXY_USERNAME"), os.getenv("WEBSHARE_PROXY_PASSWORD")
    if user and pw:
        return WebshareProxyConfig(proxy_username=user, proxy_password=pw), "webshare"
    url = os.getenv("YT_PROXY_URL")
    if url:
        return GenericProxyConfig(http_url=url, https_url=url), "proxy"
    return None, None


def via_library(vid, langs, proxy):
    from youtube_transcript_api import YouTubeTranscriptApi
    api = YouTubeTranscriptApi(proxy_config=proxy) if proxy else YouTubeTranscriptApi()
    tl = api.list(vid)
    try:
        t = tl.find_transcript(langs)          # manual first, then auto in preferred langs
    except Exception:
        t = next(iter(tl))                     # any available track
    f = t.fetch()
    segs = [{"start": round(s.start, 1), "text": s.text.replace("\n", " ")} for s in f]
    return {"language": t.language_code, "auto_generated": t.is_generated, "segments": segs}


def _real_track(tl, lang):
    """Fetch a real (non-translated) track for `lang`, or None. No translation endpoint is used
    because YouTube blocks it first on cloud IPs."""
    try:
        t = tl.find_transcript([lang])
    except Exception:
        return None, None
    segs = [{"start": round(x.start, 1), "text": x.text.replace("\n", " ")} for x in t.fetch()]
    return segs, {"language": t.language_code, "auto_generated": t.is_generated}


def _align(base, other):
    """For each base segment, join `other` segments whose start falls in [start, next_start)."""
    rows, j = [], 0
    for i, b in enumerate(base):
        end = base[i + 1]["start"] if i + 1 < len(base) else float("inf")
        parts = []
        while j < len(other) and other[j]["start"] < end:
            parts.append(other[j]["text"]); j += 1
        rows.append((b["start"], b["text"], " ".join(parts)))
    return rows


def via_library_bilingual(vid, proxy):
    """Return time-aligned rows (start, en, ko). A missing language is left empty (None) so the
    agent can translate it; this avoids YouTube's translation endpoint."""
    from youtube_transcript_api import YouTubeTranscriptApi
    api = YouTubeTranscriptApi(proxy_config=proxy) if proxy else YouTubeTranscriptApi()
    tl = api.list(vid)
    en, en_i = _real_track(tl, "en")
    ko, ko_i = _real_track(tl, "ko")
    if en and ko:
        rows = _align(en, ko)
    elif en:
        rows = [(x["start"], x["text"], "") for x in en]
    elif ko:
        rows = [(x["start"], "", x["text"]) for x in ko]
    else:
        src = next(iter(tl))                      # any other language: agent translates both
        segs = [{"start": round(x.start, 1), "text": x.text.replace("\n", " ")} for x in src.fetch()]
        rows = [(x["start"], "", "") for x in segs]
        return {"rows": rows, "en": None, "ko": None, "source": src.language_code,
                "source_segments": segs}
    return {"rows": rows, "en": en_i, "ko": ko_i}


def via_supadata(vid, langs):
    key = os.getenv("SUPADATA_API_KEY")
    if not key:
        raise RuntimeError("SUPADATA_API_KEY not set")
    q = urllib.parse.urlencode({"url": f"https://www.youtube.com/watch?v={vid}",
                                "lang": langs[0], "text": "false"})
    req = urllib.request.Request("https://api.supadata.ai/v1/transcript?" + q,
                                 headers={"x-api-key": key})
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.load(r)
    segs = [{"start": round(c.get("offset", 0) / 1000, 1), "text": c.get("text", "")}
            for c in d.get("content", [])]
    if not segs:
        raise RuntimeError("Supadata returned no content")
    return {"language": d.get("lang"), "auto_generated": None, "segments": segs}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url", help="YouTube URL or 11-char video id")
    ap.add_argument("-l", "--lang", default="ko,en", help="preferred languages, comma separated (default ko,en)")
    ap.add_argument("-o", "--output", help="also write the full result JSON to this file")
    ap.add_argument("--max-chars", type=int, default=0,
                    help="truncate transcript text printed to stdout (0 = no limit)")
    ap.add_argument("--bilingual", action="store_true",
                    help="show English and Korean side by side per timestamp (uses YouTube auto-translation "
                         "for a missing language)")
    a = ap.parse_args()

    vid = parse_video_id(a.url)
    langs = [x.strip() for x in a.lang.split(",") if x.strip()]
    attempts, result, route = [], None, None

    if a.bilingual:
        proxies = [("direct", None)]
        px, pname = proxy_config()
        if px:
            proxies.append((pname, px))
        for name, px in proxies:
            try:
                r = via_library_bilingual(vid, px)
                break
            except ImportError:
                attempts.append({"route": name, "error": "youtube-transcript-api not installed"}); r = None
            except Exception as e:  # noqa: BLE001
                attempts.append({"route": name, "error": f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"}); r = None
        if not r:
            print(json.dumps({"ok": False, "video_id": vid, "attempts": attempts,
                              "hint": "bilingual needs youtube-transcript-api (direct or proxy); see SKILL.md"},
                             ensure_ascii=False, indent=2))
            sys.exit(1)
        if r.get("source_segments"):
            lines = [f"[{fmt_ts(x['start'])}]\n{r['source'].upper()}: {x['text']}" for x in r["source_segments"]]
            missing = "en+ko"
        else:
            lines = [f"[{fmt_ts(t)}]\nEN: {e or '(translate)'}\nKO: {k or '(translate)'}" for t, e, k in r["rows"]]
            missing = ",".join(l for l, i in (("en", r["en"]), ("ko", r["ko"])) if not i)
        out = {"ok": True, "video_id": vid, "url": f"https://www.youtube.com/watch?v={vid}",
               **metadata(vid), "route": name, "en": r["en"], "ko": r["ko"],
               "needs_translation": missing or None, "segment_count": len(lines),
               "attempts": attempts}
        text = "\n\n".join(lines)
        if a.output:
            with open(a.output, "w", encoding="utf-8") as f:
                json.dump({**out, "rows": [{"start": t, "en": e, "ko": k} for t, e, k in r["rows"]]},
                          f, ensure_ascii=False, indent=2)
            out["saved_to"] = a.output
        out["bilingual"] = text[:a.max_chars] if a.max_chars else text
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return

    routes = [("direct", lambda: via_library(vid, langs, None))]
    proxy, pname = proxy_config()
    if proxy:
        routes.append((pname, lambda: via_library(vid, langs, proxy)))
    if os.getenv("SUPADATA_API_KEY"):
        routes.append(("supadata", lambda: via_supadata(vid, langs)))

    for name, fn in routes:
        try:
            result, route = fn(), name
            break
        except ImportError:
            attempts.append({"route": name, "error": "youtube-transcript-api not installed "
                                                     "(pip install -U youtube-transcript-api)"})
        except Exception as e:  # noqa: BLE001
            attempts.append({"route": name, "error": f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"})

    if not result:
        print(json.dumps({
            "ok": False, "video_id": vid, "attempts": attempts,
            "hint": ("Likely blocked (cloud IP) or no captions. Configure YT_PROXY_URL / "
                     "WEBSHARE_PROXY_USERNAME+PASSWORD, or SUPADATA_API_KEY. "
                     "See SKILL.md 'AWS 환경 설정'.")}, ensure_ascii=False, indent=2))
        sys.exit(1)

    segs = result["segments"]
    text = "\n".join(f"[{fmt_ts(s['start'])}] {s['text']}" for s in segs)
    out = {"ok": True, "video_id": vid, "url": f"https://www.youtube.com/watch?v={vid}",
           **metadata(vid), "route": route, "language": result["language"],
           "auto_generated": result["auto_generated"],
           "duration_sec": int(segs[-1]["start"]) if segs else 0,
           "segment_count": len(segs), "char_count": len(text), "attempts": attempts}
    if a.output:
        with open(a.output, "w", encoding="utf-8") as f:
            json.dump({**out, "segments": segs}, f, ensure_ascii=False, indent=2)
        out["saved_to"] = a.output
    out["transcript"] = text[:a.max_chars] if a.max_chars else text
    if a.max_chars and len(text) > a.max_chars:
        out["truncated"] = True
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
