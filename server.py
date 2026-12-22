#!/usr/bin/env python3
"""Alexa Custom Skill HTTPS backend for controlling Apple TV via pyatv."""

import asyncio
import base64
import difflib
import json
import logging
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, quote_plus, urlparse

import httpx
import pyatv
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pyatv.const import PowerState, Protocol
from pyytlounge import YtLoungeApi

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("appletv-alexa")

BASE_DIR = Path.home() / "appletv-alexa"
ATV_CONFIG_PATH = BASE_DIR / "atv_config.json"
APPS_PATH = BASE_DIR / "installed_apps.json"
FAVORITES_PATH = BASE_DIR / "favorites.json"
SKILL_CONFIG_PATH = BASE_DIR / "skill_config.json"
YT_LOUNGE_PATH = BASE_DIR / "yt_lounge.json"
YTDLP_BIN = str(BASE_DIR / ".venv" / "bin" / "yt-dlp")

APP_ALIASES: dict[str, str] = {
    "youtube": "YouTube",
    "you tube": "YouTube",
    "netflix": "Netflix",
    "prime": "Prime Video",
    "prime video": "Prime Video",
    "amazon": "Prime Video",
    "amazon prime": "Prime Video",
    "amazon prime video": "Prime Video",
    "disney": "Disney+",
    "disney plus": "Disney+",
    "disney+": "Disney+",
    "hbo": "HBO Max",
    "hbo max": "HBO Max",
    "max": "HBO Max",
    "hotstar": "JioHotstar",
    "jio hotstar": "JioHotstar",
    "jiohotstar": "JioHotstar",
    "jiocinema": "JioCinema",
    "jio cinema": "JioCinema",
    "plex": "Plex",
    "apple tv": "TV",
    "tv": "TV",
    "sony liv": "Sony LIV",
    "sonyliv": "Sony LIV",
    "zee 5": "Zee 5",
    "zee five": "Zee 5",
    "zee5": "Zee 5",
    "itvx": "ITVX",
    "itv": "ITVX",
    "itv x": "ITVX",
    "crunchyroll": "Crunchyroll",
    "crunchy roll": "Crunchyroll",
    "twitch": "Twitch",
    "infuse": "Infuse",
    "vlc": "VLC",
    "mubi": "MUBI",
    "music": "Music",
    "apple music": "Music",
    "steam": "Steam Link",
    "steam link": "Steam Link",
    "photos": "Photos",
    "podcasts": "Podcasts",
    "settings": "Settings",
}

JUSTWATCH_SERVICE_KEYWORDS: dict[str, list[str]] = {
    "Netflix": ["netflix"],
    "Prime Video": ["amazon prime", "prime video"],
    "Disney+": ["disney plus", "disney+"],
    "HBO Max": ["max", "hbo"],
    "ITVX": ["itvx"],
    "Crunchyroll": ["crunchyroll"],
    "MUBI": ["mubi"],
    "TV": ["apple tv"],
}

app = FastAPI(title="Apple TV Alexa Bridge")
atv_lock = asyncio.Lock()
_cert_cache: dict[str, x509.Certificate] = {}


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        log.warning("Failed reading %s: %s", path, exc)
        return default


def resolve_app_name(spoken: str) -> tuple[Optional[str], Optional[str]]:
    """Map spoken app name to (display_name, bundle_id)."""
    apps: dict[str, str] = load_json(APPS_PATH, {})
    if not spoken:
        return None, None
    key = spoken.strip().lower()
    if key in APP_ALIASES:
        target = APP_ALIASES[key]
        if target in apps:
            return target, apps[target]

    lower_map = {k.lower(): (k, v) for k, v in apps.items()}
    if key in lower_map:
        return lower_map[key]

    matches = difflib.get_close_matches(key, list(lower_map.keys()), n=1, cutoff=0.55)
    if matches:
        return lower_map[matches[0]]
    return None, None


async def connect_atv():
    cfg = load_json(ATV_CONFIG_PATH, {})
    if not cfg:
        raise RuntimeError("atv_config.json not found")

    loop = asyncio.get_running_loop()
    last_exc: Optional[Exception] = None
    for attempt in range(2):
        try:
            hosts = [cfg["address"]] if attempt == 0 else None
            if hosts:
                atvs = await pyatv.scan(loop, hosts=hosts, timeout=5)
            else:
                atvs = []
            if not atvs:
                atvs = await pyatv.scan(loop, identifier=cfg.get("identifier"), timeout=6)
            if not atvs:
                raise RuntimeError(f"Apple TV '{cfg.get('name')}' not found on network")

            conf = atvs[0]
            creds = cfg.get("credentials", {})
            if creds.get("companion"):
                conf.set_credentials(Protocol.Companion, creds["companion"])
            if creds.get("airplay"):
                conf.set_credentials(Protocol.AirPlay, creds["airplay"])

            return await pyatv.connect(conf, loop)
        except Exception as exc:
            last_exc = exc
            log.warning("connect_atv attempt %d failed: %s", attempt + 1, exc)
            await asyncio.sleep(0.5)

    raise RuntimeError(f"Could not connect to Apple TV after retries: {last_exc}")


async def ensure_awake(atv) -> bool:
    """Wake Apple TV if asleep. Returns True if we just woke it from sleep."""
    try:
        state = atv.power.power_state
        if state != PowerState.On:
            log.info("Apple TV power state is %s -> turning on", state)
            await atv.power.turn_on()
            # Give TV HDMI-CEC handshake time to settle so apps (esp. YouTube) don't open with broken aspect ratio
            await asyncio.sleep(5.0)
            return True
        else:
            log.info("Apple TV is already on")
            return False
    except Exception as exc:
        log.warning("Power state check warning: %s â€” attempting turn_on", exc)
        try:
            await atv.power.turn_on()
            await asyncio.sleep(5.0)
            return True
        except Exception as inner:
            log.warning("turn_on fallback failed: %s", inner)
            return False


async def search_youtube_id(query: str) -> Optional[tuple[str, str]]:
    """Return (video_id, title) for top YouTube search result."""
    def _run():
        p = subprocess.run(
            [
                YTDLP_BIN,
                "--no-warnings",
                "--flat-playlist",
                "--print",
                "%(id)s\t%(title)s",
                f"ytsearch1:{query}",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if p.returncode != 0 or not p.stdout.strip():
            log.error("yt-dlp search failed: %s", p.stderr.strip())
            return None
        line = p.stdout.strip().splitlines()[0]
        if "\t" in line:
            vid, title = line.split("\t", 1)
            return vid.strip(), title.strip()
        return None

    return await asyncio.to_thread(_run)


async def resolve_playlist_first_video(list_id: str) -> Optional[tuple[str, str]]:
    """Return (first_video_id, title) for a public/unlisted YouTube playlist."""
    def _run():
        pl_url = f"https://www.youtube.com/playlist?list={list_id}"
        p = subprocess.run(
            [
                YTDLP_BIN,
                "--no-warnings",
                "--flat-playlist",
                "--playlist-items",
                "1",
                "--print",
                "%(id)s\t%(title)s",
                pl_url,
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if p.returncode != 0 or not p.stdout.strip():
            return None
        line = p.stdout.strip().splitlines()[0]
        if "\t" in line:
            vid, title = line.split("\t", 1)
            return vid.strip(), title.strip()
        return None

    return await asyncio.to_thread(_run)


async def search_youtube_playlist(query: str) -> Optional[tuple[str, str, str]]:
    """Return (list_id, first_video_id, playlist_title) for a public YouTube playlist search."""
    cleaned = re.sub(r"\bplaylist\b", "", query, flags=re.IGNORECASE).strip() or query

    def _run():
        search_url = f"https://www.youtube.com/results?search_query={quote_plus(cleaned)}&sp=EgIQAw%253D%253D"
        p = subprocess.run(
            [
                YTDLP_BIN,
                "--no-warnings",
                "--flat-playlist",
                "--playlist-items",
                "1:5",
                "-J",
                search_url,
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if p.returncode != 0 or not p.stdout.strip():
            log.error("yt-dlp playlist search failed: %s", p.stderr.strip())
            return None
        data = json.loads(p.stdout)
        entries = data.get("entries") or []
        if not entries:
            return None
        # Prefer playlists where the query terms match channel/uploader or title closely
        q_lower = cleaned.lower()
        entries.sort(
            key=lambda e: (
                q_lower in (e.get("channel") or e.get("uploader") or "").lower(),
                q_lower in (e.get("title") or "").lower(),
            ),
            reverse=True,
        )
        chosen = entries[0]
        return chosen.get("id", ""), chosen.get("title", cleaned)

    pl_match = await asyncio.to_thread(_run)
    if not pl_match or not pl_match[0]:
        return None
    list_id, pl_title = pl_match
    first = await resolve_playlist_first_video(list_id)
    first_vid = first[0] if first else ""
    return list_id, first_vid, pl_title


def parse_youtube_favorite(val: str) -> Optional[tuple[Optional[str], Optional[str]]]:
    """Extract (video_id, list_id) if val is a YouTube video/playlist URL or bare 11-char video ID."""
    val = val.strip()
    if len(val) == 11 and "/" not in val and " " not in val:
        return val, None
    parsed = urlparse(val)
    host = (parsed.hostname or "").lower()
    if "youtube.com" in host or "youtu.be" in host:
        qs = parse_qs(parsed.query)
        vid = (qs.get("v") or [None])[0]
        if not vid and "youtu.be" in host and parsed.path.strip("/"):
            vid = parsed.path.strip("/").split("/")[0]
        list_id = (qs.get("list") or [None])[0]
        if vid or list_id:
            return vid, list_id
    return None


async def play_youtube_in_native_app(video_id: str, title: str, list_id: Optional[str] = None) -> bool:
    """Cast a video ID (and optional playlist ID) directly into the native Apple TV YouTube app."""
    auth_data = load_json(YT_LOUNGE_PATH, None)
    if not auth_data:
        log.warning("yt_lounge.json not configured yet â€” cannot cast video %s to YouTube app", video_id)
        return False

    async with YtLoungeApi("Alexa Apple TV") as api:
        api.load_auth_state(auth_data)
        try:
            await api.refresh_auth()
            # Persist refreshed lounge token
            YT_LOUNGE_PATH.write_text(json.dumps(api.store_auth_state(), indent=2) + "\n", encoding="utf-8")
        except Exception as exc:
            log.warning("YouTube Lounge refresh_auth warning: %s", exc)

        # Wait briefly for the YouTube app to come online on Apple TV after launching
        for attempt in range(8):
            try:
                if await api.is_available():
                    break
            except Exception as exc:
                log.debug("YouTube Lounge availability check %d: %s", attempt, exc)
            await asyncio.sleep(1.0)

        connected = await api.connect()
        if not connected:
            log.error("Failed to connect to YouTube Lounge session on Apple TV")
            return False

        # Send full MDX setPlaylist payload (matching YouTube mobile app)
        params: dict[str, str] = {
            "currentIndex": "0",
            "currentTime": "0",
        }
        if list_id:
            params["listId"] = list_id
        if video_id:
            params["videoId"] = video_id
            if not list_id:
                params["videoIds"] = video_id

        ok = await api._command("setPlaylist", params)
        log.info("YouTube Lounge setPlaylist(video=%s, list=%s, %r) -> %s", video_id, list_id, title, ok)
        await asyncio.sleep(2.0)
        try:
            await api.play()
        except Exception:
            pass
        await asyncio.sleep(2.0)
        # Do NOT call api.disconnect() (which sends TYPE=terminate and kills the cast popup/playback!)
        return bool(ok)


async def search_justwatch(query: str, service_name: str, country: str = "GB") -> Optional[tuple[str, str]]:
    """Return (title, deep_link_url) for a streaming service via JustWatch GraphQL."""
    keywords = JUSTWATCH_SERVICE_KEYWORDS.get(service_name, [service_name.lower()])
    gql = {
        "query": """query($q: String!, $c: Country!) {
          popularTitles(country: $c, first: 8, filter: {searchQuery: $q}) {
            edges {
              node {
                content(country: $c, language: "en") { title }
                offers(country: $c, platform: WEB) {
                  standardWebURL
                  package { clearName }
                }
              }
            }
          }
        }""",
        "variables": {"q": query, "c": country},
    }
    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.post(
            "https://apis.justwatch.com/graphql",
            json=gql,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        resp.raise_for_status()
        data = resp.json()

    edges = data.get("data", {}).get("popularTitles", {}).get("edges", [])
    for edge in edges:
        node = edge.get("node", {})
        title = node.get("content", {}).get("title", "")
        for offer in node.get("offers", []):
            pkg = (offer.get("package", {}).get("clearName") or "").lower()
            url = offer.get("standardWebURL")
            if url and any(kw in pkg for kw in keywords):
                return title, url
    return None


async def run_atv_action(action: str, **kwargs: Any) -> None:
    yt_to_cast: Optional[tuple[str, str, Optional[str]]] = None

    async with atv_lock:
        try:
            atv = await connect_atv()
        except Exception as exc:
            log.error("Failed connecting to Apple TV for %s: %s", action, exc)
            return

        try:
            if action == "turn_on":
                await ensure_awake(atv)

            elif action == "turn_off":
                await atv.power.turn_off()
                log.info("Apple TV turned off")

            elif action == "launch_app":
                app_name = kwargs.get("app_name", "")
                display, bundle_id = resolve_app_name(app_name)
                if not bundle_id:
                    log.warning("Unknown app requested: %r", app_name)
                    return
                await ensure_awake(atv)
                await atv.apps.launch_app(bundle_id)
                log.info("Launched app %s (%s)", display, bundle_id)

            elif action == "play_media":
                query = (kwargs.get("query") or "").strip()
                spoken_app = (kwargs.get("app_name") or "").strip()
                skill_cfg = load_json(SKILL_CONFIG_PATH, {})
                country = skill_cfg.get("country", "GB")

                # Check favorites override first
                favs: dict[str, Any] = load_json(FAVORITES_PATH, {})
                fav_key = query.lower()
                if fav_key in favs:
                    val = favs[fav_key]
                    await ensure_awake(atv)
                    yt_fav = parse_youtube_favorite(val) if isinstance(val, str) else None
                    if yt_fav:
                        vid, list_id = yt_fav
                        if list_id and not vid:
                            first = await resolve_playlist_first_video(list_id)
                            vid = first[0] if first else ""
                        await atv.apps.launch_app("com.google.ios.youtube")
                        yt_to_cast = (vid or "", query, list_id)
                    else:
                        await atv.apps.launch_app(val)
                        await asyncio.sleep(4.0)
                        await atv.remote_control.select()
                    log.info("Launched favorite %r -> %s", query, val)
                    return

                display_app, bundle_id = resolve_app_name(spoken_app) if spoken_app else ("YouTube", "com.google.ios.youtube")
                if not display_app:
                    display_app, bundle_id = "YouTube", "com.google.ios.youtube"

                await ensure_awake(atv)

                if display_app == "YouTube":
                    # Always open the native YouTube app on Apple TV first
                    await atv.apps.launch_app("com.google.ios.youtube")
                    if re.search(r"\bplaylist\b", query, re.IGNORECASE):
                        found_pl = await search_youtube_playlist(query)
                        if found_pl:
                            list_id, first_vid, pl_title = found_pl
                            log.info("Resolved YouTube playlist %r (list=%s, first=%s)", pl_title, list_id, first_vid)
                            yt_to_cast = (first_vid, pl_title, list_id)
                        else:
                            log.warning("No YouTube playlist match for %r, falling back to video search", query)
                    if not yt_to_cast:
                        found = await search_youtube_id(query)
                        if found:
                            vid, title = found
                            log.info("Resolved YouTube %r (%s) -> native YouTube app", title, vid)
                            yt_to_cast = (vid, title, None)
                        else:
                            log.warning("No YouTube match for %r, opened YouTube home", query)
                else:
                    found = await search_justwatch(query, display_app, country=country)
                    if found:
                        title, url = found
                        candidates = [url]
                        if display_app == "Netflix" and url.startswith("https://www.netflix.com/"):
                            candidates.append(url.replace("https://", "nflx://", 1))
                        launched = False
                        for candidate in candidates:
                            try:
                                log.info("Launching %s deep link for %r -> %s", display_app, title, candidate)
                                await atv.apps.launch_app(candidate)
                                launched = True
                                break
                            except Exception as exc:
                                log.warning("Deep link %s failed: %s", candidate, exc)
                        if launched:
                            # Wait for the show/movie detail page to load, then press Select to hit Play/Continue
                            await asyncio.sleep(4.0)
                            await atv.remote_control.select()
                            log.info("Pressed Select to start playback on %s", display_app)
                        elif bundle_id:
                            log.warning("Falling back to launching %s app", display_app)
                            await atv.apps.launch_app(bundle_id)
                    elif bundle_id:
                        log.warning("No deep link for %r on %s, opening app", query, display_app)
                        await atv.apps.launch_app(bundle_id)

            elif action == "control":
                cmd = kwargs.get("command", "")
                if cmd in ("volume_up", "volume_down"):
                    for _ in range(2):
                        if cmd == "volume_up":
                            await atv.audio.volume_up()
                        else:
                            await atv.audio.volume_down()
                        await asyncio.sleep(0.15)
                    log.info("Executed Apple TV %s x2", cmd)
                    return
                rc = atv.remote_control
                mapping = {
                    "pause": rc.pause,
                    "play": rc.play,
                    "resume": rc.play,
                    "stop": rc.stop,
                    "next": rc.next,
                    "previous": rc.previous,
                    "home": rc.home,
                    "menu": rc.menu,
                    "select": rc.select,
                    "up": rc.up,
                    "down": rc.down,
                    "left": rc.left,
                    "right": rc.right,
                }
                if cmd in mapping:
                    await mapping[cmd]()
                log.info("Executed control command: %s", cmd)
        except Exception as exc:
            log.exception("Error executing Apple TV action %s: %s", action, exc)
        finally:
            atv.close()

    if yt_to_cast:
        vid, title, list_id = yt_to_cast
        try:
            await play_youtube_in_native_app(vid, title, list_id=list_id)
        except Exception as exc:
            log.exception("Native YouTube Lounge play failed for %s (list=%s): %s", vid, list_id, exc)


def _validate_cert_url(cert_url: str) -> None:
    parsed = urlparse(cert_url)
    if parsed.scheme.lower() != "https":
        raise HTTPException(status_code=400, detail="Invalid cert scheme")
    if (parsed.hostname or "").lower() != "s3.amazonaws.com":
        raise HTTPException(status_code=400, detail="Invalid cert host")
    if parsed.port not in (None, 443):
        raise HTTPException(status_code=400, detail="Invalid cert port")
    if not parsed.path.startswith("/echo.api/"):
        raise HTTPException(status_code=400, detail="Invalid cert path")


async def verify_alexa_request(request: Request, raw_body: bytes, payload: dict[str, Any]) -> None:
    skill_cfg = load_json(SKILL_CONFIG_PATH, {})
    expected_skill_id = (skill_cfg.get("skill_id") or "").strip()
    incoming_skill_id = (
        payload.get("session", {}).get("application", {}).get("applicationId")
        or payload.get("context", {}).get("System", {}).get("application", {}).get("applicationId")
        or ""
    )
    if expected_skill_id and incoming_skill_id != expected_skill_id:
        raise HTTPException(status_code=403, detail="Skill ID mismatch")

    # Skip signature check only for explicit local curl tests when verify_signature=False
    if skill_cfg.get("verify_signature", True) is False:
        return

    cert_url = request.headers.get("SignatureCertChainUrl")
    sig_b64 = request.headers.get("Signature")
    if not cert_url or not sig_b64:
        raise HTTPException(status_code=400, detail="Missing Alexa signature headers")

    _validate_cert_url(cert_url)

    # Timestamp tolerance (150s per Alexa spec)
    ts_str = payload.get("request", {}).get("timestamp")
    if ts_str:
        req_dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        delta = abs((datetime.now(timezone.utc) - req_dt).total_seconds())
        if delta > 150:
            raise HTTPException(status_code=400, detail="Stale Alexa timestamp")

    cert = _cert_cache.get(cert_url)
    if cert is None:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(cert_url)
            resp.raise_for_status()
            pem_data = resp.content
        cert = x509.load_pem_x509_certificate(pem_data)
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        dns_names = san.value.get_values_for_type(x509.DNSName)
        if "echo-api.amazon.com" not in dns_names:
            raise HTTPException(status_code=400, detail="Invalid Alexa cert SAN")
        _cert_cache[cert_url] = cert

    now = datetime.now(timezone.utc)
    if now < cert.not_valid_before_utc or now > cert.not_valid_after_utc:
        _cert_cache.pop(cert_url, None)
        raise HTTPException(status_code=400, detail="Expired Alexa certificate")

    sig_bytes = base64.b64decode(sig_b64)
    pub_key = cert.public_key()
    verified = False
    for hash_alg in (hashes.SHA256(), hashes.SHA1()):
        try:
            pub_key.verify(sig_bytes, raw_body, padding.PKCS1v15(), hash_alg)
            verified = True
            break
        except Exception:
            continue
    if not verified:
        raise HTTPException(status_code=400, detail="Invalid Alexa request signature")


def alexa_speech(
    text: str,
    end_session: bool = True,
    session_attributes: Optional[dict[str, Any]] = None,
    directives: Optional[list[dict[str, Any]]] = None,
    reprompt: Optional[str] = None,
) -> JSONResponse:
    response: dict[str, Any] = {
        "outputSpeech": {"type": "PlainText", "text": text},
        "shouldEndSession": end_session,
    }
    if reprompt:
        response["reprompt"] = {"outputSpeech": {"type": "PlainText", "text": reprompt}}
    if directives:
        response["directives"] = directives
    body: dict[str, Any] = {"version": "1.0", "response": response}
    if session_attributes:
        body["sessionAttributes"] = session_attributes
    return JSONResponse(body)


PLACEHOLDER_QUERIES = {
    "a video",
    "video",
    "something",
    "a show",
    "show",
    "a movie",
    "movie",
    "anything",
    "music",
    "a song",
    "song",
}


def get_slot(intent: dict[str, Any], name: str) -> str:
    slot = intent.get("slots", {}).get(name, {})
    # Prefer resolved canonical value if present
    resolutions = slot.get("resolutions", {}).get("resolutionsPerAuthority", [])
    for res in resolutions:
        if res.get("status", {}).get("code") == "ER_SUCCESS_MATCH":
            vals = res.get("values", [])
            if vals:
                return vals[0].get("value", {}).get("name", "")
    return (slot.get("value") or "").strip()


def split_query_and_app(raw_query: str) -> tuple[str, str]:
    """Extract trailing 'on <app>' from a free-form SearchQuery if <app> is a known TV app."""
    cleaned = re.sub(r"^(?:play|watch)\s+", "", raw_query.strip(), flags=re.IGNORECASE).strip()
    m = re.match(r"^(.*?)\s+(?:on|in)\s+([a-z0-9 +]+?)(?:\s+on\s+(?:my\s+)?tv)?$", cleaned, re.IGNORECASE)
    if m:
        candidate_query = m.group(1).strip()
        candidate_app = m.group(2).strip()
        display, bundle_id = resolve_app_name(candidate_app)
        if display and bundle_id and candidate_query:
            return candidate_query, display
    # Also strip trailing 'on tv' / 'on my tv'
    cleaned = re.sub(r"\s+on\s+(?:my\s+|the\s+)?(?:apple\s+)?tv$", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned, ""


@app.get("/health")
async def health():
    cfg = load_json(ATV_CONFIG_PATH, {})
    return {"ok": True, "device": cfg.get("name", "unknown"), "ts": int(time.time())}


@app.post("/alexa")
async def alexa_webhook(request: Request):
    raw_body = await request.body()
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    await verify_alexa_request(request, raw_body, payload)

    req = payload.get("request", {})
    req_type = req.get("type")
    log.info("Alexa request type=%s", req_type)

    if req_type == "LaunchRequest":
        dev_name = load_json(ATV_CONFIG_PATH, {}).get("name") or "Apple TV"
        return alexa_speech(
            f"{dev_name} is ready. You can say turn on, open YouTube, or play a video.",
            end_session=False,
        )

    if req_type == "SessionEndedRequest":
        log.info("SessionEndedRequest reason=%s error=%s", req.get("reason"), req.get("error"))
        return alexa_speech("", end_session=True)

    if req_type != "IntentRequest":
        return alexa_speech("Sorry, I didn't understand that.")

    intent = req.get("intent", {})
    name = intent.get("name", "")
    log.info("Alexa intent=%s slots=%s", name, intent.get("slots"))

    if name == "TurnOnIntent":
        asyncio.create_task(run_atv_action("turn_on"))
        return alexa_speech("Turning on your TV.")

    if name == "TurnOffIntent":
        asyncio.create_task(run_atv_action("turn_off"))
        return alexa_speech("Turning off your TV.")

    if name == "LaunchAppIntent":
        spoken_app = get_slot(intent, "app")
        raw_app_val = (intent.get("slots", {}).get("app", {}).get("value") or "").strip().lower()
        is_play_prefix = raw_app_val.startswith(("play ", "watch "))
        if is_play_prefix:
            # Strip prefixes like "play a show on ", "play a video on ", "play "
            stripped = re.sub(
                r"^(?:play|watch)\s+(?:(?:a\s+)?(?:video|show|movie|something|show\s+slash\s+movie)\s+)?(?:on\s+|in\s+)?",
                "",
                raw_app_val,
                flags=re.IGNORECASE,
            ).strip()
            display, bundle_id = resolve_app_name(stripped or spoken_app)
            if not bundle_id:
                display, bundle_id = resolve_app_name(spoken_app)
            if not bundle_id:
                return alexa_speech(f"I couldn't find an app called {spoken_app} on your Apple TV.")
            # Pre-wake Apple TV & TV HDMI handshake while the user answers the prompt!
            asyncio.create_task(run_atv_action("turn_on"))
            prompt = "Say play and the title."
            return alexa_speech(
                prompt,
                end_session=False,
                session_attributes={"pending_app": display},
                reprompt=prompt,
            )
        display, bundle_id = resolve_app_name(spoken_app)
        if not bundle_id:
            return alexa_speech(f"I couldn't find an app called {spoken_app} on your Apple TV.")
        asyncio.create_task(run_atv_action("launch_app", app_name=spoken_app))
        return alexa_speech(f"Opening {display}.")

    if name == "PlayMediaIntent":
        raw_query = get_slot(intent, "query")
        spoken_app = get_slot(intent, "app")
        session_attrs = payload.get("session", {}).get("attributes") or {}
        pending_app = (session_attrs.get("pending_app") or "").strip()

        query, parsed_app = split_query_and_app(raw_query) if raw_query else ("", "")
        chosen_app = spoken_app or parsed_app or pending_app

        # If user said e.g. "play youtube" or "play netflix" (just an app name), prompt for what to play
        if query and not chosen_app:
            app_disp, app_bid = resolve_app_name(query)
            if app_disp and app_bid:
                chosen_app = app_disp
                query = ""

        target_label = chosen_app if chosen_app else "YouTube"

        if not query or query.lower() in PLACEHOLDER_QUERIES:
            # Pre-wake Apple TV & TV HDMI handshake while the user answers the prompt!
            asyncio.create_task(run_atv_action("turn_on"))
            prompt = "Which video?" if target_label == "YouTube" else "Which show?"
            return alexa_speech(
                prompt,
                end_session=False,
                session_attributes={"pending_app": target_label},
                reprompt=prompt,
                directives=[
                    {
                        "type": "Dialog.ElicitSlot",
                        "slotToElicit": "query",
                        "updatedIntent": {
                            "name": "PlayMediaIntent",
                            "confirmationStatus": "NONE",
                            "slots": {
                                "query": {
                                    "name": "query",
                                    "confirmationStatus": "NONE",
                                }
                            },
                        },
                    }
                ],
            )

        asyncio.create_task(run_atv_action("play_media", query=query, app_name=chosen_app))
        return alexa_speech(f"Playing {query}.")

    if name == "ControlIntent":
        cmd = get_slot(intent, "command").lower()
        cmd_map = {
            "pause": "pause",
            "play": "play",
            "resume": "resume",
            "stop": "stop",
            "next": "next",
            "skip": "next",
            "previous": "previous",
            "back": "menu",
            "menu": "menu",
            "home": "home",
            "volume up": "volume_up",
            "louder": "volume_up",
            "volume down": "volume_down",
            "quieter": "volume_down",
            "mute": "mute",
            "mute tv": "mute",
            "silence": "mute",
            "unmute": "unmute",
            "unmute tv": "unmute",
            "sound on": "unmute",
        }
        mapped = cmd_map.get(cmd, cmd)
        asyncio.create_task(run_atv_action("control", command=mapped))
        replies = {
            "mute": "Muted.",
            "unmute": "Unmuted.",
            "volume_up": "Volume up.",
            "volume_down": "Volume down.",
        }
        return alexa_speech(replies.get(mapped, "Okay."))

    builtin_map = {
        "AMAZON.PauseIntent": ("pause", "Paused."),
        "AMAZON.ResumeIntent": ("resume", "Resuming."),
        "AMAZON.StopIntent": ("stop", "Stopped."),
        "AMAZON.NextIntent": ("next", "Next."),
        "AMAZON.PreviousIntent": ("previous", "Previous."),
    }
    if name in builtin_map:
        cmd, reply = builtin_map[name]
        asyncio.create_task(run_atv_action("control", command=cmd))
        return alexa_speech(reply)

    if name in ("AMAZON.HelpIntent", "AMAZON.FallbackIntent"):
        return alexa_speech(
            "You can say turn on, turn off, open Netflix, or play Wheels on the Bus on YouTube.",
            end_session=False,
        )

    if name == "AMAZON.CancelIntent":
        return alexa_speech("Okay.")

    return alexa_speech("Sorry, I don't know how to do that yet.")

