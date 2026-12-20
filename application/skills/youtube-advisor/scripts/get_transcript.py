#!/usr/bin/env python3
"""YouTube transcript -> JSON summary input and/or a Markdown script file. AWS-friendly.

YouTube blocks most datacenter IPs, so the fetch tries several routes in order:
  1. youtube-transcript-api, direct              (works from laptops / some IPs)
  2. youtube-transcript-api via proxy            (YT_PROXY_URL or WEBSHARE_* env)
  3. Supadata hosted transcript API              (SUPADATA_API_KEY env; Korean and English)

Markdown script rules (--md):
  * Always write English and Korean together.
  * If one language is missing, the agent translates it before the Markdown is written:
        step 1  get_transcript.py URL --md out.md        -> writes out.blocks.json, prints pending_translation
        step 2  get_transcript.py --show out.blocks.json --range 0-39   (agent translates, saves ["...", ...])
        step 3  get_transcript.py --render out.blocks.json --translations ko1.json ko2.json --md out.md
"""
import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request

ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
SUPADATA_SECRET_NAME = "supadataapikey"


def ensure_supadata_key():
    """Use SUPADATA_API_KEY from env, else the shared Secrets Manager secret."""
    if (os.environ.get("SUPADATA_API_KEY") or "").strip():
        return
    try:
        import boto3
        region = (
            os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or "us-west-2"
        )
        client = boto3.client("secretsmanager", region_name=region)
        raw = (client.get_secret_value(SecretId=SUPADATA_SECRET_NAME).get("SecretString") or "").strip()
        key = ""
        if raw.startswith("{"):
            data = json.loads(raw)
            if isinstance(data, dict):
                for name in ("supadata_api_key", "SUPADATA_API_KEY", "key", "value"):
                    value = data.get(name)
                    if isinstance(value, str) and value.strip():
                        key = value.strip()
                        break
        elif raw:
            key = raw
        if key:
            os.environ["SUPADATA_API_KEY"] = key
    except Exception:
        return


# ---------------------------------------------------------------- helpers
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


# ---------------------------------------------------------------- fetching
def _segs(fetched):
    return [{"start": round(x.start, 1), "text": x.text.replace("\n", " ")} for x in fetched]


def tracks_library(vid, proxy):
    """Real (non-translated) tracks only: {lang: {segments, auto_generated}}.
    YouTube's own translation endpoint is never used (blocked first on cloud IPs)."""
    from youtube_transcript_api import YouTubeTranscriptApi
    api = YouTubeTranscriptApi(proxy_config=proxy) if proxy else YouTubeTranscriptApi()
    tl = api.list(vid)
    out = {}
    for lang in ("ko", "en"):
        try:
            t = tl.find_transcript([lang])
        except Exception:
            continue
        out[lang] = {"segments": _segs(t.fetch()), "auto_generated": t.is_generated}
    if not out:                                   # some other language: take the first track
        t = next(iter(tl))
        out[t.language_code.split("-")[0]] = {"segments": _segs(t.fetch()), "auto_generated": t.is_generated}
    return out


def _wanted_langs(langs):
    wanted = []
    for lang in ("ko", "en", *(langs or [])):
        code = (lang or "").strip().split("-")[0].lower()
        if code and code not in wanted:
            wanted.append(code)
    return wanted or ["ko", "en"]


def _supadata_track(vid, lang, key):
    """Fetch one native Supadata track. Ignore fallback tracks in another language."""
    q = urllib.parse.urlencode({"url": f"https://www.youtube.com/watch?v={vid}",
                                "lang": lang, "text": "false", "mode": "native"})
    req = urllib.request.Request("https://api.supadata.ai/v1/transcript?" + q, headers={"x-api-key": key})
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.load(r)
    got = (d.get("lang") or "").split("-")[0].lower()
    if got and got != lang:
        return None
    segs = [{"start": round(c.get("offset", 0) / 1000, 1), "text": c.get("text", "")}
            for c in d.get("content", []) if (c.get("text") or "").strip()]
    if not segs:
        return None
    return {"segments": segs, "auto_generated": None}


def tracks_supadata(vid, langs):
    key = os.getenv("SUPADATA_API_KEY")
    if not key:
        raise RuntimeError("SUPADATA_API_KEY not set")
    out, errors = {}, []
    for lang in _wanted_langs(langs):
        try:
            track = _supadata_track(vid, lang, key)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{lang}: {type(e).__name__}")
            continue
        if track:
            out[lang] = track
    if not out:
        detail = ", ".join(errors) if errors else "no Korean or English track"
        raise RuntimeError(f"Supadata returned no content ({detail})")
    return out


def fetch_tracks(vid, langs):
    ensure_supadata_key()
    routes = [("direct", lambda: tracks_library(vid, None))]
    proxy, pname = proxy_config()
    if proxy:
        routes.append((pname, lambda: tracks_library(vid, proxy)))
    if os.getenv("SUPADATA_API_KEY"):
        routes.append(("supadata", lambda: tracks_supadata(vid, langs)))
    attempts = []
    for name, fn in routes:
        try:
            tracks = fn()
            if name != "supadata" and os.getenv("SUPADATA_API_KEY"):
                missing = [lang for lang in ("ko", "en") if lang not in tracks]
                if missing:
                    try:
                        extra = tracks_supadata(vid, missing)
                        tracks.update({code: track for code, track in extra.items() if code not in tracks})
                    except Exception as e:  # noqa: BLE001
                        attempts.append({"route": "supadata",
                                         "error": f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"})
            return tracks, name, attempts
        except ImportError:
            attempts.append({"route": name, "error": "youtube-transcript-api not installed "
                                                     "(pip install -U youtube-transcript-api)"})
        except Exception as e:  # noqa: BLE001
            attempts.append({"route": name, "error": f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"})
    return None, None, attempts


# ---------------------------------------------------------------- blocks
def _align(base, other):
    """Join `other` segments into each base segment's time window [start, next_start)."""
    rows, j = [], 0
    for i, b in enumerate(base):
        end = base[i + 1]["start"] if i + 1 < len(base) else float("inf")
        parts = []
        while j < len(other) and other[j]["start"] < end:
            parts.append(other[j]["text"]); j += 1
        rows.append({"start": b["start"], "source": b["text"], "orig": b["text"], "ko": " ".join(parts)})
    return rows


def _group(rows, block_sec):
    """Merge tiny caption lines into ~block_sec paragraphs so the markdown reads well."""
    out, cur = [], None
    for r in rows:
        if cur is None:
            cur = dict(r)
        else:
            cur["source"] = (cur.get("source", "") + " " + r.get("source", "")).strip()
            cur["orig"] = (cur["orig"] + " " + r["orig"]).strip()
            cur["ko"] = (cur["ko"] + " " + r["ko"]).strip()
        if r["start"] - cur["start"] >= block_sec:
            out.append(cur); cur = None
    if cur:
        out.append(cur)
    return out


def missing_langs(tracks):
    missing = []
    if "en" not in tracks:
        missing.append("en")
    if "ko" not in tracks:
        missing.append("ko")
    return missing


def build_blocks(tracks, block_sec):
    """-> (mode, orig_lang, blocks). Final script always targets English + Korean."""
    missing = missing_langs(tracks)
    if not missing:
        rows, mode, ol = _align(tracks["en"]["segments"], tracks["ko"]["segments"]), "both", "en"
    elif "ko" in tracks:
        rows = [{"start": s["start"], "source": s["text"], "orig": "", "ko": s["text"]}
                for s in tracks["ko"]["segments"]]
        mode, ol = "translate", "ko"
    elif "en" in tracks:
        rows = [{"start": s["start"], "source": s["text"], "orig": s["text"], "ko": ""}
                for s in tracks["en"]["segments"]]
        mode, ol = "translate", "en"
    else:
        ol = next(iter(tracks))
        rows = [{"start": s["start"], "source": s["text"], "orig": s["text"], "ko": ""}
                for s in tracks[ol]["segments"]]
        mode = "translate"
    return mode, ol, _group(rows, block_sec)


def apply_translations(blocks, missing, translations=None, translations_en=None):
    if missing == ["ko"]:
        if translations is None:
            return False
        if len(translations) != len(blocks):
            raise ValueError(f"translations has {len(translations)} items but there are {len(blocks)} blocks")
        for block, korean in zip(blocks, translations):
            block["ko"] = korean
        return True
    if missing == ["en"]:
        english = translations_en if translations_en is not None else translations
        if english is None:
            return False
        if len(english) != len(blocks):
            raise ValueError(f"translations has {len(english)} items but there are {len(blocks)} blocks")
        for block, text in zip(blocks, english):
            block["orig"] = text
        return True
    if missing == ["en", "ko"]:
        if translations is None or translations_en is None:
            return False
        if len(translations) != len(blocks) or len(translations_en) != len(blocks):
            raise ValueError("English and Korean translations must match the block count")
        for block, korean, english in zip(blocks, translations, translations_en):
            block["ko"] = korean
            block["orig"] = english
        return True
    return False


# ---------------------------------------------------------------- markdown
def render_md(meta, blocks, mode, orig_lang, translated):
    vid, url = meta["video_id"], meta["url"]
    title = meta.get("title") or vid
    translated_en = bool(meta.get("translated_en"))
    translated_ko = bool(meta.get("translated_ko")) if "translated_ko" in meta else bool(translated)
    lines = [f"# {title}", "",
             f"- 채널: {meta.get('channel') or '-'}",
             f"- 영상: {url}",
             "- 자막 언어: 영어 + 한국어",
             f"- 자막 종류: {meta.get('track_kind')}"]
    if translated_en or translated_ko:
        lines.append("- 빠진 언어는 원문 자막을 AI가 번역한 것이라 오역이 있을 수 있습니다.")
    lines += ["- 시간(예: `0:30`)을 누르면 영상의 해당 지점으로 이동합니다.", "", "## 스크립트", ""]
    for b in blocks:
        t = int(b["start"])
        lines.append(f"### [{fmt_ts(t)}]({url}&t={t}s)")
        lines.append(f"**EN{'(번역)' if translated_en else ''}** {b.get('orig') or ''}")
        lines.append("")
        lines.append(f"**KO{'(번역)' if translated_ko else ''}** {b.get('ko') or ''}")
        lines.append("")
    return "\n".join(lines)


def fail(obj, code=1):
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    sys.exit(code)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url", nargs="?", help="YouTube URL or 11-char video id")
    ap.add_argument("-l", "--lang", default="ko,en", help="preferred language for the JSON transcript (default ko,en)")
    ap.add_argument("--md", help="write the Markdown script to this path")
    ap.add_argument("--block-sec", type=int, default=30, help="paragraph length of the markdown blocks (default 30)")
    ap.add_argument("--render", help="blocks JSON written by a previous run (skips fetching)")
    ap.add_argument("--translations", nargs="+", help="JSON files holding the missing-language strings, in block order")
    ap.add_argument("--translations-en", nargs="+", help="JSON files holding English strings when both languages are missing")
    ap.add_argument("--show", help="print blocks of a blocks JSON for translation")
    ap.add_argument("--range", default="", help="with --show: e.g. 0-39")
    ap.add_argument("-o", "--output", help="also save the full JSON result here")
    ap.add_argument("--max-chars", type=int, default=0, help="truncate printed transcript (0 = no limit)")
    a = ap.parse_args()

    # ---- --show: print blocks for the agent to translate
    if a.show:
        d = json.load(open(a.show, encoding="utf-8"))
        lo, hi = 0, len(d["blocks"]) - 1
        if a.range:
            x, _, y = a.range.partition("-")
            lo, hi = int(x), min(int(y or x), hi)
        for i in range(lo, hi + 1):
            block = d["blocks"][i]
            source = block.get("source") or block.get("orig") or block.get("ko") or ""
            print(f"{i}\t[{fmt_ts(block['start'])}]\t{source}")
        print(f"# blocks {lo}-{hi} of {len(d['blocks'])}", file=sys.stderr)
        return

    # ---- obtain blocks (fetch or --render)
    if a.render:
        d = json.load(open(a.render, encoding="utf-8"))
        meta, mode, ol, blocks = d["meta"], d["mode"], d["orig_lang"], d["blocks"]
        missing = d.get("missing_langs") or meta.get("missing_langs") or []
        attempts, route = [], meta.get("route")
    else:
        if not a.url:
            ap.error("url is required unless --render/--show is used")
        vid = parse_video_id(a.url)
        langs = [x.strip() for x in a.lang.split(",") if x.strip()]
        tracks, route, attempts = fetch_tracks(vid, langs)
        if not tracks:
            fail({"ok": False, "video_id": vid, "attempts": attempts,
                  "hint": ("Likely blocked (cloud IP) or no captions. Configure YT_PROXY_URL / "
                           "WEBSHARE_PROXY_USERNAME+PASSWORD, or SUPADATA_API_KEY. "
                           "See SKILL.md 'AWS 환경 설정'.")})
        mode, ol, blocks = build_blocks(tracks, a.block_sec)
        missing = missing_langs(tracks)
        main_lang = "ko" if "ko" in tracks else ("en" if "en" in tracks else ol)
        kinds = {l: ("자동 생성" if t["auto_generated"] else "수동" if t["auto_generated"] is False else "-")
                 for l, t in tracks.items()}
        meta = {"video_id": vid, "url": f"https://www.youtube.com/watch?v={vid}", **metadata(vid),
                "route": route, "track_kind": ", ".join(f"{l.upper()}: {k}" for l, k in kinds.items())}
        segs = tracks[main_lang]["segments"]
        transcripts = {code: "\n".join(f"[{fmt_ts(s['start'])}] {s['text']}" for s in track["segments"])
                       for code, track in tracks.items() if code in ("ko", "en")}
        text = transcripts.get(main_lang) or "\n".join(f"[{fmt_ts(s['start'])}] {s['text']}" for s in segs)
        out = {"ok": True, **meta, "mode": mode, "tracks": {l: {"auto_generated": t["auto_generated"],
               "segments": len(t["segments"])} for l, t in tracks.items()},
               "duration_sec": int(segs[-1]["start"]) if segs else 0, "block_count": len(blocks),
               "attempts": attempts, "transcript_lang": main_lang,
               "pending_translation": bool(missing), "missing_langs": missing,
               "translate_to": ",".join(missing), "markdown_filename": f"{vid}.md",
               "transcript": text[:a.max_chars] if a.max_chars else text,
               "transcripts": {code: (body[:a.max_chars] if a.max_chars else body)
                               for code, body in transcripts.items()}}
        if a.max_chars and len(text) > a.max_chars:
            out["truncated"] = True
        if a.output:
            json.dump({**out, "transcript": text, "transcripts": transcripts}, open(a.output, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            out["saved_to"] = a.output

    # ---- translations
    translated = False
    if missing and (a.translations or a.translations_en):
        filled = []
        for p in a.translations or []:
            filled += json.load(open(p, encoding="utf-8"))
        filled_en = []
        for p in a.translations_en or []:
            filled_en += json.load(open(p, encoding="utf-8"))
        try:
            translated = apply_translations(
                blocks, missing, filled or None, filled_en or None
            )
        except ValueError as e:
            fail({"ok": False, "error": str(e)})
        if not translated:
            fail({"ok": False, "error": "missing translation lists for " + ",".join(missing)})
        meta["translated_en"] = "en" in missing
        meta["translated_ko"] = "ko" in missing
        missing = []
        mode = "both"

    # ---- markdown
    if a.md:
        blocks_path = os.path.splitext(a.md)[0] + ".blocks.json"
        if missing:
            meta["missing_langs"] = missing
            json.dump({"meta": meta, "mode": mode, "orig_lang": ol, "missing_langs": missing, "blocks": blocks},
                      open(blocks_path, "w", encoding="utf-8"), ensure_ascii=False)
            target = "영어" if missing == ["en"] else "한국어" if missing == ["ko"] else "영어와 한국어"
            res = {"ok": True, "pending_translation": True, "blocks_file": blocks_path,
                   "block_count": len(blocks), "orig_lang": ol, "missing_langs": missing,
                   "translate_to": ",".join(missing), "title": meta.get("title"),
                   "next": (f"Translate blocks to {target} in chunks of ~40: "
                            f"`--show {blocks_path} --range 0-39` -> save a JSON list of translated strings per chunk, then "
                            f"`--render {blocks_path} --translations <files in order> --md {a.md}`")}
            if not a.render:
                res["summary_input"] = {k: out[k] for k in ("transcript_lang", "duration_sec", "transcript")}
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return
        markdown = render_md(meta, blocks, mode, ol, translated)
        open(a.md, "w", encoding="utf-8").write(markdown)
        if a.render:
            print(json.dumps({"ok": True, "md": a.md, "mode": mode, "block_count": len(blocks),
                              "markdown": markdown}, ensure_ascii=False))
            return
        out["md"] = a.md
        out["markdown"] = markdown
        out["mode"] = mode
        out["pending_translation"] = False
    elif not missing and not a.render:
        out["markdown"] = render_md(meta, blocks, mode, ol, translated)
    if not a.render:
        print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
