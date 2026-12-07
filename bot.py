import discord
from discord import app_commands
from discord.ext import commands, tasks
import aiohttp
from aiohttp import web
import asyncio
import re
import os
import shutil
import logging
import json
import math
import signal
import secrets
import datetime
import time
import uuid
import base64
import hashlib
import hmac
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from nacl.signing import VerifyKey
from nacl.exceptions import BadSignatureError
from gtts import gTTS
from dotenv import load_dotenv

logger = logging.getLogger("railway")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)

# --- DAVE E2EE Voice Support ---
# discord.py >= 2.7.0 detects `davey` automatically and handles the encryption.
try:
    import davey  # noqa: F401
    DAVEY_INSTALLED = True
except ImportError:
    DAVEY_INSTALLED = False

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
INDEX_PATH = BASE_DIR / "index.html"
LOGO_PATH = BASE_DIR / "Ontario Border Dispatch Logo.jpg"
KP_LOGO_PATH = BASE_DIR / "KryptonPeak Logo.png"
CAD_PATH = BASE_DIR / "cad.html"

# --- Security & Tokens ---
MAIN_BOT_TOKEN = os.getenv("MAIN_BOT_TOKEN")
MELONLY_API_KEY = os.getenv("MELONLY_API_KEY")
ERLC_SERVER_KEY = os.getenv("ERLC_SERVER_KEY")

_erlc_der_key = base64.b64decode("MCowBQYDK2VwAyEAjSICb9pp0kHizGQtdG8ySWsDChfGqi+gyFCttigBNOA=")
ERLC_PUBLIC_KEY = VerifyKey(_erlc_der_key[-32:])

# --- Channel Configuration ---
WAITING_ROOM_ID = 1567191463203446804

WORKER_CONFIGS = {
    "police": {"name": "CBSA Border Dispatch", "token": os.getenv("CBSA_BOT_TOKEN"), "vc_id": 1527738899374280704},
    "fire": {"name": "OBFS Border Dispatch", "token": os.getenv("OBFS_BOT_TOKEN"), "vc_id": 1527739186629710086},
    "dot": {"name": "MOT Border Dispatch", "token": os.getenv("MOT_BOT_TOKEN"), "vc_id": 1527739511310909663},
}

TEXT_CHANNELS = {
    "police": 1523672972764905492,
    "fire": 1523673131959717938,
    "dot": 1523673289791377448,
    "staff_log": 1568057421589643324,
}

ALLOWED_COMMAND_CHANNELS = [
    1521204407687975113,
    1523575437278576660,
    1522723233286328484,
]

MELONLY_API_URL = "https://api.melonly.xyz/api/v1"
MELONLY_VERIFICATION_API_URL = "https://api.melonly.com/api/v1/verification"
ERLC_API_URL = "https://api.erlc.gg/v2/server"
# ER:LC v2 only includes the player list when Players=true is requested.
ERLC_PLAYERS_URL = f"{ERLC_API_URL}?Players=true"
ERLC_CAD_PLAYERS_URL = f"{ERLC_API_URL}?Players=true&Vehicles=true"
ERLC_EMERGENCY_CALLS_URL = f"{ERLC_API_URL}?EmergencyCalls=true&Players=true"
CAD_DEPARTMENTS = {
    "cbsa": {"label": "Canada Border Services Agency", "role_id": os.getenv("CAD_CBSA_ROLE_ID", os.getenv("CAD_POLICE_ROLE_ID", ""))},
    "opp": {"label": "Ontario Provincial Patrol", "role_id": os.getenv("CAD_OPP_ROLE_ID", os.getenv("CAD_POLICE_ROLE_ID", ""))},
    "fire": {"label": "Ontario Border Fire Service", "role_id": os.getenv("CAD_FIRE_ROLE_ID", "")},
    "dot": {"label": "Ontario Border Department of Transportation", "role_id": os.getenv("CAD_DOT_ROLE_ID", "")},
    "staff": {"label": "Staff", "role_id": os.getenv("CAD_STAFF_ROLE_ID", "")},
}
CAD_GUILD_ID = os.getenv("CAD_GUILD_ID", "")
CAD_CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "")
CAD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")
CAD_REDIRECT_URI = os.getenv("DISCORD_REDIRECT_URI", "")
CAD_SESSION_SECRET = os.getenv("CAD_SESSION_SECRET", "")
CAD_COOKIE_SECURE = os.getenv("CAD_COOKIE_SECURE", "true").strip().lower() not in {"0", "false", "no"}
CAD_SESSION_TTL = 8 * 60 * 60
CAD_API_KEY = os.getenv("CAD_API_KEY", "")
CAD_PLAYER_CACHE_TTL = float(os.getenv("CAD_PLAYER_CACHE_TTL", "1"))
CAD_ROLE_CACHE_TTL = 30
_cad_member_roles = {}
_cad_role_lock = asyncio.Lock()
_cad_player_snapshot = {"ts": 0.0, "players": None}
_cad_player_lock = asyncio.Lock()
_cad_profile_cache = {}
_cad_player_snapshot = {"ts": 0.0, "players": None}
_cad_emergency_snapshot = {"ts": 0.0, "calls": [], "available": True}
_cad_snapshot_lock = asyncio.Lock()
EMERGENCY_TEAMS = ["police", "sheriff", "fire", "rescue", "transportation", "dot"]
ON_SCENE_RADIUS = 100
PANIC_EXPIRY_SECONDS = 3600
# ER:LC's API exposes no MDT status or panic; both are reported by in-game ";" commands through the event webhook.
_cad_unavailable_units = {}
_cad_panics = {}
CAD_STATUS_COMMANDS = {
    "panic": "panic", "clearpanic": "clear_panic", "unpanic": "clear_panic",
    "unavailable": "unavailable", "busy": "unavailable", "available": "available", "avail": "available",
}
# Gives the ER:LC webhook time to deliver a call before polling posts it, avoiding duplicates.
CALL_POLL_GRACE_SECONDS = 20
# How long a completed call stays tracked while its Discord messages are refreshed before it is dropped.
CALL_COMPLETED_RETENTION_SECONDS = 600
# RTO enforcement: a member just entering RTO gets time to appear in ER:LC and Melonly before any
# strike counts. Strikes must be spaced apart (the join event and the 60s loop can both fail on
# the same stale snapshot) and expire, so an old miss never combines with a new one to kick someone.
RTO_JOIN_GRACE_SECONDS = 60
RTO_STRIKE_SPACING_SECONDS = 30
RTO_STRIKE_WINDOW_SECONDS = 150
ERLC_OUTAGE_ALERT_SECONDS = 5 * 60
CALL_HISTORY_LIMIT = 1000
DEPARTMENT_LABELS = {
    "police": "Police",
    "fire": "Ontario Border Fire Service",
    "dot": "Ontario Border Department of Transportation",
}

# -vn: ignore any embedded cover art/video stream. -loglevel error: hide harmless bitrate warnings.
FFMPEG_KWARGS = {"options": "-vn -loglevel error"}
HTTP_TIMEOUT = aiohttp.ClientTimeout(total=10)
# Seconds workers wait after login before joining voice, so a previous deployment that is still
# shutting down (same bot tokens) is gone and cannot fight over the voice session.
VOICE_STARTUP_DELAY = float(os.getenv("VOICE_STARTUP_DELAY", "20"))

# --- Discord <-> ER:LC account links and callsign state ---
RAILWAY_VOLUME_MOUNT_PATH = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
RAILWAY_DEPLOYED = bool(
    os.getenv("RAILWAY_PROJECT_ID")
    or os.getenv("RAILWAY_ENVIRONMENT")
    or os.getenv("RAILWAY_DEPLOYMENT_ID")
)
LEGACY_DATA_DIR = BASE_DIR / "data"
DEFAULT_DATA_DIR = (
    RAILWAY_VOLUME_MOUNT_PATH
    or ("/data" if RAILWAY_DEPLOYED else str(LEGACY_DATA_DIR))
)
DATA_DIR = Path(os.getenv("DATA_DIR") or DEFAULT_DATA_DIR)
LINKS_PATH = DATA_DIR / "links.json"
CALLSIGN_STATE_PATH = DATA_DIR / "callsign_state.json"
DISPATCH_CALLS_PATH = DATA_DIR / "dispatch_calls.json"
CALL_HISTORY_PATH = DATA_DIR / "call_history.json"
_links = {}          # discord_id (str) -> ER:LC username
_pending_links = {}  # discord_id (str) -> {"name", "code", "expires", "created", "attempts"}
_managed_callsigns = {}  # discord_id (str) -> previous Discord server nickname


def migrate_legacy_state():
    if DATA_DIR.resolve() == LEGACY_DATA_DIR.resolve():
        return
    for filename in ("links.json", "callsign_state.json"):
        source = LEGACY_DATA_DIR / filename
        destination = DATA_DIR / filename
        if destination.exists() or not source.exists():
            continue
        temporary = destination.with_suffix(".migration")
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, temporary)
            os.replace(temporary, destination)
            print(f"[STATE] Migrated {filename} to {DATA_DIR}.")
        except OSError as e:
            print(f"[STATE ERROR] Could not migrate {filename} to {destination}: {e}")


def load_links():
    global _links
    try:
        _links = json.loads(LINKS_PATH.read_text(encoding="utf-8"))
        print(f"[LINKS] Loaded {len(_links)} linked account(s).")
    except FileNotFoundError:
        _links = {}
    except Exception as e:
        print(f"[LINKS ERROR] Could not read {LINKS_PATH}: {e}")
        _links = {}


def save_links():
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = LINKS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(_links, indent=2), encoding="utf-8")
        os.replace(tmp, LINKS_PATH)
        return True
    except Exception as e:
        print(f"[LINKS ERROR] Could not save links: {e}")
        return False


migrate_legacy_state()
load_links()


def load_callsign_state():
    global _managed_callsigns
    try:
        state = json.loads(CALLSIGN_STATE_PATH.read_text(encoding="utf-8"))
        _managed_callsigns = {
            str(discord_id): nickname
            for discord_id, nickname in state.items()
            if nickname is None or isinstance(nickname, str)
        }
        logger.info("Loaded managed callsign nicknames: count=%d", len(_managed_callsigns))
    except FileNotFoundError:
        _managed_callsigns = {}
    except Exception:
        logger.exception("Could not read managed callsign state: path=%s", CALLSIGN_STATE_PATH)
        _managed_callsigns = {}


def save_callsign_state():
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CALLSIGN_STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(_managed_callsigns, indent=2), encoding="utf-8")
        os.replace(tmp, CALLSIGN_STATE_PATH)
    except Exception:
        logger.exception("Could not save managed callsign state: path=%s", CALLSIGN_STATE_PATH)


def load_dispatch_calls():
    try:
        calls = json.loads(DISPATCH_CALLS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError):
        logger.exception("Could not load persisted dispatch calls: path=%s", DISPATCH_CALLS_PATH)
        return {}

    if not isinstance(calls, dict):
        logger.error("Saved dispatch calls are not a JSON object: path=%s", DISPATCH_CALLS_PATH)
        return {}
    valid_calls = {}
    for tracking_id, tracked in calls.items():
        if not isinstance(tracked, dict):
            continue
        try:
            tracked["created_at"] = float(tracked["created_at"])
        except (KeyError, TypeError, ValueError):
            logger.error("Skipping saved call without valid creation time: tracking_id=%s", tracking_id)
            continue
        if not isinstance(tracked.get("departments"), list):
            tracked["departments"] = ["police"]
        if tracked.get("priority") not in {"low", "medium", "high"}:
            tracked["priority"] = "medium"
        tracked.setdefault("caller", "Unknown Caller")
        tracked.setdefault("location", "Unknown Location")
        tracked.setdefault("details", "No details provided")
        tracked.setdefault("call_number", None)
        tracked.setdefault("observed_active", False)
        tracked.setdefault("completed", False)
        tracked.setdefault("message_refs", [])
        tracked.setdefault("responders", {})
        tracked["message_refs"] = [
            reference
            for reference in tracked["message_refs"]
            if isinstance(reference, dict)
        ]
        tracked["responders"] = {
            str(discord_id): responder
            for discord_id, responder in tracked["responders"].items()
            if isinstance(responder, dict)
            and responder.get("department") in DEPARTMENT_LABELS
            and responder.get("callsign")
        } if isinstance(tracked["responders"], dict) else {}
        tracked["messages"] = []
        valid_calls[tracking_id] = tracked
    return valid_calls


def save_dispatch_calls(calls):
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        serializable_calls = {}
        for tracking_id, tracked in calls.items():
            saved_call = {
                key: value
                for key, value in tracked.items()
                if key != "messages"
            }
            serializable_calls[tracking_id] = saved_call
        temporary = DISPATCH_CALLS_PATH.with_suffix(".tmp")
        temporary.write_text(json.dumps(serializable_calls, indent=2), encoding="utf-8")
        os.replace(temporary, DISPATCH_CALLS_PATH)
        return True
    except (OSError, TypeError, ValueError):
        logger.exception("Could not save persisted dispatch calls: path=%s", DISPATCH_CALLS_PATH)
        return False


load_callsign_state()


def load_call_history():
    try:
        history = json.loads(CALL_HISTORY_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, json.JSONDecodeError):
        logger.exception("Could not load call history: path=%s", CALL_HISTORY_PATH)
        return []
    return [entry for entry in history if isinstance(entry, dict)] if isinstance(history, list) else []


def append_call_history(tracked, reason):
    responders = tracked.get("responders", {})
    response_times = [r["at"] - tracked["created_at"] for r in responders.values() if isinstance(r.get("at"), (int, float))]
    entry = {
        "call_number": tracked.get("call_number"),
        "departments": tracked.get("departments", []),
        "priority": tracked.get("priority"),
        "location": tracked.get("location"),
        "details": tracked.get("details"),
        "created_at": tracked["created_at"],
        "completed_at": time.time(),
        "reason": reason,
        "responder_count": len(responders),
        "first_response_seconds": min(response_times) if response_times else None,
    }
    history = (load_call_history() + [entry])[-CALL_HISTORY_LIMIT:]
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        temporary = CALL_HISTORY_PATH.with_suffix(".tmp")
        temporary.write_text(json.dumps(history, indent=2), encoding="utf-8")
        os.replace(temporary, CALL_HISTORY_PATH)
    except (OSError, TypeError, ValueError):
        logger.exception("Could not save call history: path=%s", CALL_HISTORY_PATH)


# --- TTS ---
def generate_tts_file(text, filename) -> bool:
    try:
        logger.info("Generating dispatch audio: file=%s text_length=%d", filename, len(text))
        gTTS(text=text, lang="en", slow=False).save(filename)
        return True
    except Exception:
        logger.exception("Dispatch audio generation failed: file=%s", filename)
        return False


async def play_file(vc: discord.VoiceClient, filename: str) -> bool:
    """Plays an MP3 and waits until it finishes. Surfaces ffmpeg errors via `after`."""
    if not (os.path.exists(filename) and os.path.getsize(filename) > 100):
        logger.error("Dispatch audio file missing or too small: file=%s", filename)
        return False

    while vc.is_playing():
        await asyncio.sleep(0.2)

    await wait_for_dave(vc)
    loop = asyncio.get_running_loop()
    done = asyncio.Event()
    playback_error = None

    def after(err):
        nonlocal playback_error
        playback_error = err
        if err:
            logger.error("Voice playback callback reported an error: file=%s error=%r", filename, err)
        loop.call_soon_threadsafe(done.set)

    vc.play(discord.FFmpegPCMAudio(filename, **FFMPEG_KWARGS), after=after)
    try:
        await asyncio.wait_for(done.wait(), timeout=180)
    except asyncio.TimeoutError:
        logger.error("Voice playback timed out: file=%s timeout_seconds=180", filename)
        vc.stop()
        return False
    return playback_error is None


async def wait_for_dave(vc, timeout=8.0):
    """Logs DAVE state and waits briefly for the E2EE session to be ready before sending audio."""
    conn = getattr(vc, "_connection", None)
    sess = getattr(conn, "dave_session", None)
    logger.info(
        "Voice encryption session state: protocol=%s session_present=%s ready=%s",
        getattr(conn, "dave_protocol_version", "?"),
        bool(sess),
        getattr(sess, "ready", "?"),
    )
    if sess is None:
        return
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if getattr(sess, "ready", True):
            return
        await asyncio.sleep(0.25)
    logger.warning("Voice encryption session did not become ready before timeout")


def safe_remove(*paths):
    for p in paths:
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


# --- ER:LC Player Fetch (shared + cached so one scan serves every member) ---
ERLC_CACHE_TTL = float(os.getenv("ERLC_CACHE_TTL", "1"))
_erlc_cache = {"ts": 0.0, "players": None}
_erlc_lock = asyncio.Lock()


def parse_player_name(p: dict) -> str:
    return str(p.get("Player", "")).split(":", 1)[0].strip()


def parse_player_id(p: dict) -> str:
    _, _, user_id = str(p.get("Player", "")).partition(":")
    return user_id.strip()


def normalize_player_name(name) -> str:
    return str(name or "").strip().casefold()


def format_callsign_prefix(callsign, username):
    callsign = str(callsign or "").strip()
    username = str(username or "").strip()
    if not callsign or not username:
        return None
    prefix = f"{callsign} | "
    # Truncate the username, never the callsign, so the prefix always survives Discord's 32-char limit.
    return (prefix[:32] + username[: max(0, 32 - len(prefix))]).rstrip()


async def fetch_erlc_players():
    """Returns the live player list, or None if the API call failed."""
    if not ERLC_SERVER_KEY:
        logger.error("ERLC player lookup skipped: ERLC_SERVER_KEY is not configured")
        return None
    async with _erlc_lock:
        if _erlc_cache["players"] is not None and time.monotonic() - _erlc_cache["ts"] < ERLC_CACHE_TTL:
            logger.debug("ERLC player lookup served from cache (%d players)", len(_erlc_cache["players"]))
            return _erlc_cache["players"]
        try:
            async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                async with session.get(ERLC_PLAYERS_URL, headers={"server-key": ERLC_SERVER_KEY}) as resp:
                    if resp.status != 200:
                        logger.error("ERLC player lookup returned HTTP %s", resp.status)
                        return None
                    data = await resp.json(content_type=None)
        except Exception:
            logger.exception("ERLC player lookup failed")
            return None
        if not isinstance(data, dict) or not isinstance(data.get("Players", []), list):
            logger.error("ERLC player lookup returned an invalid response shape")
            return None
        players = data.get("Players") or []
        if not players:
            logger.warning("ERLC player list is empty: response_keys=%s", sorted(data.keys()))
        else:
            _erlc_cache.update(ts=time.monotonic(), players=players)
        logger.info("ERLC player lookup succeeded: %d players", len(players))
        return players


# --- Melonly Lookup (robust extraction + cache) ---
MELONLY_TTL_FOUND = 600
MELONLY_TTL_MISSING = 60
_melonly_cache = {}  # discord_id -> (timestamp, username | None)
_melonly_profile_cache = {}  # discord_id -> (timestamp, profile | None)
_melonly_snapshot = {"ts": 0.0, "map": {}}
_melonly_lock = asyncio.Lock()
_melonly_debug_printed = False
_melonly_unusable_until = 0.0  # backoff when the API exposes no Roblox/Discord link data


def _str(v):
    return v.strip() if isinstance(v, str) and v.strip() else None


def extract_roblox_username(rec):
    """Checks every shape Melonly has been seen to use. Safe against null/non-dict values."""
    if not isinstance(rec, dict):
        return None
    for k in ("robloxUsername", "robloxName", "roblox_username"):
        if _str(rec.get(k)):
            return _str(rec.get(k))
    for k in ("robloxAccount", "roblox", "user", "account", "profile"):
        sub = rec.get(k)
        if isinstance(sub, dict):
            for sk in ("robloxUsername", "username", "name"):
                if _str(sub.get(sk)):
                    return _str(sub.get(sk))
    return _str(rec.get("username"))  # last resort


def extract_discord_id(rec):
    if not isinstance(rec, dict):
        return None
    for k in ("discordId", "discord_id", "discordID"):
        if rec.get(k):
            return str(rec[k])
    for k in ("user", "discord", "account"):
        sub = rec.get(k)
        if isinstance(sub, dict):
            for sk in ("discordId", "discord_id", "id"):
                if sub.get(sk):
                    return str(sub[sk])
    return None


def _unwrap(data):
    if isinstance(data, dict) and "data" in data:
        data = data["data"]
    if isinstance(data, list):
        return data
    return data


async def _melonly_get(session, path, params=None):
    headers = {"Authorization": f"Bearer {MELONLY_API_KEY}"}
    async with session.get(f"{MELONLY_API_URL}{path}", headers=headers, params=params) as resp:
        if resp.status == 200:
            return await resp.json(content_type=None)
        if resp.status == 429:
            print("[MELONLY] Rate limited (429).")
        return None


async def _refresh_melonly_snapshot(session):
    """Pages through /server/members and maps discord_id -> roblox username."""
    global _melonly_debug_printed
    found, page, total = {}, 1, 1
    while page <= min(total, 10):
        data = await _melonly_get(session, "/server/members", {"page": page})
        if data is None:
            break
        if isinstance(data, dict):
            total = int(data.get("totalPages", 1) or 1)
        records = _unwrap(data)
        if isinstance(records, dict):
            records = [records]
        for rec in records or []:
            did, name = extract_discord_id(rec), extract_roblox_username(rec)
            if did and name:
                found[did] = name
        if records and not _melonly_debug_printed and not found:
            _melonly_debug_printed = True
            first = records[0]
            print(f"[MELONLY DEBUG] No usable record. Sample keys: {list(first.keys()) if isinstance(first, dict) else type(first)}")
        if records and not found:
            global _melonly_unusable_until
            _melonly_unusable_until = time.monotonic() + 3600
            break
        page += 1
    _melonly_snapshot.update(ts=time.monotonic(), map=found)


async def fetch_melonly_username(discord_id: int):
    if not MELONLY_API_KEY:
        return None
    key = str(discord_id)
    if time.monotonic() < _melonly_unusable_until:
        return None
    async with _melonly_lock:
        cached = _melonly_cache.get(key)
        if cached:
            ttl = MELONLY_TTL_FOUND if cached[1] else MELONLY_TTL_MISSING
            if time.monotonic() - cached[0] < ttl:
                return cached[1]

        username = None
        try:
            profile = await fetch_melonly_profile(discord_id)
            if profile:
                username = profile["username"]

            async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                # Legacy member lookup remains a fallback for existing Melonly server records.
                if not username:
                    data = await _melonly_get(session, f"/server/members/discord/{key}")
                    rec = _unwrap(data) if data is not None else None
                    if isinstance(rec, list):
                        rec = next((r for r in rec if extract_discord_id(r) == key), None)
                    username = extract_roblox_username(rec)

                if not username:
                    if time.monotonic() - _melonly_snapshot["ts"] > MELONLY_TTL_FOUND or key not in _melonly_snapshot["map"]:
                        if time.monotonic() - _melonly_snapshot["ts"] > MELONLY_TTL_MISSING:
                            await _refresh_melonly_snapshot(session)
                    username = _melonly_snapshot["map"].get(key)
        except Exception as e:
            print(f"[SYNC ERROR] Melonly request failed: {e}")
            return None  # don't cache failures

        _melonly_cache[key] = (time.monotonic(), username)
        return username


async def fetch_melonly_profile(discord_id: int, use_cache: bool = False):
    """Fetches the Roblox account Melonly has verified for this Discord user."""
    if not MELONLY_API_KEY:
        return None
    key = str(discord_id)
    if use_cache:
        cached = _melonly_profile_cache.get(key)
        if cached:
            ttl = MELONLY_TTL_FOUND if cached[1] else MELONLY_TTL_MISSING
            if time.monotonic() - cached[0] < ttl:
                return cached[1]

    url = f"{MELONLY_VERIFICATION_API_URL}/discord/{discord_id}/roblox"
    headers = {"Authorization": f"Bearer {MELONLY_API_KEY}"}
    try:
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
            async with session.get(url, headers=headers) as response:
                if response.status == 404:
                    _melonly_profile_cache[key] = (time.monotonic(), None)
                    return None
                if response.status != 200:
                    print(f"[MELONLY] Verified Roblox lookup returned HTTP {response.status}.")
                    return None
                payload = await response.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        print(f"[MELONLY] Verified Roblox lookup failed: {type(e).__name__}: {e}")
        return None

    data = _unwrap(payload)
    if not isinstance(data, dict):
        return None
    roblox_id = str(data.get("robloxId") or "").strip()
    username = _str(data.get("preferredUsername") or data.get("preferred_username") or data.get("username"))
    if not username and roblox_id.isdigit():
        try:
            roblox_profile = await fetch_roblox_profile(roblox_id)
            if roblox_profile and roblox_profile.get("username"):
                username = roblox_profile["username"]
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError):
            pass
    if not username:
        username = _str(data.get("name"))
    if not username or not roblox_id.isdigit():
        _melonly_profile_cache[key] = (time.monotonic(), None)
        return None

    profile = {
        "username": username,
        "roblox_id": roblox_id,
        "headshot_url": _safe_roblox_image_url(data.get("headShotImage")),
        "source": "melonly",
    }
    _melonly_profile_cache[key] = (time.monotonic(), profile)
    return profile


# --- Combined Lookup ---
def _name_tokens(member: discord.Member):
    names = {member.display_name, member.name}
    if member.global_name:
        names.add(member.global_name)
    tokens = set()
    for n in names:
        tokens.update(t for t in re.split(r"[^a-z0-9_]+", n.lower()) if t)
    return tokens


def _player_dict(p):
    return {
        "username": parse_player_name(p),
        "team": p.get("Team") or "Civilian",
        "callsign": str(p.get("Callsign") or "").strip() or None,
    }


async def resolve_linked_player(discord_id, players):
    """Finds the live ER:LC player matching a linked Discord user, healing stale/display-name links via Melonly ID."""
    uid = str(discord_id)
    linked = _links.get(uid)
    if not linked:
        return None
    normalized_linked = normalize_player_name(linked)
    for player in players:
        if normalize_player_name(parse_player_name(player)) == normalized_linked:
            return player
        if linked.strip().isdigit() and parse_player_id(player) == linked.strip():
            return player

    if uid.isdigit():
        profile = await fetch_melonly_profile(int(uid), use_cache=True)
        if profile:
            roblox_id = profile.get("roblox_id", "")
            canonical_name = profile.get("username", "")
            for player in players:
                if (roblox_id and parse_player_id(player) == roblox_id) or (
                    canonical_name and normalize_player_name(parse_player_name(player)) == normalize_player_name(canonical_name)
                ):
                    resolved_name = parse_player_name(player)
                    if resolved_name and normalize_player_name(resolved_name) != normalized_linked:
                        _links[uid] = resolved_name
                        save_links()
                        logger.info(
                            "Updated linked username from Melonly Roblox ID: discord_id=%s previous=%r resolved=%r",
                            uid,
                            linked,
                            resolved_name,
                        )
                    return player
    return None


async def fetch_user_game_data(member: discord.Member):
    """Returns (data, status). status: success | not_in_game | erlc_error"""
    players = await fetch_erlc_players()
    # An empty list while someone is in RTO means the API/server is unreliable, not that they left.
    if not players:
        return None, "erlc_error"

    # 1. Verified /link (authoritative)
    linked = _links.get(str(member.id))
    if linked:
        player = await resolve_linked_player(member.id, players)
        if player is not None:
            logger.info(
                "RTO identity match: member=%s linked_player=%r team=%r",
                member.id,
                parse_player_name(player),
                player.get("Team"),
            )
            return _player_dict(player), "success"
        logger.warning(
            "RTO linked player not found: member=%s linked_player=%r live_players=%d",
            member.id,
            linked,
            len(players),
        )
        return None, "not_in_game"

    # 2. Melonly's verified Discord-to-Roblox account mapping
    roblox_username = await fetch_melonly_username(member.id)

    if roblox_username:
        for p in players:
            if normalize_player_name(parse_player_name(p)) == normalize_player_name(roblox_username):
                return _player_dict(p), "success"

    # Fallback: exact token match against Discord names ("[Callsign] | Username" splits cleanly)
    tokens = _name_tokens(member)
    for p in players:
        name = parse_player_name(p)
        if len(name) >= 3 and name.lower() in tokens:
            print(f"[SYNC INFO] Melonly fallback used. Matched '{name}' via Discord profile.")
            return _player_dict(p), "success"

    logger.info("RTO identity not found: member=%s live_players=%d", member.id, len(players))
    return None, "not_in_game"


# --- In-Game PM Utility ---
async def send_in_game_pm(player_name: str, message: str):
    if not ERLC_SERVER_KEY:
        logger.error("In-game PM skipped: ERLC_SERVER_KEY is not configured")
        return False
    try:
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
            headers = {"server-key": ERLC_SERVER_KEY, "Content-Type": "application/json"}
            payload = {"command": f":pm {player_name} {message}"}
            async with session.post(f"{ERLC_API_URL}/command", headers=headers, json=payload) as resp:
                if resp.status == 200:
                    logger.info("In-game PM sent: player=%r", player_name)
                    return True
                else:
                    logger.error("In-game PM rejected: player=%r http_status=%s", player_name, resp.status)
    except Exception:
        logger.exception("In-game PM request failed: player=%r", player_name)
    return False


# --- Worker Bot Class ---
class DispatchWorker(discord.Client):
    def __init__(self, dept_name, vc_id, bot_name):
        intents = discord.Intents.default()
        intents.voice_states = True
        super().__init__(intents=intents)
        self.dept_name = dept_name
        self.vc_id = vc_id
        self.bot_name = bot_name
        self.audio_queue = asyncio.Queue()
        self.connect_lock = asyncio.Lock()
        self._last_error = None
        self._processor_task = None
        self._connect_count = 0
        self._last_connect = 0.0

    async def setup_hook(self):
        self.connection_watcher.start()
        self._processor_task = asyncio.create_task(self.audio_processor())
        logger.info("Worker initialized: worker=%r department=%s voice_channel=%s", self.bot_name, self.dept_name, self.vc_id)

    async def _get_channel(self):
        channel = self.get_channel(self.vc_id)
        if channel:
            return channel
        try:
            return await self.fetch_channel(self.vc_id)
        except Exception:
            return None

    async def ensure_connected(self, channel):
        async with self.connect_lock:
            vc = channel.guild.voice_client
            if vc and vc.is_connected():
                if vc.channel.id != channel.id:
                    logger.warning(
                        "Moving worker voice client: worker=%r from_channel=%s to_channel=%s",
                        self.bot_name,
                        vc.channel.id,
                        channel.id,
                    )
                    await vc.move_to(channel)
                return vc
            if vc:
                # discord.py may be mid auto-reconnect; give it time before tearing it down
                for _ in range(30):
                    await asyncio.sleep(0.5)
                    if vc.is_connected():
                        return vc
                logger.error("Worker voice client remained disconnected for 15s; recreating: worker=%r", self.bot_name)
                await vc.disconnect(force=True)
            vc = await channel.connect(timeout=20.0, reconnect=True)
            await asyncio.sleep(1.0)  # let the DAVE/E2EE handshake settle before audio
            now = time.monotonic()
            self._connect_count += 1
            gap = f"{now - self._last_connect:.0f}s since last" if self._last_connect else "first"
            self._last_connect = now
            logger.info(
                "Worker connected to RTO: worker=%r channel=%s connection_count=%s reconnect_gap=%s",
                self.bot_name,
                channel.id,
                self._connect_count,
                gap,
            )
            return vc

    async def on_voice_state_update(self, member, before, after):
        # Shows whether Discord/someone is removing THIS bot from the channel.
        if self.user and member.id == self.user.id and before.channel != after.channel:
            logger.warning(
                "Worker voice state changed: worker=%r member=%s from=%s to=%s",
                self.bot_name,
                member.id,
                getattr(before.channel, "id", None),
                getattr(after.channel, "id", None),
            )

    @tasks.loop(seconds=15)
    async def connection_watcher(self):
        try:
            channel = await self._get_channel()
            if channel:
                await self.ensure_connected(channel)
                self._last_error = None
            else:
                logger.error("Worker RTO channel could not be resolved: worker=%r channel=%s", self.bot_name, self.vc_id)
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
            if msg != self._last_error:  # avoid log spam every 15s
                self._last_error = msg
                logger.exception("Worker voice connection failed: worker=%r", self.bot_name)

    @connection_watcher.before_loop
    async def before_watcher(self):
        await self.wait_until_ready()
        await asyncio.sleep(VOICE_STARTUP_DELAY)

    async def play_dispatch(self, tracking_id, pre_text, call_text):
        channel = await self._get_channel()
        if not channel:
            logger.error(
                "Dropping voice dispatch: tracking_id=%s worker=%r channel=%s could not be resolved",
                tracking_id,
                self.bot_name,
                self.vc_id,
            )
            return
        logger.info(
            "Starting voice dispatch: tracking_id=%s worker=%r channel=%s queue_remaining=%d",
            tracking_id,
            self.bot_name,
            channel.id,
            self.audio_queue.qsize(),
        )
        vc = await self.ensure_connected(channel)

        uid = uuid.uuid4().hex
        pre_file = f"pre_dispatch_{self.dept_name}_{uid}.mp3"
        call_file = f"call_dispatch_{self.dept_name}_{uid}.mp3"
        me = channel.guild.me
        try:
            generated = await asyncio.gather(
                asyncio.to_thread(generate_tts_file, pre_text, pre_file),
                asyncio.to_thread(generate_tts_file, call_text, call_file),
            )
            if not all(generated):
                logger.error("Voice dispatch aborted because audio generation failed: tracking_id=%s worker=%r", tracking_id, self.bot_name)
                return
            logger.info("Voice dispatch audio generated: tracking_id=%s worker=%r", tracking_id, self.bot_name)
            try:
                await channel.set_permissions(me, priority_speaker=True)
            except discord.HTTPException:
                logger.exception(
                    "Could not enable priority speaker for dispatch: tracking_id=%s worker=%r channel=%s",
                    tracking_id,
                    self.bot_name,
                    channel.id,
                )
            try:
                if not await play_file(vc, pre_file):
                    logger.error("Voice dispatch preamble playback failed: tracking_id=%s worker=%r", tracking_id, self.bot_name)
                    return
                await asyncio.sleep(2.5)
                if not await play_file(vc, call_file):
                    logger.error("Voice dispatch call playback failed: tracking_id=%s worker=%r", tracking_id, self.bot_name)
                    return
                logger.info("Voice dispatch playback completed: tracking_id=%s worker=%r", tracking_id, self.bot_name)
            finally:
                try:
                    await channel.set_permissions(me, priority_speaker=None)
                except discord.HTTPException:
                    logger.exception(
                        "Could not clear priority speaker after dispatch: tracking_id=%s worker=%r channel=%s",
                        tracking_id,
                        self.bot_name,
                        channel.id,
                    )
        finally:
            safe_remove(pre_file, call_file)

    async def audio_processor(self):
        await self.wait_until_ready()
        while True:
            tracking_id, pre_text, call_text = await self.audio_queue.get()
            try:
                logger.info(
                    "Voice dispatch dequeued: tracking_id=%s worker=%r queue_remaining=%d",
                    tracking_id,
                    self.bot_name,
                    self.audio_queue.qsize(),
                )
                await self.play_dispatch(tracking_id, pre_text, call_text)
            except Exception:  # never let one bad call kill the queue
                logger.exception("Voice dispatch playback failed: tracking_id=%s worker=%r", tracking_id, self.bot_name)
            finally:
                self.audio_queue.task_done()


# --- Initialize Worker Bots ---
workers = {}
for _dept, _config in WORKER_CONFIGS.items():
    workers[_dept] = DispatchWorker(dept_name=_dept, vc_id=_config["vc_id"], bot_name=_config["name"])


# --- Main Bot Class ---
class MainBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        intents.voice_states = True
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)
        self.start_time = time.time()
        self.waiting_room_empty_minutes = 0
        self.cached_player_teams = {}
        self.first_scan_complete = False
        self.warning_lock = asyncio.Lock()
        self.syncing = set()
        self.rto_strikes = {}
        self.rto_last_strike = {}
        self.rto_entered_at = {}
        self.seen_call_numbers = set()
        self.call_first_seen = {}
        self.erlc_down_since = None
        self.erlc_down_alerted = False
        self._calls_baselined = False
        self._announced = False
        self.tracked_calls = load_dispatch_calls()
        self.registered_call_views = set()
        self._calls_restored = False

    async def setup_hook(self):
        await self.tree.sync()
        self.auto_sync_loop.start()
        self.callsign_sync_loop.start()
        self.waiting_room_timeout_loop.start()
        self.team_monitor_loop.start()
        self.register_tracked_call_views()

        logger.info("Main bot initialized: discord_py=%s guilds=%d", discord.__version__, len(self.guilds))
        if not DAVEY_INSTALLED:
            logger.critical("DAVEY dependency is missing; encrypted voice audio will fail")

    async def on_ready(self):
        logger.info(
            "Main bot ready: user=%s user_id=%s guilds=%d latency_ms=%.0f",
            self.user,
            getattr(self.user, "id", None),
            len(self.guilds),
            self.latency * 1000,
        )
        if not self._calls_restored:
            await self.restore_tracked_call_messages()
            self._calls_restored = True
        if not self.sync_call_completion.is_running():
            self.sync_call_completion.start()
        if self._announced:  # on_ready fires on every reconnect; announce once
            return
        self._announced = True
        for channel_id in TEXT_CHANNELS.values():
            channel = self.get_channel(channel_id)
            if channel:
                try:
                    await channel.send(view=StartupNotificationView())
                    logger.info("Startup notification sent: channel=%s", channel_id)
                except discord.HTTPException as e:
                    logger.exception("Could not post startup notification: channel=%s status=%s", channel_id, e.status)
            elif channel_id in TEXT_CHANNELS.values():
                logger.error("Startup notification channel unavailable: channel=%s", channel_id)

    def register_tracked_call_views(self):
        for tracking_id, tracked in self.tracked_calls.items():
            if tracking_id in self.registered_call_views:
                continue
            view_data = tracked
            if tracked.get("completed"):
                view_data = {**tracked, "completed": False}
            self.add_view(CallDispatchView(tracking_id, view_data))
            self.registered_call_views.add(tracking_id)

    async def restore_tracked_call_messages(self):
        self.register_tracked_call_views()
        for tracked in self.tracked_calls.values():
            known_messages = {
                (message.channel.id, message.id)
                for message in tracked["messages"]
            }
            for reference in tracked.get("message_refs", []):
                if not isinstance(reference, dict):
                    continue
                try:
                    channel_id = int(reference["channel_id"])
                    message_id = int(reference["message_id"])
                except (KeyError, TypeError, ValueError):
                    logger.error("Invalid saved call message reference: reference=%r", reference)
                    continue
                if (channel_id, message_id) in known_messages:
                    continue
                try:
                    channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
                    message = await channel.fetch_message(message_id)
                except discord.NotFound:
                    tracked["message_refs"] = [
                        item for item in tracked["message_refs"]
                        if item.get("message_id") != message_id
                    ]
                    save_dispatch_calls(self.tracked_calls)
                    logger.warning("Saved call message no longer exists: message=%s channel=%s", message_id, channel_id)
                    continue
                except discord.HTTPException as e:
                    logger.exception(
                        "Could not restore saved call message: message=%s channel=%s status=%s",
                        message_id,
                        channel_id,
                        e.status,
                    )
                    continue
                tracked["messages"].append(message)
                known_messages.add((channel_id, message_id))
                logger.info("Restored tracked call message: message=%s channel=%s", message_id, channel_id)

    async def play_waiting_room_warning(self, text: str):
        channel = self.get_channel(WAITING_ROOM_ID)
        if not channel:
            return
        async with self.warning_lock:  # serialize: concurrent connect()/play() calls raise errors
            self.waiting_room_empty_minutes = 0
            filename = f"main_warning_{uuid.uuid4().hex}.mp3"
            try:
                if not await asyncio.to_thread(generate_tts_file, text, filename):
                    return
                vc = channel.guild.voice_client
                if vc is None or not vc.is_connected():
                    if vc:
                        await vc.disconnect(force=True)
                    vc = await channel.connect(timeout=20.0, reconnect=True)
                    await asyncio.sleep(1.0)  # DAVE handshake settle
                elif vc.channel.id != channel.id:
                    await vc.move_to(channel)
                if await play_file(vc, filename):
                    await asyncio.sleep(1)
            except Exception:
                logger.exception("Waiting-room warning playback failed")
            finally:
                safe_remove(filename)

    async def refresh_call_messages(self, tracking_id):
        tracked = self.tracked_calls.get(tracking_id)
        if not tracked:
            return True
        if tracked.get("message_refs") and not tracked["messages"]:
            return False

        updated = True
        for message in list(tracked["messages"]):
            try:
                await message.edit(view=CallDispatchView(tracking_id, tracked))
            except discord.NotFound:
                tracked["messages"].remove(message)
                tracked["message_refs"] = [
                    reference
                    for reference in tracked.get("message_refs", [])
                    if str(reference.get("message_id")) != str(message.id)
                ]
                logger.warning("Tracked call message disappeared: tracking_id=%s message=%s", tracking_id, message.id)
            except discord.HTTPException as e:
                updated = False
                logger.exception(
                    "Could not update tracked call message: tracking_id=%s message=%s status=%s",
                    tracking_id,
                    message.id,
                    e.status,
                )
        save_dispatch_calls(self.tracked_calls)
        return updated

    async def complete_tracked_call(self, tracking_id, reason):
        tracked = self.tracked_calls.get(tracking_id)
        if not tracked:
            return
        tracked["completed"] = True
        tracked["completion_reason"] = reason
        tracked["completed_at"] = time.time()
        if not tracked.get("history_saved"):
            tracked["history_saved"] = True
            append_call_history(tracked, reason)
        logger.info(
            "Completing tracked call: tracking_id=%s call_number=%s reason=%r",
            tracking_id,
            tracked.get("call_number"),
            reason,
        )
        save_dispatch_calls(self.tracked_calls)
        if await self.refresh_call_messages(tracking_id):
            self.tracked_calls.pop(tracking_id, None)
            self.registered_call_views.discard(tracking_id)
            save_dispatch_calls(self.tracked_calls)

    @tasks.loop(seconds=15)
    async def sync_call_completion(self):
        logger.debug("Starting tracked-call synchronization: tracked_calls=%d", len(self.tracked_calls))
        data = None
        if ERLC_SERVER_KEY:
            try:
                async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                    async with session.get(
                        ERLC_EMERGENCY_CALLS_URL,
                        headers={"server-key": ERLC_SERVER_KEY},
                    ) as response:
                        if response.status == 429:
                            retry_after = float(response.headers.get("Retry-After", "15"))
                            logger.warning("ER:LC call status request rate-limited: retry_after_seconds=%s", retry_after)
                            await asyncio.sleep(retry_after)
                        elif response.status != 200:
                            logger.error("ER:LC call status request returned HTTP %s", response.status)
                        else:
                            data = await response.json(content_type=None)
            except Exception:
                logger.exception("Could not fetch ER:LC call status")

        live_calls = data.get("EmergencyCalls") if isinstance(data, dict) else None
        await self.track_erlc_outage(bool(ERLC_SERVER_KEY) and data is None)
        players = data.get("Players") if isinstance(data, dict) else None
        if live_calls is not None and not isinstance(live_calls, list):
            logger.error("ER:LC call status response contained an invalid EmergencyCalls list")
            live_calls = None
        if players is not None and not isinstance(players, list):
            logger.error("ER:LC call status response contained an invalid Players list")
            players = None
        live_by_number = {
            str(call["CallNumber"]): call
            for call in live_calls or []
            if isinstance(call, dict) and call.get("CallNumber") is not None
        }
        players_by_name = {
            normalize_player_name(parse_player_name(player)): player
            for player in players or []
            if isinstance(player, dict) and parse_player_name(player)
        }
        logger.debug(
            "ER:LC call status received: active_calls=%s players=%s",
            len(live_calls) if live_calls is not None else "unavailable",
            len(players) if players is not None else "unavailable",
        )

        await self.restore_tracked_call_messages()
        if live_calls is not None:
            await self.dispatch_untracked_calls(live_calls, players)
        now = time.time()
        for tracking_id, tracked in list(self.tracked_calls.items()):
            if tracked.get("completed"):
                # A message that can't be refreshed (e.g. Discord outage or lost refs) must not pin the call forever.
                overdue = now - tracked.get("completed_at", now) >= CALL_COMPLETED_RETENTION_SECONDS
                if await self.refresh_call_messages(tracking_id) or overdue:
                    if overdue:
                        logger.warning("Dropping completed call whose messages could not be refreshed: tracking_id=%s", tracking_id)
                    self.tracked_calls.pop(tracking_id, None)
                    self.registered_call_views.discard(tracking_id)
                    save_dispatch_calls(self.tracked_calls)
                continue
            if now - tracked["created_at"] >= 2 * 60 * 60:
                await self.complete_tracked_call(tracking_id, "Automatically closed after two hours.")
                continue
            if live_calls is None:
                continue

            if not tracked.get("call_number"):
                matches = [
                    call
                    for call in live_by_number.values()
                    if matches_erlc_call(tracked, call)
                ]
                if len(matches) == 1:
                    tracked["call_number"] = str(matches[0]["CallNumber"])
                    save_dispatch_calls(self.tracked_calls)
                    logger.info(
                        "Matched tracked call to ER:LC call number: tracking_id=%s call_number=%s",
                        tracking_id,
                        tracked["call_number"],
                    )
                elif len(matches) > 1:
                    logger.warning("Tracked call matched multiple ER:LC calls: tracking_id=%s match_count=%d", tracking_id, len(matches))
            call_record = live_by_number.get(str(tracked.get("call_number") or ""))
            if call_record:
                if not tracked.get("observed_active"):
                    tracked["observed_active"] = True
                    save_dispatch_calls(self.tracked_calls)
                    logger.info(
                        "Tracked call observed active in ER:LC: tracking_id=%s call_number=%s",
                        tracking_id,
                        tracked.get("call_number"),
                    )
            elif tracked.get("observed_active"):
                logger.info(
                    "Tracked call no longer active in ER:LC: tracking_id=%s call_number=%s",
                    tracking_id,
                    tracked.get("call_number"),
                )
                await self.complete_tracked_call(tracking_id, "ER:LC no longer reports this call as active.")
                continue

            if not call_record or players is None:
                continue
            responders_changed = False
            for discord_id, responder in tracked.get("responders", {}).items():
                linked_username = _links.get(str(discord_id))
                player = players_by_name.get(normalize_player_name(linked_username)) if linked_username else None
                on_scene = bool(player and is_player_near_call(player, call_record))
                if responder.get("on_scene") != on_scene:
                    responder["on_scene"] = on_scene
                    responders_changed = True
            if responders_changed:
                save_dispatch_calls(self.tracked_calls)
                await self.refresh_call_messages(tracking_id)

    async def track_erlc_outage(self, failed):
        channel = await get_text_channel("staff_log")
        if not failed:
            if self.erlc_down_alerted and channel:
                await channel.send("✅ ER:LC API connection restored.")
            self.erlc_down_since = None
            self.erlc_down_alerted = False
            return
        if self.erlc_down_since is None:
            self.erlc_down_since = time.monotonic()
        downtime = time.monotonic() - self.erlc_down_since
        if downtime >= ERLC_OUTAGE_ALERT_SECONDS and not self.erlc_down_alerted and channel:
            try:
                await channel.send(
                    f"⚠️ ER:LC API has been unreachable for {int(downtime // 60)} minutes. "
                    "New calls and RTO verification are affected."
                )
                self.erlc_down_alerted = True
            except discord.HTTPException:
                logger.exception("Could not send ER:LC outage alert")

    async def dispatch_untracked_calls(self, live_calls, players):
        """Polls ER:LC so calls are dispatched even when the webhook never fires."""
        names_by_id = {}
        for player in players or []:
            name, _, user_id = str(player.get("Player", "")).partition(":")
            if user_id.strip():
                names_by_id[user_id.strip()] = name.strip()
        tracked_numbers = {
            str(t["call_number"])
            for t in self.tracked_calls.values()
            if t.get("call_number") and not t.get("completed") and not t.get("cad_only")
        }
        cad_only_numbers = {
            str(t["call_number"])
            for t in self.tracked_calls.values()
            if t.get("call_number") and not t.get("completed") and t.get("cad_only")
        }
        live_numbers = {
            str(call["CallNumber"])
            for call in live_calls
            if isinstance(call, dict) and call.get("CallNumber") is not None
        }
        # ER:LC numbers can be reused once a call ends; forget numbers that are no longer live.
        self.seen_call_numbers &= live_numbers
        pending = [t for t in self.tracked_calls.values() if not t.get("call_number") and not t.get("completed")]
        for call in live_calls:
            if not isinstance(call, dict) or call.get("CallNumber") is None:
                continue
            number = str(call["CallNumber"])
            if number in tracked_numbers or (number in self.seen_call_numbers and number not in cad_only_numbers):
                self.seen_call_numbers.add(number)
                self.call_first_seen.pop(number, None)
                continue
            if number not in cad_only_numbers and (not self._calls_baselined or any(matches_erlc_call(t, call) for t in pending)):
                # Open at startup, or the webhook copy is tracked and the matcher will attach the number.
                self.seen_call_numbers.add(number)
                continue
            first_seen = self.call_first_seen.setdefault(number, time.monotonic())
            if time.monotonic() - first_seen < CALL_POLL_GRACE_SECONDS:
                continue
            self.seen_call_numbers.add(number)
            self.call_first_seen.pop(number, None)
            caller_id = str(call.get("Caller") or "")
            caller = f"{names_by_id[caller_id]}:{caller_id}" if caller_id in names_by_id else caller_id
            logger.info("Dispatching call discovered by polling: call_number=%s", number)
            await handle_911_event({
                "Caller": caller or "Unknown Caller",
                "CallNumber": number,
                "Description": call.get("Description"),
                "Location": call.get("PositionDescriptor"),
                "Position": call.get("Position"),
                "Team": call.get("Team"),
            }, event_ref=f"poll:{number}")
        self._calls_baselined = True

    @sync_call_completion.before_loop
    async def before_call_completion_sync(self):
        await self.wait_until_ready()

    @tasks.loop(minutes=1)
    async def waiting_room_timeout_loop(self):
        try:
            channel = self.get_channel(WAITING_ROOM_ID)
            if not channel or not channel.guild.voice_client:
                return
            if any(not m.bot for m in channel.members):
                self.waiting_room_empty_minutes = 0
                return
            self.waiting_room_empty_minutes += 1
            if self.waiting_room_empty_minutes >= 15:
                await channel.guild.voice_client.disconnect()
                self.waiting_room_empty_minutes = 0
        except Exception as e:
            print(f"[LOOP ERROR] waiting_room_timeout_loop: {e}")

    @tasks.loop(seconds=30)
    async def team_monitor_loop(self):
        try:
            players = await fetch_erlc_players()
            if players is None:
                logger.warning("Team monitor skipped because ER:LC player data is unavailable")
                return
            msg = "DISPATCH: Please wait 45 to 60 seconds for the database to sync before joining the Discord RTO."
            current_teams = {}
            for p in players:
                name = parse_player_name(p)
                team = str(p.get("Team") or "Civilian").strip().casefold()
                current_teams[name] = team
                is_emergency = any(k in team for k in EMERGENCY_TEAMS)
                if name in self.cached_player_teams:
                    if self.cached_player_teams[name] != team and is_emergency:
                        logger.info(
                            "ER:LC emergency team changed: player=%r previous=%r current=%r",
                            name,
                            self.cached_player_teams[name],
                            team,
                        )
                        await send_in_game_pm(name, msg)
                elif self.first_scan_complete and is_emergency:
                    logger.info("ER:LC emergency player joined: player=%r team=%r", name, team)
                    await send_in_game_pm(name, msg)
            self.cached_player_teams = current_teams
            self.first_scan_complete = True
            logger.debug("Team monitor completed: players=%d", len(current_teams))
        except Exception:
            logger.exception("Team monitor loop failed")

    async def kick_to_waiting_room(self, member, waiting_room, reason, warning):
        # They may have left voice while we were doing API lookups.
        if not member.voice or not member.voice.channel or "RTO" not in member.voice.channel.name.upper():
            logger.info(
                "RTO enforcement cancelled because member left: member=%s reason=%r",
                member.id,
                reason,
            )
            return
        now = time.monotonic()
        if now - self.rto_entered_at.get(member.id, now) < RTO_JOIN_GRACE_SECONDS:
            logger.info("RTO check failed during join grace period, not counting: member=%s reason=%r", member.id, reason)
            return
        last_strike = self.rto_last_strike.get(member.id)
        if last_strike is not None and now - last_strike >= RTO_STRIKE_WINDOW_SECONDS:
            self.rto_strikes.pop(member.id, None)
        elif last_strike is not None and now - last_strike < RTO_STRIKE_SPACING_SECONDS:
            logger.info("RTO check failed too soon after the last strike, not counting: member=%s reason=%r", member.id, reason)
            return
        # Require two failed checks, spaced apart, so one stale API snapshot cannot eject a valid unit.
        strikes = self.rto_strikes.get(member.id, 0) + 1
        self.rto_strikes[member.id] = strikes
        self.rto_last_strike[member.id] = now
        if strikes < 2:
            logger.warning("RTO check failed (strike %d), will re-check: member=%s reason=%r", strikes, member.id, reason)
            return
        self._reset_rto_strikes(member.id)
        origin_channel = member.voice.channel
        logger.warning(
            "Moving member from RTO to waiting room: member=%s name=%r from_channel=%s to_channel=%s reason=%r",
            member.id,
            member.name,
            origin_channel.id,
            waiting_room.id,
            reason,
        )
        try:
            await member.move_to(waiting_room, reason=reason)
        except discord.HTTPException as e:
            logger.exception(
                "Failed moving member to waiting room: member=%s from_channel=%s status=%s reason=%r",
                member.id,
                origin_channel.id,
                e.status,
                reason,
            )
            return
        logger.info("Member moved to waiting room: member=%s reason=%r", member.id, reason)
        await self.play_waiting_room_warning(warning)

    async def sync_member_rto(self, member, waiting_room):
        if member.id in self.syncing:  # join event + 60s loop can overlap
            logger.debug("Skipping overlapping RTO sync: member=%s", member.id)
            return
        self.rto_entered_at.setdefault(member.id, time.monotonic())
        self.syncing.add(member.id)
        try:
            logger.info(
                "Starting RTO verification: member=%s name=%r channel=%s",
                member.id,
                member.name,
                getattr(getattr(member, "voice", None), "channel", None).id
                if getattr(getattr(member, "voice", None), "channel", None)
                else None,
            )
            await self._sync_member_rto(member, waiting_room)
        except Exception:
            logger.exception("RTO verification failed unexpectedly: member=%s name=%r", member.id, member.name)
        finally:
            self.syncing.discard(member.id)

    async def set_callsign_nickname(self, member, callsign):
        member_id = str(member.id)
        new_nick = format_callsign_prefix(callsign, member.name)
        if not new_nick:
            logger.warning("Cannot apply callsign nickname with an empty callsign or username: member=%s", member.id)
            return
        if member.nick == new_nick:
            logger.debug("Callsign nickname already current: member=%s nickname=%r", member.id, new_nick)
            return

        if member_id not in _managed_callsigns:
            previous_nick = member.nick
            linked_name = _links.get(member_id)
            if linked_name and previous_nick == format_callsign_prefix(callsign, linked_name):
                previous_nick = None
            _managed_callsigns[member_id] = previous_nick
            save_callsign_state()
        try:
            await member.edit(nick=new_nick, reason="ER:LC callsign sync")
            logger.info(
                "Callsign prefix applied: member=%s username=%r callsign=%r nickname=%r",
                member.id,
                member.name,
                str(callsign).strip(),
                new_nick,
            )
        except discord.Forbidden:
            if _managed_callsigns.get(member_id) == member.nick:
                _managed_callsigns.pop(member_id, None)
                save_callsign_state()
            logger.exception("Cannot apply callsign prefix because bot role is too low: member=%s", member.id)
        except discord.HTTPException as e:
            logger.exception("Callsign nickname update failed: member=%s status=%s", member.id, e.status)

    async def restore_callsign_nickname(self, member):
        member_id = str(member.id)
        if member_id not in _managed_callsigns:
            return
        previous_nick = _managed_callsigns[member_id]
        if member.nick != previous_nick:
            try:
                await member.edit(nick=previous_nick, reason="ER:LC player left")
            except discord.Forbidden:
                logger.exception("Cannot restore callsign nickname because bot role is too low: member=%s", member.id)
                return
            except discord.HTTPException as e:
                logger.exception("Callsign nickname restore failed: member=%s status=%s", member.id, e.status)
                return
        _managed_callsigns.pop(member_id, None)
        save_callsign_state()
        logger.info("Callsign nickname restored: member=%s nickname=%r", member.id, previous_nick)

    async def _sync_member_rto(self, member, waiting_room):
        data, status = await fetch_user_game_data(member)

        if status == "erlc_error":
            # API hiccup is NOT the player's fault; never kick on it.
            logger.warning("Skipping RTO enforcement because ER:LC lookup failed: member=%s", member.id)
            return

        if status != "success" or not data:
            logger.warning(
                "RTO verification rejected member: member=%s status=%s reason=identity_not_found",
                member.id,
                status,
            )
            await self.kick_to_waiting_room(
                member, waiting_room, "Not verified or left game",
                "Attention player: We could not match your Discord account to a player in the game. Join the game on the correct team, then use the link command in the bot channel.")
            return

        team = str(data["team"] or "Civilian").strip().casefold()
        callsign = str(data["callsign"] or "").strip()
        logger.info(
            "RTO verification result: member=%s team=%r callsign_present=%s",
            member.id,
            team,
            bool(callsign),
        )

        if not any(k in team for k in EMERGENCY_TEAMS):
            logger.warning("RTO verification rejected member: member=%s reason=team_not_eligible team=%r", member.id, team)
            await self.kick_to_waiting_room(
                member, waiting_room, "Switched to Civilian",
                "Frequency change: You were moved to waiting room because you switched to the civilian team.")
        elif not callsign:
            logger.warning("RTO verification rejected member: member=%s reason=callsign_missing team=%r", member.id, team)
            await self.kick_to_waiting_room(
                member, waiting_room, "Dropped callsign",
                "Attention unit: Please set your in-game callsign before entering RTO.")
        else:
            self._reset_rto_strikes(member.id)
            await self.set_callsign_nickname(member, callsign)

    def _reset_rto_strikes(self, member_id):
        self.rto_strikes.pop(member_id, None)
        self.rto_last_strike.pop(member_id, None)

    def _forget_rto_member(self, member_id):
        self._reset_rto_strikes(member_id)
        self.rto_entered_at.pop(member_id, None)

    @tasks.loop(seconds=60)
    async def auto_sync_loop(self):
        try:
            active_member_ids = set()
            for guild in self.guilds:
                waiting_room = guild.get_channel(WAITING_ROOM_ID)
                if not waiting_room:
                    continue
                for vc in guild.voice_channels:
                    if vc.id == WAITING_ROOM_ID or "RTO" not in vc.name.upper():
                        continue
                    for member in list(vc.members):
                        if not member.bot:
                            active_member_ids.add(member.id)
                            logger.debug(
                                "Periodic RTO scan member: guild=%s member=%s channel=%s",
                                guild.id,
                                member.id,
                                vc.id,
                            )
                            await self.sync_member_rto(member, waiting_room)
            for member_id in set(self.rto_entered_at) - active_member_ids:
                self._forget_rto_member(member_id)
        except Exception:
            logger.exception("Periodic RTO verification loop failed")

    @tasks.loop(seconds=15)
    async def callsign_sync_loop(self):
        try:
            players = await fetch_erlc_players()
            if players is None:
                return
            live_players = {
                normalize_player_name(parse_player_name(player)): player
                for player in players
            }
            for guild in self.guilds:
                for member in guild.members:
                    if member.bot:
                        continue
                    linked_name = _links.get(str(member.id))
                    player = live_players.get(normalize_player_name(linked_name)) if linked_name else None
                    callsign = player.get("Callsign") if player else None
                    if callsign:
                        await self.set_callsign_nickname(member, callsign)
                    else:
                        await self.restore_callsign_nickname(member)
        except Exception:
            logger.exception("Callsign synchronization loop failed")

    @auto_sync_loop.before_loop
    @callsign_sync_loop.before_loop
    @team_monitor_loop.before_loop
    @waiting_room_timeout_loop.before_loop
    async def before_loops(self):
        await self.wait_until_ready()


main_bot = MainBot()


# --- Bot Info ---
def logo_file():
    return discord.File(LOGO_PATH, filename="bot_logo.jpg") if LOGO_PATH.exists() else None


def get_botinfo_view():
    unix_start = int(main_bot.start_time)
    desc = (
        "## <:bot:1568382041672917193> Bot Information\n"
        "The core routing and enforcement system for the **Ontario Border Roleplay** communications network.\n\n"
        f"**<:wifihigh:1568381086608662638> Uptime:** <t:{unix_start}:R>\n"
        f"**<:signal:1568381854497906738> Network Ping:** {round(main_bot.latency * 1000)}ms\n"
        "**<:database:1568381596363657216> Architecture:** `discord.py` & `aiohttp` web server\n"
        f"**<:settings:1568382499187462306> Worker Nodes:** {len(workers)} active departmental bots\n"
        f"**<:mic:1568379901978091651> Voice Protocol:** `davey` (E2EE {'Enabled' if DAVEY_INSTALLED else 'MISSING'})\n"
    )
    summary = discord.ui.TextDisplay(desc)
    if LOGO_PATH.exists():
        summary = discord.ui.Section(
            summary,
            accessory=discord.ui.Thumbnail(
                "attachment://bot_logo.jpg",
                description="Ontario Border Dispatch logo",
            ),
        )

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            summary,
            discord.ui.Separator(),
            discord.ui.TextDisplay(
                "**<:github:1568382792385962044> Developer:** "
                "[Krypton Peak Technologies](https://kryptonpeak.com)\n"
                f"**<:shield:1568383105188892823> Monitoring:** {len(EMERGENCY_TEAMS)} emergency teams"
            ),
            discord.ui.Separator(),
            discord.ui.TextDisplay("-# Ontario Border Dispatch System"),
        )
    )
    return view


@main_bot.tree.command(name="botinfo", description="Displays system information about the dispatch bot")
async def botinfo(interaction: discord.Interaction):
    if interaction.channel_id not in ALLOWED_COMMAND_CHANNELS:
        await interaction.response.send_message(f"❌ Commands can only be used in designated bot channels (e.g., <#{ALLOWED_COMMAND_CHANNELS[0]}>).", ephemeral=True)
        return
    file = logo_file()
    kwargs = {"view": get_botinfo_view()}
    if file:
        kwargs["file"] = file
    await interaction.response.send_message(**kwargs)


@main_bot.tree.command(name="botstatus", description="Displays the live connection status of all dispatcher bots")
async def botstatus(interaction: discord.Interaction):
    if interaction.channel_id not in ALLOWED_COMMAND_CHANNELS:
        await interaction.response.send_message(f"❌ Commands can only be used in designated bot channels (e.g., <#{ALLOWED_COMMAND_CHANNELS[0]}>).", ephemeral=True)
        return

    status_lines = [
        "## <:signal:1568381854497906738> Dispatch Network Status",
        "Live connection metrics and monitoring statuses for the main router and all departmental workers.",
        "",
        f"**Main Dispatch (Sync & Routing):** <:goodsignal:1568399560622211143> Online ({round(main_bot.latency * 1000)}ms)",
    ]

    for dept, worker in workers.items():
        if worker.is_ready():
            status = f"<:goodsignal:1568399560622211143> Online ({round(worker.latency * 1000)}ms) - Monitoring <#{worker.vc_id}>"
            channel = worker.get_channel(worker.vc_id)
            vc = channel.guild.voice_client if channel else None
            if not vc or not vc.is_connected():
                status += "\n⚠️ Not connected to voice"
        else:
            status = "🔴 Offline / Disconnected"
        status_lines.append(f"**{worker.bot_name} ({dept.upper()}):** {status}")
    status_lines.append(
        "**<:world:1568399069385203722> Webhook Server:** "
        "<:port:1568429510666231938> Online (Port 8080)"
    )
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay("\n".join(status_lines)),
            discord.ui.Separator(),
            discord.ui.TextDisplay("-# Ontario Border Dispatch System"),
        )
    )
    await interaction.response.send_message(view=view)


@main_bot.tree.command(name="callstats", description="Shows call history statistics for the last 7 days")
async def callstats(interaction: discord.Interaction):
    if interaction.channel_id not in ALLOWED_COMMAND_CHANNELS:
        await interaction.response.send_message(_wrong_channel_msg(), ephemeral=True)
        return
    cutoff = time.time() - 7 * 24 * 3600
    recent = [c for c in await asyncio.to_thread(load_call_history) if c.get("completed_at", 0) >= cutoff]
    if not recent:
        await interaction.response.send_message("No completed calls in the last 7 days.", ephemeral=True)
        return
    lines = ["## Call statistics (7 days)", f"**Completed calls:** {len(recent)}"]
    for dept, label in DEPARTMENT_LABELS.items():
        dept_calls = [c for c in recent if dept in c.get("departments", [])]
        times = [c["first_response_seconds"] for c in dept_calls if c.get("first_response_seconds") is not None]
        average = f"{sum(times) / len(times) / 60:.1f} min" if times else "n/a"
        unanswered = sum(1 for c in dept_calls if not c.get("responder_count"))
        lines.append(f"**{label}:** {len(dept_calls)} calls, avg first response {average}, {unanswered} unanswered")
    await interaction.response.send_message("\n".join(lines))


def _wrong_channel_msg():
    return f"❌ Commands can only be used in designated bot channels (e.g., <#{ALLOWED_COMMAND_CHANNELS[0]}>)."


def _safe_roblox_image_url(value):
    image_url = _str(value)
    if not image_url:
        return None
    parsed_url = urlsplit(image_url)
    if parsed_url.scheme != "https" or not (
        parsed_url.hostname == "rbxcdn.com"
        or (parsed_url.hostname and parsed_url.hostname.endswith(".rbxcdn.com"))
    ):
        return None
    return image_url


async def fetch_roblox_profile(query):
    query = query.strip()
    if not query or len(query) > 20:
        return None

    async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
        if query.isdecimal():
            endpoint = f"https://users.roblox.com/v1/users/{query}"
            async with session.get(endpoint) as response:
                if response.status == 404:
                    return None
                if response.status != 200:
                    raise RuntimeError(f"Roblox user lookup returned HTTP {response.status}.")
                user = await response.json(content_type=None)
        else:
            endpoint = "https://users.roblox.com/v1/usernames/users"
            async with session.post(
                endpoint,
                json={"usernames": [query], "excludeBannedUsers": True},
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f"Roblox username lookup returned HTTP {response.status}.")
                results = await response.json(content_type=None)
            users = results.get("data") if isinstance(results, dict) else None
            user = users[0] if users else None

        if not isinstance(user, dict):
            return None
        roblox_id = str(user.get("id") or "").strip()
        username = _str(user.get("name"))
        if not roblox_id.isdigit() or not username:
            return None

        headshot_url = None
        thumbnail_endpoint = "https://thumbnails.roblox.com/v1/users/avatar-headshot"
        params = {
            "userIds": roblox_id,
            "size": "150x150",
            "format": "Png",
            "isCircular": "false",
        }
        async with session.get(thumbnail_endpoint, params=params) as response:
            if response.status == 200:
                thumbnails = await response.json(content_type=None)
                items = thumbnails.get("data") if isinstance(thumbnails, dict) else None
                if items:
                    headshot_url = _safe_roblox_image_url(items[0].get("imageUrl"))
            else:
                print(f"[ROBLOX] Headshot lookup returned HTTP {response.status}.")

    return {
        "username": username,
        "roblox_id": roblox_id,
        "headshot_url": headshot_url,
        "source": "manual",
    }


def get_link_owner(roblox_username):
    return next(
        (
            discord_id
            for discord_id, linked_username in _links.items()
            if normalize_player_name(linked_username) == normalize_player_name(roblox_username)
        ),
        None,
    )


def save_account_link(discord_id, roblox_username):
    owner = get_link_owner(roblox_username)
    if owner and owner != discord_id:
        return "already_linked"

    previous_links = _links.copy()
    _links[discord_id] = roblox_username
    if not save_links():
        _links.clear()
        _links.update(previous_links)
        return "save_failed"
    return "saved"


async def start_manual_link(member, profile):
    discord_id = str(member.id)
    existing_link = _links.get(discord_id)
    if existing_link:
        return f"✅ Your account is already verified as **{existing_link}**. Use `/unlink` before changing it."

    if get_link_owner(profile["username"]):
        return "❌ That Roblox account is already linked to another Discord account."

    pending = _pending_links.get(discord_id)
    if pending and time.monotonic() - pending["created"] < 30:
        return "⏳ Please wait 30 seconds before requesting another verification code."

    players = await fetch_erlc_players()
    if players is None:
        return "❌ I couldn't reach the ER:LC server right now. Try again shortly."

    roblox_username = profile["username"]
    match = next(
        (
            parse_player_name(player)
            for player in players
            if normalize_player_name(parse_player_name(player)) == normalize_player_name(roblox_username)
        ),
        None,
    )
    if not match:
        return (
            f"❌ I can't see **{roblox_username}** in the ER:LC server. "
            "Join the server with this account and try again."
        )

    code = f"{secrets.randbelow(10**6):06d}"
    if not await send_in_game_pm(
        match,
        f"DISPATCH: Your Discord link code is {code}. Enter it with /verify in Discord. If this was not you, ignore this.",
    ):
        return "❌ I couldn't send an in-game verification message. Try again shortly."

    now = time.monotonic()
    _pending_links[discord_id] = {
        "name": match,
        "code": code,
        "expires": now + 300,
        "created": now,
        "attempts": 0,
    }
    return (
        f"📩 Profile confirmed. I sent a 6-digit code to **{match}** in-game. "
        "Run `/verify` with that code within 5 minutes to finish linking."
    )


class RobloxAccountModal(discord.ui.Modal, title="Find Roblox account"):
    account_input = discord.ui.Label(
        text="Roblox username or user ID",
        component=discord.ui.TextInput(
            placeholder="Enter a Roblox username or numeric ID",
            max_length=20,
        ),
    )

    def __init__(self, owner_id):
        super().__init__(timeout=300)
        self.owner_id = owner_id

    async def on_submit(self, interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This form belongs to another user.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            profile = await fetch_roblox_profile(self.account_input.component.value)
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as e:
            print(f"[ROBLOX] Profile lookup failed: {type(e).__name__}: {e}")
            await interaction.followup.send(
                "❌ Roblox profile lookup is unavailable right now. Please try again later.",
                ephemeral=True,
            )
            return

        if not profile:
            await interaction.followup.send(
                "❌ I couldn't find that Roblox username or ID. Check it and try `/link` again.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            view=RobloxProfileConfirmationView(self.owner_id, profile),
            ephemeral=True,
        )


class RobloxProfileButton(discord.ui.Button):
    def __init__(self, confirm):
        self.confirm = confirm
        super().__init__(
            label="Yes" if confirm else "No",
            style=discord.ButtonStyle.success if confirm else discord.ButtonStyle.danger,
        )

    async def callback(self, interaction):
        view = self.view
        if interaction.user.id != view.owner_id:
            await interaction.response.send_message("This profile prompt belongs to another user.", ephemeral=True)
            return

        if not self.confirm:
            await interaction.response.send_modal(RobloxAccountModal(view.owner_id))
            return

        if view.profile["source"] == "melonly":
            link_result = save_account_link(str(view.owner_id), view.profile["username"])
            if link_result == "saved":
                response_text = f"Roblox profile linked successfully, **{view.profile['username']}**."
            elif link_result == "already_linked":
                response_text = "❌ That Roblox account is already linked to another Discord account."
            else:
                response_text = "❌ I couldn't save your link. Please try `/link` again later."
            await interaction.response.send_message(response_text, ephemeral=True)
        else:
            await interaction.response.defer(ephemeral=True)
            response_text = await start_manual_link(interaction.user, view.profile)
            await interaction.followup.send(response_text, ephemeral=True)

        for item in view.buttons:
            item.disabled = True
        view.stop()
        try:
            await interaction.message.edit(view=view)
        except discord.HTTPException as e:
            print(f"[LINK] Could not disable profile confirmation buttons: {e}")


class RobloxAccountFormButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Enter Roblox username or ID",
            style=discord.ButtonStyle.primary,
        )

    async def callback(self, interaction):
        if interaction.user.id != self.view.owner_id:
            await interaction.response.send_message("This form belongs to another user.", ephemeral=True)
            return
        await interaction.response.send_modal(RobloxAccountModal(self.view.owner_id))


class RobloxAccountPromptView(discord.ui.LayoutView):
    def __init__(self, owner_id):
        super().__init__(timeout=180)
        self.owner_id = owner_id
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    "# Confirm your Roblox profile\n"
                    "I couldn't retrieve a Melonly-verified profile for your Discord account.\n"
                    "Enter your Roblox username or user ID to look up your profile."
                ),
                discord.ui.Separator(),
                discord.ui.ActionRow(RobloxAccountFormButton()),
            )
        )


class RobloxProfileConfirmationView(discord.ui.LayoutView):
    def __init__(self, owner_id, profile):
        super().__init__(timeout=180)
        self.owner_id = owner_id
        self.profile = profile

        profile_text = discord.ui.TextDisplay(
            f"### {profile['username']}\n"
            f"**ID:** `{profile['roblox_id']}`\n"
            "Is this your Roblox profile?"
        )
        headshot_url = profile.get("headshot_url")
        if headshot_url:
            profile_section = discord.ui.Section(
                profile_text,
                accessory=discord.ui.Thumbnail(
                    headshot_url,
                    description=f"{profile['username']} Roblox headshot",
                ),
            )
        else:
            profile_section = profile_text

        self.buttons = (
            RobloxProfileButton(confirm=True),
            RobloxProfileButton(confirm=False),
        )
        buttons = discord.ui.ActionRow(*self.buttons)
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("# Is this you?"),
                discord.ui.Separator(),
                profile_section,
                discord.ui.Separator(),
                buttons,
            )
        )


@main_bot.tree.command(name="link", description="Link your Discord account to your in-game ER:LC username")
async def link_cmd(interaction: discord.Interaction):
    if interaction.channel_id not in ALLOWED_COMMAND_CHANNELS:
        await interaction.response.send_message(_wrong_channel_msg(), ephemeral=True)
        return
    linked_username = _links.get(str(interaction.user.id))
    if linked_username:
        await interaction.response.send_message(
            f"✅ Your account is already verified as **{linked_username}**. "
            "Use `/unlink` before linking a different Roblox account.",
            ephemeral=True,
        )
        return
    await interaction.response.defer(ephemeral=True)
    profile = await fetch_melonly_profile(interaction.user.id)
    if profile:
        await interaction.followup.send(
            view=RobloxProfileConfirmationView(interaction.user.id, profile),
            ephemeral=True,
        )
    else:
        await interaction.followup.send(
            view=RobloxAccountPromptView(interaction.user.id),
            ephemeral=True,
        )


@main_bot.tree.command(name="verify", description="Finish linking with the code sent to you in-game")
@app_commands.describe(code="The 6-digit code from your in-game PM")
async def verify_cmd(interaction: discord.Interaction, code: str):
    if interaction.channel_id not in ALLOWED_COMMAND_CHANNELS:
        await interaction.response.send_message(_wrong_channel_msg(), ephemeral=True)
        return
    uid = str(interaction.user.id)
    linked_username = _links.get(uid)
    if linked_username:
        await interaction.response.send_message(
            f"✅ Your account is already verified as **{linked_username}**.",
            ephemeral=True,
        )
        return
    pending = _pending_links.get(uid)
    if not pending or time.monotonic() > pending["expires"]:
        _pending_links.pop(uid, None)
        await interaction.response.send_message("❌ No active link request. Run `/link` first.", ephemeral=True)
        return

    if not secrets.compare_digest(code.strip(), pending["code"]):
        pending["attempts"] += 1
        if pending["attempts"] >= 5:
            _pending_links.pop(uid, None)
            await interaction.response.send_message("❌ Too many wrong codes. Run `/link` again.", ephemeral=True)
        else:
            await interaction.response.send_message("❌ That code is incorrect.", ephemeral=True)
        return

    name = pending["name"]
    link_result = save_account_link(uid, name)
    if link_result == "already_linked":
        _pending_links.pop(uid, None)
        await interaction.response.send_message(
            "❌ That Roblox account is already linked to another Discord account.",
            ephemeral=True,
        )
        return
    if link_result == "save_failed":
        await interaction.response.send_message(
            "❌ I couldn't save your link. Please try `/verify` again shortly.",
            ephemeral=True,
        )
        return
    _pending_links.pop(uid, None)
    await interaction.response.send_message(f"✅ Linked to **{name}**. You can join your RTO now.", ephemeral=True)


@main_bot.tree.command(name="unlink", description="Remove the link between your Discord account and your in-game username")
async def unlink_cmd(interaction: discord.Interaction):
    if interaction.channel_id not in ALLOWED_COMMAND_CHANNELS:
        await interaction.response.send_message(_wrong_channel_msg(), ephemeral=True)
        return
    discord_id = str(interaction.user.id)
    linked_name = _links.pop(discord_id, None)
    if linked_name:
        if save_links():
            await interaction.response.send_message("✅ Your link was removed.", ephemeral=True)
        else:
            _links[discord_id] = linked_name
            await interaction.response.send_message(
                "❌ I couldn't save that change. Please try again later.",
                ephemeral=True,
            )
    else:
        await interaction.response.send_message("You don't have a linked account.", ephemeral=True)


@main_bot.event
async def on_message(message):
    if message.author.bot:
        return
    if main_bot.user.mentioned_in(message) and not message.mention_everyone:
        file = logo_file()
        kwargs = {"view": get_botinfo_view()}
        if file:
            kwargs["file"] = file
        await message.channel.send(**kwargs)
    await main_bot.process_commands(message)


@main_bot.event
async def on_voice_state_update(member, before, after):
    logger.info(
        "Discord voice-state event: guild=%s member=%s name=%r before_channel=%s after_channel=%s "
        "self_mute=%s self_deaf=%s mute=%s deaf=%s",
        member.guild.id,
        member.id,
        member.name,
        getattr(before.channel, "id", None),
        getattr(after.channel, "id", None),
        after.self_mute,
        after.self_deaf,
        after.mute,
        after.deaf,
    )
    if member.bot:
        return
    # Only react to actual channel changes (not mute/deafen toggles)
    if before.channel == after.channel:
        return
    was_in_rto = bool(before.channel and "RTO" in before.channel.name.upper())
    is_in_rto = bool(after.channel and "RTO" in after.channel.name.upper())
    if was_in_rto and not is_in_rto:
        main_bot._forget_rto_member(member.id)
    if after.channel and after.channel.id != WAITING_ROOM_ID and "RTO" in after.channel.name.upper():
        waiting_room = member.guild.get_channel(WAITING_ROOM_ID)
        if waiting_room:
            logger.info("RTO join detected: member=%s channel=%s", member.id, after.channel.id)
            await main_bot.sync_member_rto(member, waiting_room)
        else:
            logger.error("RTO join cannot be verified: waiting room missing guild=%s member=%s", member.guild.id, member.id)


@main_bot.event
async def on_member_remove(member):
    logger.info("Discord member-remove event: guild=%s member=%s name=%r", member.guild.id, member.id, member.name)
    if str(member.id) in _managed_callsigns:
        _managed_callsigns.pop(str(member.id), None)
        save_callsign_state()


# --- Web Server ---
def file_handler(path: Path):
    async def handler(request):
        if not path.exists():
            return web.Response(status=404, text="Not found")
        return web.FileResponse(path)
    return handler


def _signature_candidates(signature: str):
    """Hex, standard Base64 and URL-safe Base64 (padded or not). Wrong-length decodes are filtered later."""
    signature = signature.strip()
    out = []
    try:
        out.append(bytes.fromhex(signature))
    except ValueError:
        pass
    padded = signature + "=" * (-len(signature) % 4)
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            out.append(decoder(padded))
        except ValueError:
            pass
    return out


def verify_erlc_signature(signature: str, timestamp: str, body: bytes) -> bool:
    message = timestamp.encode("utf-8") + body
    for sig in _signature_candidates(signature):
        if len(sig) != 64:
            continue
        try:
            ERLC_PUBLIC_KEY.verify(message, sig)
            return True
        except BadSignatureError:
            continue
    return False


def clean_field(value, default, limit=1024):
    """Discord rejects empty or oversized embed fields; ER:LC can send empty strings."""
    text = str(value).strip() if value is not None else ""
    return (text or default)[:limit]


def classify_call_priority(payload: dict, details: str) -> str:
    explicit_priority = str(payload.get("Priority") or payload.get("Severity") or "").strip().lower()
    if explicit_priority in {"low", "medium", "high"}:
        return explicit_priority

    description = details.lower()
    high_risk_terms = (
        r"\b(shoot(?:ing)?|gun|weapon|fire|explosion|crash|injur(?:y|ies|ed)|"
        r"unconscious|trapped|robbery|assault|stabbing|hostage)\b"
    )
    if re.search(high_risk_terms, description):
        return "high"
    if re.search(r"\b(noise complaint|parking complaint|non[- ]?emergency|minor issue)\b", description):
        return "low"
    return "medium"


def matches_erlc_call(tracked: dict, live_call: dict) -> bool:
    details = str(tracked.get("details") or "").strip().casefold()
    location = str(tracked.get("location") or "").strip().casefold()
    live_details = str(live_call.get("Description") or "").strip().casefold()
    live_location = str(
        live_call.get("PositionDescriptor") or live_call.get("Position") or ""
    ).strip().casefold()
    if not details or not location or details != live_details or location != live_location:
        return False

    caller_id = str(tracked.get("caller") or "").split(":")[-1]
    live_caller_id = str(live_call.get("Caller") or "").split(":")[-1]
    return not caller_id.isdecimal() or not live_caller_id.isdecimal() or caller_id == live_caller_id


async def handle_enroute_click(interaction: discord.Interaction, tracking_id: str):
    tracked = main_bot.tracked_calls.get(tracking_id)
    if not tracked or tracked.get("completed"):
        await interaction.response.send_message(
            "This call is no longer active.",
            ephemeral=True,
        )
        return

    discord_id = str(interaction.user.id)
    linked_username = _links.get(discord_id)
    if not linked_username:
        await interaction.response.send_message(
            "Link your Discord account with `/link` before responding to calls.",
            ephemeral=True,
        )
        return
    if discord_id in tracked["responders"]:
        await interaction.response.send_message(
            "You are already listed as responding to this call.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    players = await fetch_erlc_players()
    if not players:
        await interaction.followup.send(
            "ER:LC is unavailable right now, so I couldn't verify your team and callsign.",
            ephemeral=True,
        )
        return

    player = await resolve_linked_player(discord_id, players)
    if player is None:
        logger.warning(
            "Enroute linked player not found: discord_id=%s linked_username=%r live_players=%d",
            discord_id,
            linked_username,
            len(players),
        )
        await interaction.followup.send(
            "I couldn't find your linked account in the ER:LC server.",
            ephemeral=True,
        )
        return

    if main_bot.tracked_calls.get(tracking_id) is not tracked or tracked.get("completed"):
        await interaction.followup.send(
            "This call has already been completed.",
            ephemeral=True,
        )
        return
    if discord_id in tracked["responders"]:
        await interaction.followup.send(
            "You are already listed as responding to this call.",
            ephemeral=True,
        )
        return
    department = department_for_player_team(player.get("Team"))
    if department not in tracked["departments"]:
        await interaction.followup.send(
            "Your current ER:LC team is not assigned to this call.",
            ephemeral=True,
        )
        return
    callsign = str(player.get("Callsign") or "").strip()
    if not callsign:
        await interaction.followup.send(
            "Set an in-game callsign before responding to calls.",
            ephemeral=True,
        )
        return

    tracked["responders"][discord_id] = {
        "callsign": callsign[:64],
        "department": department,
        "on_scene": False,
        "at": time.time(),
    }
    if not save_dispatch_calls(main_bot.tracked_calls):
        tracked["responders"].pop(discord_id, None)
        await interaction.followup.send(
            "I couldn't save your response status. Please try again.",
            ephemeral=True,
        )
        return
    await main_bot.refresh_call_messages(tracking_id)
    await interaction.followup.send(
        f"You're enroute as **{callsign}**.",
        ephemeral=True,
    )


def cad_department_for_player_team(team: str):
    normalized = str(team or "").strip().lower()
    if any(term in normalized for term in ("fire", "rescue", "ems", "medical", "ambulance")):
        return "fire"
    if "transport" in normalized or normalized in {"mot", "dot"}:
        return "dot"
    if "sheriff" in normalized or "provincial" in normalized:
        return "opp"
    if "police" in normalized or "border" in normalized or "law enforcement" in normalized:
        return "cbsa"
    return None


def cad_can_see_player(department, team):
    player_department = cad_department_for_player_team(team)
    return department == "staff" or player_department == department or (
        department == "cbsa" and player_department == "opp"
    )


def cad_on_department_team(department, team):
    if department == "staff":
        return "sheriff" in str(team or "").strip().lower()
    return cad_department_for_player_team(team) == department


def department_for_player_team(team: str):
    normalized = str(team or "").strip().lower()
    if any(term in normalized for term in ("police", "sheriff", "law enforcement")):
        return "police"
    if any(term in normalized for term in ("fire", "rescue", "ems", "medical", "ambulance")):
        return "fire"
    if "transport" in normalized or normalized == "mot" or normalized == "dot":
        return "dot"
    return None


def is_player_near_call(player: dict, call: dict) -> bool:
    player_location = player.get("Location")
    call_position = call.get("Position")
    if not isinstance(player_location, dict) or not isinstance(call_position, (list, tuple)) or len(call_position) < 2:
        return False
    try:
        player_x = float(player_location["LocationX"])
        player_z = float(player_location["LocationZ"])
        call_x = float(call_position[0])
        call_z = float(call_position[1])
    except (KeyError, TypeError, ValueError):
        return False
    if not all(math.isfinite(value) for value in (player_x, player_z, call_x, call_z)):
        return False
    return math.hypot(player_x - call_x, player_z - call_z) <= ON_SCENE_RADIUS


def responding_units_text(tracked: dict) -> str:
    departments = tracked.get("departments", [])
    responders = tracked.get("responders", {})
    groups = departments if len(departments) > 1 else [departments[0] if departments else "police"]
    sections = []
    for department in groups:
        units = [
            responder
            for responder in responders.values()
            if responder.get("department") == department
        ]
        units.sort(key=lambda responder: str(responder.get("callsign") or "").casefold())
        heading = (
            f"**Responding units — {DEPARTMENT_LABELS.get(department, department.upper())}:**"
            if len(departments) > 1
            else "**Responding units:**"
        )
        entries = [
            f"- {unit['callsign']}{' (On scene)' if unit.get('on_scene') else ''}"
            for unit in units
        ] or ["- None yet"]
        sections.append("\n".join([heading, *entries]))
    return "\n\n".join(sections)


def call_information_text(tracked: dict) -> str:
    department_label = " / ".join(
        DEPARTMENT_LABELS.get(department, department.upper())
        for department in tracked.get("departments", [])
    )
    lines = [
        f"## <:phonecall:1568426067620798526> 911 Dispatch\n-# {department_label}",
    ]
    if tracked.get("call_number"):
        lines.append(f"**Incident**　#{tracked['call_number']}  ·  **Priority**　{tracked['priority'].upper()}")
    else:
        lines.append(f"**Priority**　{tracked['priority'].upper()}")
    lines.extend([
        f"**Location**\n{tracked['location']}",
        f"**Caller**　{tracked['caller']}  ·  **Received**　<t:{int(tracked['created_at'])}:R>",
        f"**Details**\n{tracked['details']}",
    ])
    if tracked.get("completed"):
        lines.append(f"**Status:** {tracked.get('completion_reason', 'Call completed.')}")
        lines = [f"~~{line}~~" if line else line for line in lines]
    return "\n".join(lines)


class EnrouteButton(discord.ui.Button):
    def __init__(self, tracking_id):
        super().__init__(
            label="Enroute",
            style=discord.ButtonStyle.success,
            custom_id=f"obd:enroute:{tracking_id}",
        )
        self.tracking_id = tracking_id

    async def callback(self, interaction):
        await handle_enroute_click(interaction, self.tracking_id)


class CallDispatchView(discord.ui.LayoutView):
    def __init__(self, tracking_id, tracked):
        super().__init__(timeout=None)
        call_text = call_information_text(tracked)
        responder_text = responding_units_text(tracked)
        if tracked.get("completed"):
            responder_text = "\n".join(
                f"~~{line}~~" if line else line
                for line in responder_text.splitlines()
            )
        children = [discord.ui.TextDisplay(call_text),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.large),
            discord.ui.TextDisplay(responder_text),
        ]
        if not tracked.get("completed"):
            children.extend([discord.ui.Separator(), discord.ui.ActionRow(EnrouteButton(tracking_id))])
        priority_colors = {
            "low": discord.Color.green(),
            "medium": discord.Color.yellow(),
            "high": discord.Color.red(),
        }
        self.add_item(
            discord.ui.Container(
                *children,
                accent_color=priority_colors.get(tracked.get("priority")),
            )
        )


class StartupNotificationView(discord.ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    "## <:signal:1568381854497906738> Dispatch System Online\n"
                    "Ontario Border Dispatch and all departmental worker bots are now active and monitoring frequencies."
                ),
                discord.ui.Separator(),
                discord.ui.TextDisplay("-# Ontario Border Dispatch System"),
            )
        )


async def get_text_channel(key):
    channel_id = TEXT_CHANNELS[key]
    channel = main_bot.get_channel(channel_id)
    if channel:
        logger.debug("Dispatch text channel resolved from cache: key=%s channel=%s type=%s", key, channel.id, type(channel).__name__)
        return channel
    try:
        channel = await main_bot.fetch_channel(channel_id)
        logger.info("Dispatch text channel fetched: key=%s channel=%s type=%s", key, channel.id, type(channel).__name__)
        return channel
    except Exception:
        logger.exception("Could not resolve dispatch text channel: key=%s channel=%s", key, channel_id)
        return None


async def handle_911_event(payload: dict, event_ref=None):
    logger.info("Processing Call911 payload: event_ref=%s keys=%s", event_ref, sorted(payload.keys()))
    call_caller = clean_field(payload.get("Caller"), "Unknown Caller", 256)
    call_location = clean_field(payload.get("Location") or payload.get("PositionDescriptor") or payload.get("Position"), "Unknown Location", 256)
    call_details = clean_field(payload.get("Details") or payload.get("Description"), "No details provided", 1024)
    priority = classify_call_priority(payload, call_details)
    call_number = payload.get("CallNumber")
    call_number = str(call_number) if call_number is not None else None
    # Only active calls block a CallNumber; a completed call must not swallow a later call that reuses the number.
    existing = next(((tid, t) for tid, t in main_bot.tracked_calls.items()
                     if call_number and str(t.get("call_number")) == call_number and not t.get("completed")), None)
    if existing and not existing[1].get("cad_only"):
        logger.warning("Duplicate active call ignored: event_ref=%s call_number=%s", event_ref, call_number)
        return
    department_value = payload.get("Department") or payload.get("Team") or "police"
    department_values = department_value if isinstance(department_value, (list, tuple, set)) else [department_value]
    department_names = [
        name
        for value in department_values
        for name in re.split(r"[,;/&]|\band\b", str(value), flags=re.IGNORECASE)
    ]

    department_aliases = {
        "police": ("police", "sheriff", "law enforcement"),
        "fire": ("fire", "rescue", "ems", "medical", "ambulance"),
        "dot": ("dot", "transportation", "department of transportation", "mot"),
    }
    departments = []
    for name in department_names:
        normalized = re.sub(r"\s+", " ", str(name).strip().lower())
        if normalized in department_aliases["police"] or any(
            term in normalized for term in ("police", "sheriff", "law enforcement")
        ):
            department = "police"
        elif normalized in department_aliases["fire"] or any(
            term in normalized for term in ("fire", "rescue", "ems", "medical", "ambulance")
        ):
            department = "fire"
        elif normalized in department_aliases["dot"] or "transport" in normalized:
            department = "dot"
        else:
            continue
        if department not in departments:
            departments.append(department)
    if not departments:
        logger.warning(
            "Unrecognized call department; using police fallback: event_ref=%s value=%r",
            event_ref,
            department_value,
        )
        departments = ["police"]
    if not existing and not call_number:
        normalized_call = {**payload, "Description": payload.get("Details") or payload.get("Description"),
                           "PositionDescriptor": payload.get("Location") or payload.get("PositionDescriptor")}
        candidates = [(tid, t) for tid, t in main_bot.tracked_calls.items()
                      if t.get("cad_only") and not t.get("completed")
                      and any(dept in t.get("departments", []) for dept in departments)
                      and matches_erlc_call(t, normalized_call)]
        if len(candidates) == 1:
            existing = candidates[0]
        elif len(candidates) > 1:
            logger.warning("Ambiguous CAD calls for webhook; waiting for numbered polling: event_ref=%s", event_ref)
            return
    dept_label = " / ".join(dept.upper() for dept in departments)
    tracking_id = existing[0] if existing else uuid.uuid4().hex
    logger.info(
        "911 call accepted: event_ref=%s tracking_id=%s call_number=%s departments=%s priority=%s",
        event_ref,
        tracking_id,
        call_number,
        dept_label,
        priority,
    )
    tracked = existing[1] if existing else {
        "call_number": call_number,
        "departments": departments,
        "priority": priority,
        "caller": call_caller,
        "location": call_location,
        "details": call_details,
        "call_position": payload.get("Position"),
        "created_at": time.time(),
        "observed_active": False,
        "responders": {},
        "message_refs": [],
        "messages": [],
        "completed": False,
    }
    if existing:
        tracked["cad_only"] = False
        departments = tracked["departments"]
        call_number = tracked["call_number"]
    main_bot.tracked_calls[tracking_id] = tracked
    main_bot.registered_call_views.add(tracking_id)
    if call_number:
        main_bot.seen_call_numbers.add(call_number)
    # Audio first (unchanged behaviour), then the embeds; each isolated so one failure can't block the other.
    pre_text = "There is an incoming call, please silence the RTO."
    call_text = f"Caller: {call_caller}. Description: {call_details}. Location: {call_location}."
    for dept in departments:
        target = workers.get(dept)
        if target:
            await target.audio_queue.put((tracking_id, pre_text, call_text))
            logger.info(
                "Voice announcement queued: tracking_id=%s department=%s worker=%r queue_size=%d",
                tracking_id,
                dept,
                target.bot_name,
                target.audio_queue.qsize(),
            )
        else:
            logger.error("No voice worker configured: tracking_id=%s department=%s", tracking_id, dept)

    channels_to_notify = list(dict.fromkeys(departments + ["staff_log"]))
    for key in channels_to_notify:
        channel = await get_text_channel(key)
        if not channel:
            logger.error(
                "911 call channel unavailable: event_ref=%s tracking_id=%s route=%s channel_id=%s",
                event_ref,
                tracking_id,
                key,
                TEXT_CHANNELS[key],
            )
            continue
        try:
            logger.info(
                "Posting 911 call view: event_ref=%s tracking_id=%s route=%s channel=%s channel_type=%s",
                event_ref,
                tracking_id,
                key,
                channel.id,
                type(channel).__name__,
            )
            message = None
            for attempt in range(4):
                try:
                    message = await channel.send(view=CallDispatchView(tracking_id, tracked))
                    break
                except discord.HTTPException as e:
                    # 4xx other than rate limits will not succeed on retry.
                    if attempt == 3 or (400 <= e.status < 500 and e.status != 429):
                        raise
                    delay = 2 ** attempt
                    logger.warning("Retrying 911 call post in %ss: tracking_id=%s route=%s status=%s", delay, tracking_id, key, e.status)
                    await asyncio.sleep(delay)
            tracked["messages"].append(message)
            tracked["message_refs"].append({
                "channel_id": message.channel.id,
                "message_id": message.id,
            })
            save_dispatch_calls(main_bot.tracked_calls)
            logger.info(
                "911 call view posted: event_ref=%s tracking_id=%s route=%s channel=%s message=%s",
                event_ref,
                tracking_id,
                key,
                message.channel.id,
                message.id,
            )
        except Exception:
            logger.exception(
                "Could not post 911 call view: event_ref=%s tracking_id=%s route=%s channel=%s",
                event_ref,
                tracking_id,
                key,
                channel.id,
            )
    if not tracked["messages"] and not tracked["responders"]:
        logger.error(
            "911 call was not posted to any channel; removing untracked call: event_ref=%s tracking_id=%s",
            event_ref,
            tracking_id,
        )
        main_bot.tracked_calls.pop(tracking_id, None)
        main_bot.registered_call_views.discard(tracking_id)
        save_dispatch_calls(main_bot.tracked_calls)
    elif not tracked["messages"]:
        logger.error("911 call could not be posted; preserving CAD responders: tracking_id=%s", tracking_id)
        save_dispatch_calls(main_bot.tracked_calls)
    if not ERLC_SERVER_KEY:
        logger.error("Live call status cannot be synchronized: ERLC_SERVER_KEY is not configured")


async def handle_erlc_webhook(request):
    request_ref = uuid.uuid4().hex[:12]
    started_at = time.monotonic()
    logger.info(
        "ER:LC webhook request received: request=%s method=%s path=%s content_length=%s remote=%s",
        request_ref,
        request.method,
        request.path,
        request.content_length,
        request.remote,
    )
    try:
        raw_body = await request.read()
        signature = request.headers.get("X-Signature-Ed25519")
        timestamp = request.headers.get("X-Signature-Timestamp")
        if not signature or not timestamp:
            logger.error("ER:LC webhook rejected: request=%s reason=missing_signature_headers", request_ref)
            return web.Response(status=400, text="Missing signature headers")

        if not verify_erlc_signature(signature, timestamp, raw_body):
            logger.error(
                "ER:LC webhook rejected: request=%s reason=invalid_signature signature_length=%d",
                request_ref,
                len(signature),
            )
            return web.Response(status=401, text="Invalid signature")

        data = await request.json()
        events = data.get("events", [data]) if isinstance(data, dict) else data
        if not isinstance(events, list):
            logger.error("ER:LC webhook rejected: request=%s reason=events_not_a_list", request_ref)
            return web.Response(status=400, text="Invalid events payload")
        logger.info("ER:LC webhook signature verified: request=%s body_bytes=%d event_count=%d", request_ref, len(raw_body), len(events))

        for event_index, event_payload in enumerate(events):
            event_ref = f"{request_ref}:{event_index}"
            # One malformed event must not drop the rest of the batch.
            try:
                if not isinstance(event_payload, dict):
                    logger.error("ER:LC webhook event skipped: event_ref=%s reason=event_not_an_object type=%s", event_ref, type(event_payload).__name__)
                    continue
                event_type = event_payload.get("event", event_payload.get("Type", "Unknown"))
                logger.info("ER:LC webhook event received: event_ref=%s event_type=%r keys=%s", event_ref, event_type, sorted(event_payload.keys()))
                if event_type == "WebhookProbe":
                    logger.info("ER:LC webhook probe acknowledged: event_ref=%s", event_ref)
                    continue

                payload = event_payload.get("data", event_payload)
                if isinstance(payload, dict) and isinstance(payload.get("Data"), dict):
                    payload = payload["Data"]
                if not isinstance(payload, dict):
                    logger.error("ER:LC webhook event skipped: event_ref=%s reason=data_not_an_object", event_ref)
                    continue

                command = None if event_type == "Call911" else parse_cad_status_command(event_payload, payload)
                if command:
                    applied = await apply_cad_status_command(*command)
                    logger.info("ER:LC CAD status command handled: event_ref=%s action=%s applied=%s", event_ref, command[0], applied)
                elif event_type == "Call911" or "Caller" in payload:
                    logger.info("ER:LC call event recognized: event_ref=%s payload_keys=%s", event_ref, sorted(payload.keys()))
                    await handle_911_event(payload, event_ref=event_ref)
                else:
                    logger.info("ER:LC webhook event ignored: event_ref=%s event_type=%r", event_ref, event_type)
            except Exception:
                logger.exception("ER:LC webhook event processing failed: event_ref=%s", event_ref)

        logger.info(
            "ER:LC webhook request completed: request=%s events=%d duration_ms=%.1f",
            request_ref,
            len(events),
            (time.monotonic() - started_at) * 1000,
        )
        return web.Response(status=200, text="Dispatched")
    except Exception:
        logger.exception("ER:LC webhook request failed: request=%s", request_ref)
        return web.Response(status=400, text="Bad Request")


def cad_session_from_request(request):
    if len(CAD_SESSION_SECRET) < 32:
        return None
    value = request.cookies.get("cad_session", "")
    try:
        encoded, signature = value.rsplit(".", 1)
        expected = hmac.new(CAD_SESSION_SECRET.encode(), encoded.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        if payload.get("exp", 0) <= time.time():
            return None
        return payload
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def set_cad_session_cookie(response, payload, max_age):
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = hmac.new(CAD_SESSION_SECRET.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    response.set_cookie(
        "cad_session", f"{encoded}.{signature}", max_age=max_age,
        httponly=True, secure=CAD_COOKIE_SECURE, samesite="Lax", path="/",
    )


def cad_json_error(message, status):
    return web.json_response({"error": message}, status=status, headers={"Cache-Control": "no-store"})


async def cad_page(request):
    return await file_handler(CAD_PATH)(request)


async def cad_login(request):
    department = request.query.get("department", "").casefold()
    config = CAD_DEPARTMENTS.get(department)
    required = (CAD_CLIENT_ID, CAD_CLIENT_SECRET, CAD_REDIRECT_URI, CAD_GUILD_ID, MAIN_BOT_TOKEN, CAD_SESSION_SECRET)
    if not config or not all(required) or len(CAD_SESSION_SECRET) < 32 or not config["role_id"].isdecimal():
        return web.HTTPFound("/cad?error=CAD+sign-in+is+not+configured+for+this+department.")

    state = secrets.token_urlsafe(32)
    params = {
        "client_id": CAD_CLIENT_ID,
        "redirect_uri": CAD_REDIRECT_URI,
        "response_type": "code",
        "scope": "identify",
        "state": state,
    }
    response = web.HTTPFound(f"https://discord.com/oauth2/authorize?{urlencode(params)}")
    response.set_cookie(
        "cad_oauth_state", state, max_age=600, httponly=True,
        secure=CAD_COOKIE_SECURE, samesite="Lax", path="/",
    )
    response.set_cookie("cad_department", department, max_age=600, httponly=True,
                        secure=CAD_COOKIE_SECURE, samesite="Lax", path="/")
    return response


async def cad_guild_roles(discord_id, force=False, allow_fallback=True):
    now = time.monotonic()
    cached = _cad_member_roles.get(str(discord_id))
    if not force and cached and now - cached[0] < CAD_ROLE_CACHE_TTL:
        return cached[1]
    if not MAIN_BOT_TOKEN or not CAD_GUILD_ID:
        return None
    async with _cad_role_lock:
        cached = _cad_member_roles.get(str(discord_id))
        if not force and cached and time.monotonic() - cached[0] < CAD_ROLE_CACHE_TTL:
            return cached[1]
        url = f"https://discord.com/api/v10/guilds/{CAD_GUILD_ID}/members/{discord_id}"
        try:
            async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                async with session.get(url, headers={"Authorization": f"Bot {MAIN_BOT_TOKEN}"}) as response:
                    if response.status == 404:
                        return set()
                    if response.status == 200:
                        member = await response.json(content_type=None)
                        roles = {str(role) for role in member.get("roles", [])} if isinstance(member, dict) else set()
                        _cad_member_roles[str(discord_id)] = (time.monotonic(), roles)
                        return roles
                    logger.error("CAD guild-member check failed: status=%s", response.status)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            logger.exception("CAD guild-member check failed")

        if allow_fallback and CAD_GUILD_ID.isdecimal() and str(discord_id).isdecimal():
            guild = main_bot.get_guild(int(CAD_GUILD_ID))
            guild_member = guild.get_member(int(discord_id)) if guild else None
            if guild_member is not None:
                roles = {str(role.id) for role in guild_member.roles}
                _cad_member_roles[str(discord_id)] = (time.monotonic(), roles)
                return roles
        return None


async def cad_oauth_callback(request):
    if request.query.get("error"):
        return web.HTTPFound("/cad?error=Discord+sign-in+was+cancelled.")
    state = request.query.get("state", "")
    saved_state = request.cookies.get("cad_oauth_state", "")
    department = request.cookies.get("cad_department", "")
    config = CAD_DEPARTMENTS.get(department)
    code = request.query.get("code")
    if not state or not saved_state or not hmac.compare_digest(state, saved_state) or not code or not config:
        return web.HTTPFound("/cad?error=Sign-in+expired+or+could+not+be+verified.+Please+try+again.")
    if len(CAD_SESSION_SECRET) < 32:
        return web.HTTPFound("/cad?error=CAD+session+security+is+not+configured.")

    token_url = "https://discord.com/api/v10/oauth2/token"
    token_data = {
        "client_id": CAD_CLIENT_ID,
        "client_secret": CAD_CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": CAD_REDIRECT_URI,
    }
    try:
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
            async with session.post(token_url, data=token_data) as response:
                if response.status != 200:
                    logger.warning("CAD OAuth token exchange failed: status=%s", response.status)
                    return web.HTTPFound("/cad?error=Discord+sign-in+could+not+be+completed.")
                token = await response.json(content_type=None)
            async with session.get(
                "https://discord.com/api/v10/users/@me",
                headers={"Authorization": f"Bearer {token['access_token']}"},
            ) as response:
                if response.status != 200:
                    return web.HTTPFound("/cad?error=Discord+identity+could+not+be+verified.")
                user = await response.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, KeyError):
        logger.exception("CAD OAuth callback failed")
        return web.HTTPFound("/cad?error=Discord+sign-in+could+not+be+completed.")

    discord_id = str(user.get("id", ""))
    roles = await cad_guild_roles(discord_id, force=True)
    if roles is None:
        return web.HTTPFound("/cad?error=Could+not+verify+Discord+server+membership.")
    if config["role_id"] not in roles:
        return web.HTTPFound("/cad?error=You+do+not+have+the+required+department+role.")
    linked_name = _links.get(discord_id)
    players = await fetch_erlc_players()
    if players is None:
        return web.HTTPFound("/cad?error=ER%3ALC+is+unavailable.+Try+again+shortly.")
    player = next((p for p in players if linked_name and normalize_player_name(parse_player_name(p)) == normalize_player_name(linked_name)), None)
    if not player or cad_department_for_player_team(player.get("Team")) != department:
        return web.HTTPFound("/cad?error=Link+your+account+and+join+your+department+in+ER%3ALC+before+signing+in.")

    avatar_hash = user.get("avatar")
    payload = {
        "id": discord_id,
        "name": user.get("global_name") or user.get("username") or "Discord user",
        "avatar": f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar_hash}.png" if avatar_hash else None,
        "department": department,
        "exp": int(time.time()) + CAD_SESSION_TTL,
    }
    response = web.HTTPFound("/cad")
    set_cad_session_cookie(response, payload, CAD_SESSION_TTL)
    response.del_cookie("cad_oauth_state", path="/")
    response.del_cookie("cad_department", path="/")
    return response


async def cad_logout(request):
    response = web.HTTPFound("/cad")
    response.del_cookie("cad_session", path="/")
    return response


async def cad_fetch_live_snapshot():
    """Fetches one ER:LC snapshot for CAD clients; unit and call markers refresh separately at the CAD cadence."""
    now = time.monotonic()
    if now - _cad_player_snapshot["ts"] < CAD_PLAYER_CACHE_TTL and _cad_player_snapshot["players"] is not None:
        players = _cad_player_snapshot["players"]
    else:
        async with _cad_snapshot_lock:
            now = time.monotonic()
            if now - _cad_player_snapshot["ts"] < CAD_PLAYER_CACHE_TTL and _cad_player_snapshot["players"] is not None:
                players = _cad_player_snapshot["players"]
            else:
                try:
                    async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                        async with session.get(ERLC_CAD_PLAYERS_URL, headers={"server-key": ERLC_SERVER_KEY}) as response:
                            if response.status != 200:
                                return None
                            data = await response.json(content_type=None)
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    logger.exception("CAD ER:LC player snapshot failed")
                    return None
                if not isinstance(data, dict) or not isinstance(data.get("Players", []), list):
                    return None
                players = data.get("Players") or []
                vehicles = data.get("Vehicles")
                if not isinstance(vehicles, list):
                    logger.warning("CAD ER:LC snapshot did not include a vehicle list")
                    vehicles = None
                _cad_player_snapshot.update(ts=time.monotonic(), players=players, vehicles=vehicles)

    if now - _cad_emergency_snapshot["ts"] >= CAD_PLAYER_CACHE_TTL:
        async with _cad_snapshot_lock:
            now = time.monotonic()
            if now - _cad_emergency_snapshot["ts"] >= CAD_PLAYER_CACHE_TTL:
                available = False
                try:
                    async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                        async with session.get(ERLC_EMERGENCY_CALLS_URL, headers={"server-key": ERLC_SERVER_KEY}) as response:
                            if response.status != 200:
                                logger.warning("CAD ER:LC emergency snapshot failed: status=%s", response.status)
                                emergency_calls = []
                            else:
                                emergency_data = await response.json(content_type=None)
                                emergency_calls = emergency_data.get("EmergencyCalls") if isinstance(emergency_data, dict) else None
                                available = isinstance(emergency_calls, list)
                                if not available:
                                    logger.warning("CAD ER:LC emergency snapshot contained an invalid call list")
                                    emergency_calls = []
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    logger.exception("CAD ER:LC emergency snapshot failed")
                    emergency_calls = []
                _cad_emergency_snapshot.update(ts=time.monotonic(), calls=emergency_calls, available=available)
    return players, _cad_emergency_snapshot["calls"]


async def cad_authorize(request):
    session = cad_session_from_request(request)
    if not session or not session.get("id"):
        return None, None, None, cad_json_error("Sign in with Discord to access the CAD.", 401)
    department = session.get("department")
    config = CAD_DEPARTMENTS.get(department)
    if not config or not config["role_id"].isdecimal():
        return None, None, None, cad_json_error("This department CAD is not configured.", 503)
    roles = await cad_guild_roles(session["id"])
    if roles is None:
        return None, None, None, cad_json_error("Discord membership could not be checked. Try again shortly.", 503)
    if config["role_id"] not in roles:
        return None, None, None, cad_json_error("Your department role is no longer active.", 403)
    snapshot = await cad_fetch_live_snapshot()
    if snapshot is None:
        return None, None, None, cad_json_error("ER:LC is unavailable; live department access cannot be verified.", 503)
    players = snapshot[0]
    if not players:
        return None, None, None, cad_json_error("Join your linked account to your department in ER:LC to use the CAD.", 403)
    linked_name = _links.get(str(session["id"]))
    player = next((p for p in players if linked_name and normalize_player_name(parse_player_name(p)) == normalize_player_name(linked_name)), None)
    if not player or cad_department_for_player_team(player.get("Team")) != department:
        return None, None, None, cad_json_error("Join your linked account to your department in ER:LC to use the CAD.", 403)
    return session, player, players, None


async def cad_live_data(request):
    session, own_player, players, error = await cad_authorize(request)
    if error:
        return error
    department = session["department"]
    emergency_snapshot = await cad_fetch_live_snapshot()
    emergency_calls = emergency_snapshot[1] if emergency_snapshot else []
    units = []
    unit_players = []
    for player in players:
        if cad_department_for_player_team(player.get("Team")) != department:
            continue
        location = player.get("Location")
        if not isinstance(location, dict):
            continue
        try:
            x, z = float(location["LocationX"]), float(location["LocationZ"])
            if not all(math.isfinite(value) for value in (x, z)):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        vehicle = player.get("Vehicle") or player.get("VehicleName") or player.get("VehicleType")
        if isinstance(vehicle, dict):
            vehicle = vehicle.get("Name") or vehicle.get("name") or vehicle.get("DisplayName")
        units.append({
            "username": parse_player_name(player),
            "callsign": clean_field(player.get("Callsign"), "No callsign", 64),
            "team": clean_field(player.get("Team"), CAD_DEPARTMENTS[department]["label"], 64),
            "vehicle": clean_field(vehicle, "Vehicle unavailable", 96),
            "x": x,
            "z": z,
        })
    calls = []
    seen_call_numbers = set()
    for live_call in emergency_calls:
        if not isinstance(live_call, dict) or live_call.get("CallNumber") is None:
            continue
        call_number = str(live_call["CallNumber"])
        position = live_call.get("Position")
        if not isinstance(position, (list, tuple)) or len(position) < 2:
            continue
        try:
            x, z = float(position[0]), float(position[1])
            if not all(math.isfinite(value) for value in (x, z)):
                continue
        except (TypeError, ValueError):
            continue
        call_department = department_for_player_team(live_call.get("Department") or live_call.get("Team") or "")
        if call_department and call_department != department:
            continue
        if department not in ("police", "fire", "dot"):
            continue
        seen_call_numbers.add(call_number)
        calls.append({
            "call_number": call_number,
            "priority": classify_call_priority(live_call, str(live_call.get("Description") or "")),
            "caller": clean_field(live_call.get("Caller"), "Unknown Caller", 256),
            "location": clean_field(live_call.get("PositionDescriptor"), "Unknown Location", 256),
            "details": clean_field(live_call.get("Description"), "No details provided", 1024),
            "x": x,
            "z": z,
            "created_at": time.time(),
        })
    for tracked in main_bot.tracked_calls.values():
        if tracked.get("completed") or department not in tracked.get("departments", []):
            continue
        position = tracked.get("call_position")
        if not isinstance(position, (list, tuple)) or len(position) < 2:
            continue
        try:
            x, z = float(position[0]), float(position[1])
            if not all(math.isfinite(value) for value in (x, z)):
                continue
        except (TypeError, ValueError):
            continue
        calls.append({
            "call_number": tracked.get("call_number") or "Unnumbered",
            "priority": tracked.get("priority", "medium"),
            "caller": tracked.get("caller", "Unknown Caller"),
            "location": tracked.get("location", "Unknown Location"),
            "details": tracked.get("details", "No details provided"),
            "x": x,
            "z": z,
            "created_at": tracked.get("created_at"),
        })
    own_username = parse_player_name(own_player)
    return web.json_response({
        "department": department,
        "department_label": CAD_DEPARTMENTS[department]["label"],
        "user": {"name": session.get("name"), "avatar": session.get("avatar"), "player": own_username},
        "units": units,
        "calls": calls,
        "updated_at": time.time(),
    }, headers={"Cache-Control": "no-store"})


async def cad_unit_profile(request):
    session, _, players, error = await cad_authorize(request)
    if error:
        return error
    username = request.query.get("username", "").strip()
    live_unit = next((p for p in players if normalize_player_name(parse_player_name(p)) == normalize_player_name(username)
                      and cad_department_for_player_team(p.get("Team")) == session["department"]), None)
    if not live_unit:
        return cad_json_error("That unit is no longer active in this department.", 404)
    key = normalize_player_name(username)
    cached = _cad_profile_cache.get(key)
    if cached and time.monotonic() - cached[0] < 600:
        return web.json_response(cached[1], headers={"Cache-Control": "private, max-age=60"})
    try:
        profile = await fetch_roblox_profile(username)
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError):
        logger.exception("CAD Roblox profile lookup failed")
        profile = None
    result = {
        "username": profile.get("username", username) if profile else username,
        "roblox_id": profile.get("roblox_id") if profile else None,
        "headshot_url": profile.get("headshot_url") if profile else None,
        "profile_url": f"https://www.roblox.com/users/{profile['roblox_id']}/profile" if profile else None,
    }
    _cad_profile_cache[key] = (time.monotonic(), result)
    return web.json_response(result, headers={"Cache-Control": "private, max-age=60"})


async def cad_internal_authorize(request):
    if not CAD_API_KEY or not hmac.compare_digest(request.headers.get("X-CAD-API-Key", ""), CAD_API_KEY):
        return cad_json_error("Invalid CAD service credentials.", 401)
    try:
        payload = await request.json()
    except Exception:
        return cad_json_error("Invalid CAD authorization payload.", 400)
    if not isinstance(payload, dict):
        return cad_json_error("Invalid CAD authorization payload.", 400)
    discord_id = str(payload.get("discord_id") or "")
    department = str(payload.get("department") or "").casefold()
    config = CAD_DEPARTMENTS.get(department)
    if not discord_id or not config:
        return cad_json_error("Invalid CAD authorization payload.", 400)
    if not config["role_id"].isdecimal():
        return web.json_response({"error": f"{config['label']} CAD role is not configured on the API service.",
                                  "code": "department_unconfigured"}, status=503, headers={"Cache-Control": "no-store"})
    roles = await cad_guild_roles(discord_id, force=True, allow_fallback=False) if department == "staff" else await cad_guild_roles(discord_id)
    if roles is None:
        return cad_json_error("Discord membership could not be checked.", 503)
    if config["role_id"] not in roles:
        return cad_json_error("You do not have the required department role.", 403)
    snapshot = await cad_fetch_live_snapshot()
    if snapshot is None:
        return cad_json_error("ER:LC is unavailable.", 503)
    players = snapshot[0]
    own_player = await resolve_linked_player(discord_id, players)
    if not own_player or not cad_on_department_team(department, own_player.get("Team")):
        return cad_json_error("Join your linked account to your department in ER:LC.", 403)
    return web.json_response({"authorized": True, "own_username": parse_player_name(own_player)}, headers={"Cache-Control": "no-store"})


def parse_cad_status_command(*payloads):
    """Extracts (action, name, roblox_id) from a ';' custom-command webhook event, or None."""
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        text = next((payload[key].strip() for key in ("Command", "command", "Message", "message", "Content", "content", "Text", "text")
                     if isinstance(payload.get(key), str) and payload[key].strip().startswith(";")), "")
        parts = text[1:].split(None, 1)
        action = CAD_STATUS_COMMANDS.get(parts[0].casefold()) if parts else None
        if not action:
            continue
        identity = next((payload[key] for key in ("Player", "Author", "Username", "User", "Sender", "Origin") if payload.get(key)), None)
        if isinstance(identity, dict):
            name = str(identity.get("Name") or identity.get("Username") or "")
            roblox_id = str(identity.get("Id") or identity.get("UserId") or "")
        else:
            name, _, roblox_id = str(identity or "").partition(":")
        if name.strip() or roblox_id.strip():
            return action, name.strip(), roblox_id.strip()
    return None


async def apply_cad_status_command(action, name, roblox_id):
    """Records an in-game MDT status/panic command for a live CAD-department player."""
    snapshot = await cad_fetch_live_snapshot()
    players = snapshot[0] if snapshot else []
    wanted = normalize_player_name(name)
    player = next((item for item in players if (roblox_id and parse_player_id(item) == roblox_id)
                   or (wanted and normalize_player_name(parse_player_name(item)) == wanted)), None)
    if player is None:
        return False
    department = cad_department_for_player_team(player.get("Team"))
    if not department:
        return False
    key = normalize_player_name(parse_player_name(player))
    if action == "unavailable":
        _cad_unavailable_units[key] = time.time()
    elif action == "available":
        _cad_unavailable_units.pop(key, None)
    elif action == "panic":
        _cad_panics[key] = {"username": parse_player_name(player), "department": department, "at": time.time()}
    elif action == "clear_panic":
        _cad_panics.pop(key, None)
    return True


def cad_enroute_map(live_calls, dispatch_department):
    """Maps a unit (normalized username or 'id:<roblox id>') to the call it is responding to."""
    mapping = {}
    for tracked in main_bot.tracked_calls.values():
        if tracked.get("completed") or dispatch_department not in tracked.get("departments", []):
            continue
        number = str(tracked.get("call_number") or "")
        if not number:
            continue
        for discord_id, responder in tracked.get("responders", {}).items():
            linked = _links.get(str(discord_id))
            if linked and isinstance(responder, dict) and responder.get("department") == dispatch_department:
                mapping[normalize_player_name(linked)] = {"call_number": number, "on_scene": bool(responder.get("on_scene"))}
                if str(linked).strip().isdigit():
                    mapping[f"id:{str(linked).strip()}"] = mapping[normalize_player_name(linked)]
    for call in live_calls:
        if not isinstance(call, dict) or call.get("CallNumber") is None or not isinstance(call.get("Players"), list):
            continue
        if department_for_player_team(call.get("Department") or call.get("Team") or "") != dispatch_department:
            continue
        for roblox_id in call["Players"]:
            mapping.setdefault(f"id:{roblox_id}", {"call_number": str(call["CallNumber"]), "on_scene": False, "position": call.get("Position")})
    return mapping


def cad_unit_status(player, position, enroute):
    """Returns (status, call_number); precedence: panic, on_scene, enroute, unavailable, available."""
    key = normalize_player_name(parse_player_name(player))
    entry = enroute.get(key) or enroute.get(f"id:{parse_player_id(player)}")
    if key in _cad_panics:
        return "panic", entry["call_number"] if entry else None
    if entry:
        on_scene = entry.get("on_scene")
        target = entry.get("position")
        if not on_scene and isinstance(target, (list, tuple)) and len(target) >= 2:
            try:
                on_scene = math.hypot(position[0] - float(target[0]), position[1] - float(target[1])) <= ON_SCENE_RADIUS
            except (TypeError, ValueError):
                pass
        return ("on_scene" if on_scene else "enroute"), entry["call_number"]
    if key in _cad_unavailable_units:
        return "unavailable", None
    return "available", None


def prune_cad_status(players):
    online = {normalize_player_name(parse_player_name(player)) for player in players}
    now = time.time()
    if online:
        for registry in (_cad_unavailable_units, _cad_panics):
            for key in [key for key in registry if key not in online]:
                registry.pop(key, None)
    for key in [key for key, panic in _cad_panics.items() if now - panic["at"] > PANIC_EXPIRY_SECONDS]:
        _cad_panics.pop(key, None)


async def cad_internal_live(request):
    if not CAD_API_KEY or not hmac.compare_digest(request.headers.get("X-CAD-API-Key", ""), CAD_API_KEY):
        return cad_json_error("Invalid CAD service credentials.", 401)
    try:
        payload = await request.json()
    except Exception:
        return cad_json_error("Invalid CAD live-data payload.", 400)
    if not isinstance(payload, dict):
        return cad_json_error("Invalid CAD live-data payload.", 400)
    auth, error = await cad_internal_authorize_detailed(payload)
    if error is not None:
        return error
    department, own_player, players, emergency_calls = auth

    units = []
    unit_players = []
    for player in players:
        if not cad_can_see_player(department, player.get("Team")):
            continue
        location = player.get("Location")
        if not isinstance(location, dict):
            continue
        try:
            x, z = float(location["LocationX"]), float(location["LocationZ"])
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(value) for value in (x, z)):
            continue
        vehicles = _cad_player_snapshot.get("vehicles")
        owned = [
            clean_field(vehicle.get("Name"), "Unnamed vehicle", 96)
            for vehicle in vehicles or []
            if isinstance(vehicle, dict)
            and normalize_player_name(vehicle.get("Owner")) == normalize_player_name(parse_player_name(player))
        ]
        vehicle = ", ".join(owned) if owned else ("No spawned vehicle found" if vehicles is not None else "Vehicle feed unavailable")
        units.append({"username": parse_player_name(player), "callsign": clean_field(player.get("Callsign"), parse_player_name(player) if department == "staff" else "No callsign", 64), "team": clean_field(player.get("Team"), CAD_DEPARTMENTS[department]["label"], 64), "vehicle": vehicle, "x": x, "z": z})
        unit_players.append(player)

    calls = []
    seen = set()
    snapshot = await cad_fetch_live_snapshot()
    live_calls = snapshot[1] if snapshot else emergency_calls
    prune_cad_status(players)
    enroute_units = cad_enroute_map(live_calls, "police" if department in {"cbsa", "opp"} else department)
    panics = []
    for unit, player in zip(units, unit_players):
        unit["status"], unit["call_number"] = cad_unit_status(player, (unit["x"], unit["z"]), enroute_units)
        panic = _cad_panics.get(normalize_player_name(unit["username"]))
        if panic:
            panics.append({"username": unit["username"], "callsign": unit["callsign"], "department": panic["department"], "x": unit["x"], "z": unit["z"], "at": panic["at"]})
    for call in live_calls:
        if not isinstance(call, dict) or call.get("CallNumber") is None:
            continue
        number = str(call["CallNumber"])
        position = call.get("Position")
        if not isinstance(position, (list, tuple)) or len(position) < 2:
            continue
        try:
            x, z = float(position[0]), float(position[1])
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(value) for value in (x, z)):
            continue
        call_department = department_for_player_team(call.get("Department") or call.get("Team") or "")
        dispatch_department = "police" if department in {"cbsa", "opp"} else department
        if department != "staff" and call_department != dispatch_department:
            continue
        seen.add(number)
        calls.append({"call_number": number, "priority": classify_call_priority(call, str(call.get("Description") or "")), "caller": clean_field(call.get("Caller"), "Unknown Caller", 256), "location": clean_field(call.get("PositionDescriptor"), "Unknown Location", 256), "details": clean_field(call.get("Description"), "No details provided", 1024), "x": x, "z": z, "created_at": time.time()})
    for tracked in main_bot.tracked_calls.values():
        dispatch_department = "police" if department in {"cbsa", "opp"} else department
        if tracked.get("completed") or (department != "staff" and dispatch_department not in tracked.get("departments", [])) or str(tracked.get("call_number") or "") in seen:
            continue
        position = tracked.get("call_position")
        if not isinstance(position, (list, tuple)) or len(position) < 2:
            continue
        try:
            x, z = float(position[0]), float(position[1])
        except (TypeError, ValueError):
            continue
        calls.append({"call_number": tracked.get("call_number") or "Unnumbered", "priority": tracked.get("priority", "medium"), "caller": tracked.get("caller", "Unknown Caller"), "location": tracked.get("location", "Unknown Location"), "details": tracked.get("details", "No details provided"), "x": x, "z": z, "created_at": tracked.get("created_at")})

    dispatch_department = "police" if department in {"cbsa", "opp"} else department
    discord_id = str(payload.get("discord_id") or "")
    responses = []
    for tracking_id, tracked in main_bot.tracked_calls.items():
        responder = tracked.get("responders", {}).get(discord_id)
        if (tracked.get("completed") or dispatch_department not in tracked.get("departments", [])
                or not isinstance(responder, dict) or responder.get("department") != dispatch_department):
            continue
        number = str(tracked.get("call_number") or "")
        live_call = next((call for call in live_calls if isinstance(call, dict)
                          and number and str(call.get("CallNumber")) == number
                          and department_for_player_team(call.get("Department") or call.get("Team") or "") == dispatch_department), None)
        if tracked.get("observed_active") and live_call is None and _cad_emergency_snapshot["available"]:
            continue
        try:
            responded_at = float(responder.get("at", 0))
            if not math.isfinite(responded_at):
                responded_at = 0
        except (TypeError, ValueError):
            responded_at = 0
        position = live_call.get("Position") if live_call else tracked.get("call_position")
        destination = None
        if isinstance(position, (list, tuple)) and len(position) >= 2:
            try:
                x, z = float(position[0]), float(position[1])
                if math.isfinite(x) and math.isfinite(z):
                    destination = {"x": x, "z": z}
            except (TypeError, ValueError):
                pass
        responses.append((responded_at, str(tracking_id), {
            "id": str(tracking_id), "call_number": number or "Unnumbered",
            "destination": destination, "arrival_radius": ON_SCENE_RADIUS,
        }))
    navigation = max(responses, key=lambda item: (item[0], item[1]))[2] if responses else None
    return web.json_response({"department": department, "department_label": CAD_DEPARTMENTS[department]["label"],
                              "own_username": parse_player_name(own_player), "navigation": navigation,
                              "navigation_error": "Live call status is unavailable." if navigation and not _cad_emergency_snapshot["available"] else None,
                              "calls_available": _cad_emergency_snapshot["available"],
                              "units": units, "calls": calls, "panics": panics, "updated_at": time.time()}, headers={"Cache-Control": "no-store"})


async def cad_internal_enroute(request):
    if not CAD_API_KEY or not hmac.compare_digest(request.headers.get("X-CAD-API-Key", ""), CAD_API_KEY):
        return cad_json_error("Invalid CAD service credentials.", 401)
    try:
        payload = await request.json()
    except (ValueError, TypeError):
        return cad_json_error("Invalid enroute payload.", 400)
    call_number = str(payload.get("call_number") or "").strip() if isinstance(payload, dict) else ""
    if not call_number:
        return cad_json_error("Choose a call to respond to.", 400)
    auth, error = await cad_internal_authorize_detailed(payload)
    if error is not None:
        return error
    department, own_player, _players, live_calls = auth
    dispatch_department = "police" if department in {"cbsa", "opp"} else department
    discord_id = str(payload["discord_id"])
    found = next(((tid, item) for tid, item in main_bot.tracked_calls.items()
                  if not item.get("completed") and str(item.get("call_number") or "") == call_number
                  and dispatch_department in item.get("departments", [])), None)
    callsign = str(own_player.get("Callsign") or "").strip()
    if not callsign:
        return cad_json_error("Set an in-game callsign before responding to calls.", 400)
    created = False
    attached = False
    if found is None:
        if not _cad_emergency_snapshot["available"]:
            return cad_json_error("Live call status is unavailable. Please try again.", 503)
        matching_live_calls = [call for call in live_calls if isinstance(call, dict)
                               and str(call.get("CallNumber") or "") == call_number
                               and department_for_player_team(call.get("Department") or call.get("Team") or "") == dispatch_department]
        if not matching_live_calls:
            return cad_json_error("This call is no longer active or is not assigned to your department.", 404)
        if len(matching_live_calls) > 1:
            return cad_json_error("Multiple live calls have this number. Please try again after dispatch updates.", 409)
        live_call = matching_live_calls[0]
        matches = [(tid, item) for tid, item in main_bot.tracked_calls.items()
                   if not item.get("completed") and not item.get("call_number")
                   and dispatch_department in item.get("departments", []) and matches_erlc_call(item, live_call)]
        if len(matches) > 1:
            return cad_json_error("Multiple dispatch records match this call. Try again after dispatch updates.", 409)
        if matches:
            found = matches[0]
            found[1]["call_number"] = call_number
            attached = True
        else:
            tracking_id = uuid.uuid4().hex
            tracked = {
                "call_number": call_number, "departments": [dispatch_department],
                "priority": classify_call_priority(live_call, str(live_call.get("Description") or "")),
                "caller": clean_field(live_call.get("Caller"), "Unknown Caller", 256),
                "location": clean_field(live_call.get("PositionDescriptor"), "Unknown Location", 256),
                "details": clean_field(live_call.get("Description"), "No details provided", 1024),
                "call_position": live_call.get("Position"), "created_at": time.time(),
                "observed_active": True, "responders": {}, "message_refs": [], "messages": [],
                "completed": False, "cad_only": True,
            }
            main_bot.tracked_calls[tracking_id] = tracked
            found = (tracking_id, tracked)
            created = True
    tracking_id, tracked = found
    if discord_id in tracked["responders"]:
        if attached:
            tracked["call_number"] = None
        return cad_json_error("You are already listed as responding to this call.", 409)
    tracked["responders"][discord_id] = {"callsign": callsign[:64], "department": dispatch_department, "on_scene": False, "at": time.time()}
    if not save_dispatch_calls(main_bot.tracked_calls):
        tracked["responders"].pop(discord_id, None)
        if created:
            main_bot.tracked_calls.pop(tracking_id, None)
        elif attached:
            tracked["call_number"] = None
        return cad_json_error("Your response status could not be saved. Please try again.", 500)
    await main_bot.refresh_call_messages(tracking_id)
    return web.json_response({"ok": True, "call_number": call_number, "callsign": callsign}, headers={"Cache-Control": "no-store"})


async def cad_internal_panic_clear(request):
    if not CAD_API_KEY or not hmac.compare_digest(request.headers.get("X-CAD-API-Key", ""), CAD_API_KEY):
        return cad_json_error("Invalid CAD service credentials.", 401)
    try:
        payload = await request.json()
    except (ValueError, TypeError):
        return cad_json_error("Invalid panic payload.", 400)
    username = normalize_player_name(payload.get("username")) if isinstance(payload, dict) else ""
    auth, error = await cad_internal_authorize_detailed(payload) if username else (None, cad_json_error("Choose a unit panic to clear.", 400))
    if error is not None:
        return error
    panic = _cad_panics.get(username)
    if not panic or panic["department"] != auth[0]:
        return cad_json_error("That panic is no longer active in your department.", 404)
    _cad_panics.pop(username, None)
    return web.json_response({"ok": True}, headers={"Cache-Control": "no-store"})


async def cad_internal_authorize_detailed(payload, force_roles=False):
    discord_id = str(payload.get("discord_id") or "")
    department = str(payload.get("department") or "").casefold()
    config = CAD_DEPARTMENTS.get(department)
    if not discord_id or not config or not config["role_id"].isdecimal():
        return None, cad_json_error("Invalid CAD authorization payload or department configuration.", 400)
    roles = await cad_guild_roles(discord_id, force=True, allow_fallback=False) if force_roles else await cad_guild_roles(discord_id)
    if roles is None:
        return None, cad_json_error("Discord membership could not be checked.", 503)
    if config["role_id"] not in roles:
        return None, cad_json_error("You do not have the required department role.", 403)
    snapshot = await cad_fetch_live_snapshot()
    if snapshot is None:
        return None, cad_json_error("ER:LC is unavailable.", 503)
    players, emergency_calls = snapshot
    own_player = await resolve_linked_player(discord_id, players)
    if not own_player or not cad_on_department_team(department, own_player.get("Team")):
        return None, cad_json_error("Join your linked account to your department in ER:LC.", 403)
    return (department, own_player, players, emergency_calls), None


async def cad_internal_authorize_request(payload):
    auth, _ = await cad_internal_authorize_detailed(payload)
    return auth


async def cad_internal_roster(request):
    if not CAD_API_KEY or not hmac.compare_digest(request.headers.get("X-CAD-API-Key", ""), CAD_API_KEY):
        return cad_json_error("Invalid CAD service credentials.", 401)
    try:
        payload = await request.json()
    except (ValueError, TypeError):
        return cad_json_error("Invalid CAD roster payload.", 400)
    if not isinstance(payload, dict):
        return cad_json_error("Invalid CAD roster payload.", 400)
    auth, error = await cad_internal_authorize_detailed(payload, force_roles=True) if payload.get("department") == "staff" else await cad_internal_authorize_detailed(payload)
    if error is not None:
        return error
    _, own_player, players, _ = auth
    vehicles = _cad_player_snapshot.get("vehicles")
    roster = []
    for player in players:
        if not isinstance(player, dict):
            continue
        username, player_id = parse_player_name(player), parse_player_id(player)
        if not username or not player_id.isdecimal():
            continue
        stars = player.get("WantedStars")
        if not isinstance(stars, int) or isinstance(stars, bool) or stars < 0:
            stars = None
        owned = None if vehicles is None else [
            {
                "name": clean_field(vehicle.get("Name"), "Unnamed vehicle", 96),
                "plate": clean_field(vehicle.get("Plate"), "", 32),
                "color": clean_field(vehicle.get("ColorName"), "", 64),
                "texture": clean_field(vehicle.get("Texture"), "", 96),
            }
            for vehicle in vehicles
            if isinstance(vehicle, dict) and normalize_player_name(vehicle.get("Owner")) == normalize_player_name(username)
        ]
        roster.append({
            "id": player_id,
            "username": username,
            "team": clean_field(player.get("Team"), "Unknown", 64),
            "cad_department": cad_department_for_player_team(player.get("Team")),
            "callsign": clean_field(player.get("Callsign"), "", 64),
            "wanted_stars": stars,
            "permission": clean_field(player.get("Permission"), "Unknown", 64),
            "vehicles": owned,
            "officer": cad_department_for_player_team(player.get("Team")) in {"cbsa", "opp"},
        })
    return web.json_response({"players": roster, "own_id": parse_player_id(own_player)}, headers={"Cache-Control": "no-store"})


async def cad_internal_headshots(request):
    if not CAD_API_KEY or not hmac.compare_digest(request.headers.get("X-CAD-API-Key", ""), CAD_API_KEY):
        return cad_json_error("Invalid CAD service credentials.", 401)
    try:
        payload = await request.json()
    except (ValueError, TypeError):
        return cad_json_error("Invalid CAD headshot request.", 400)
    if not isinstance(payload, dict):
        return cad_json_error("Invalid CAD headshot request.", 400)
    auth, error = await cad_internal_authorize_detailed(payload)
    if error is not None:
        return error
    ids = list(dict.fromkeys(parse_player_id(player) for player in auth[2] if isinstance(player, dict) and parse_player_id(player).isdecimal()))
    headshots = {}
    try:
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as client:
            for start in range(0, len(ids), 100):
                async with client.get("https://thumbnails.roblox.com/v1/users/avatar-headshot", params={
                    "userIds": ",".join(ids[start:start + 100]), "size": "150x150",
                    "format": "Png", "isCircular": "false",
                }) as response:
                    if response.status != 200:
                        logger.warning("Roblox headshot request returned HTTP %s", response.status)
                        return cad_json_error("Roblox headshots are unavailable.", 503)
                    result = await response.json(content_type=None)
                    for item in result.get("data", []):
                        image = _safe_roblox_image_url(item.get("imageUrl"))
                        if image and str(item.get("targetId")) in ids:
                            headshots[str(item["targetId"])] = image
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        logger.exception("Roblox headshot request failed")
        return cad_json_error("Roblox headshots are unavailable.", 503)
    return web.json_response({"headshots": headshots}, headers={"Cache-Control": "no-store"})


async def cad_internal_command(request):
    if not CAD_API_KEY or not hmac.compare_digest(request.headers.get("X-CAD-API-Key", ""), CAD_API_KEY):
        return cad_json_error("Invalid CAD service credentials.", 401)
    try:
        payload = await request.json()
    except (ValueError, TypeError):
        return cad_json_error("Invalid command request.", 400)
    if not isinstance(payload, dict) or payload.get("department") != "staff":
        return cad_json_error("Staff access is required.", 403)
    auth, error = await cad_internal_authorize_detailed(payload, force_roles=True)
    if error is not None:
        return error
    command = payload.get("command")
    if not isinstance(command, str) or not command.startswith(":") or len(command) > 256 or "\n" in command or "\r" in command:
        return cad_json_error("Enter one game command beginning with : (maximum 256 characters).", 400)
    if not ERLC_SERVER_KEY:
        return cad_json_error("Game commands are not configured.", 503)
    try:
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as client:
            async with client.post(f"{ERLC_API_URL}/command", headers={"server-key": ERLC_SERVER_KEY}, json={"command": command}) as response:
                if response.status != 200:
                    logger.warning("Staff game command rejected: discord_id=%s status=%s", payload["discord_id"], response.status)
                    return cad_json_error(f"Game command was rejected (HTTP {response.status}).", 502)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        logger.exception("Staff game command request failed: discord_id=%s", payload["discord_id"])
        return cad_json_error("Game command service is unavailable; the result is unknown.", 503)
    logger.info("Staff game command submitted: discord_id=%s command=%r", payload["discord_id"], command.split()[0])
    return web.json_response({"ok": True}, headers={"Cache-Control": "no-store"})


async def cad_internal_unit_profile(request):
    if not CAD_API_KEY or not hmac.compare_digest(request.headers.get("X-CAD-API-Key", ""), CAD_API_KEY):
        return cad_json_error("Invalid CAD service credentials.", 401)
    try:
        payload = await request.json()
    except Exception:
        return cad_json_error("Invalid CAD profile payload.", 400)
    auth = await cad_internal_authorize_request(payload)
    if auth is None:
        return cad_json_error("CAD authorization failed.", 403)
    _, _, players, _ = auth
    username = str(payload.get("username") or "").strip()
    department, _, _, _ = auth
    live_unit = next((
        p for p in players
        if normalize_player_name(parse_player_name(p)) == normalize_player_name(username)
        and cad_can_see_player(department, p.get("Team"))
    ), None)
    if not live_unit:
        return cad_json_error("That unit is no longer active in this department.", 404)
    key = normalize_player_name(username)
    cached = _cad_profile_cache.get(key)
    if cached and time.monotonic() - cached[0] < 600:
        return web.json_response(cached[1], headers={"Cache-Control": "private, max-age=60"})
    try:
        profile = await fetch_roblox_profile(username)
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError):
        logger.exception("CAD Roblox profile lookup failed")
        profile = None
    result = {"username": profile.get("username", username) if profile else username, "roblox_id": profile.get("roblox_id") if profile else None, "headshot_url": profile.get("headshot_url") if profile else None, "profile_url": f"https://www.roblox.com/users/{profile['roblox_id']}/profile" if profile and profile.get("roblox_id") else None}
    _cad_profile_cache[key] = (time.monotonic(), result)
    return web.json_response(result, headers={"Cache-Control": "private, max-age=60"})


async def start_webhook_server():
    app = web.Application()
    app.router.add_get("/", file_handler(INDEX_PATH))
    app.router.add_get("/Ontario Border Dispatch Logo.jpg", file_handler(LOGO_PATH))
    app.router.add_get("/KryptonPeak Logo.png", file_handler(KP_LOGO_PATH))
    app.router.add_get("/health", lambda request: web.json_response({"status": "ok", "service": "announcer-api"}))
    app.router.add_post("/api/internal/cad/authorize", cad_internal_authorize)
    app.router.add_post("/api/internal/cad/live", cad_internal_live)
    app.router.add_post("/api/internal/cad/enroute", cad_internal_enroute)
    app.router.add_post("/api/internal/cad/panic-clear", cad_internal_panic_clear)
    app.router.add_post("/api/internal/cad/roster", cad_internal_roster)
    app.router.add_post("/api/internal/cad/headshots", cad_internal_headshots)
    app.router.add_post("/api/internal/cad/command", cad_internal_command)
    app.router.add_post("/api/internal/cad/unit-profile", cad_internal_unit_profile)
    app.router.add_post("/erlc-webhook", handle_erlc_webhook)

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", 8080).start()
    logger.info("Webhook server listening: host=0.0.0.0 port=8080")


# --- Startup ---
async def run_bot(name, client, token):
    try:
        logger.info("Starting Discord client: name=%r", name)
        await client.start(token)
    except discord.LoginFailure:
        logger.critical("Discord client login failed due to invalid token: name=%r", name)
    except Exception:
        logger.exception("Discord client crashed: name=%r", name)


async def shutdown_client(client):
    """Stop background loops (so nothing reconnects) and close the client, which leaves voice cleanly."""
    for name in ("connection_watcher", "auto_sync_loop", "callsign_sync_loop", "waiting_room_timeout_loop", "team_monitor_loop", "sync_call_completion"):
        loop_obj = getattr(client, name, None)
        if loop_obj is not None:
            loop_obj.cancel()
    try:
        await client.close()
    except Exception:
        logger.exception("Error closing Discord client: client=%r", client)


async def main():
    configured_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
    level = getattr(logging, configured_level, logging.INFO)
    discord.utils.setup_logging(level=level)
    logging.getLogger().setLevel(level)
    logger.setLevel(level)
    if os.getenv("VOICE_DEBUG"):
        logging.getLogger("discord.voice_state").setLevel(logging.DEBUG)
        logging.getLogger("discord.voice_client").setLevel(logging.DEBUG)
    logger.info(
        "Application startup: deployment=%s replica=%s log_level=%s",
        os.getenv("RAILWAY_DEPLOYMENT_ID", "local"),
        os.getenv("RAILWAY_REPLICA_ID", "-"),
        logging.getLevelName(level),
    )
    logger.info("State directory configured: %s", DATA_DIR)
    if RAILWAY_DEPLOYED and not RAILWAY_VOLUME_MOUNT_PATH:
        logger.warning("No Railway volume detected; state will not persist across redeployments")
    if not shutil.which("ffmpeg"):
        logger.critical("ffmpeg not found on PATH; no audio can play")
    for var, val in (("MAIN_BOT_TOKEN", MAIN_BOT_TOKEN), ("ERLC_SERVER_KEY", ERLC_SERVER_KEY), ("MELONLY_API_KEY", MELONLY_API_KEY)):
        if not val:
            logger.warning("Required integration configuration is missing: variable=%s", var)
    if not MAIN_BOT_TOKEN:
        logger.critical("Main bot cannot start because MAIN_BOT_TOKEN is missing")
        return

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError):
            pass

    await start_webhook_server()

    clients = [main_bot]
    jobs = [run_bot("Main bot", main_bot, MAIN_BOT_TOKEN)]
    for dept, config in WORKER_CONFIGS.items():
        if config["token"]:
            clients.append(workers[dept])
            jobs.append(run_bot(config["name"], workers[dept], config["token"]))
        else:
            logger.warning("Worker disabled because its token is missing: worker=%r department=%s", config["name"], dept)

    bot_tasks = [asyncio.create_task(j) for j in jobs]
    all_done = asyncio.gather(*bot_tasks)
    stopper = asyncio.create_task(stop_event.wait())
    await asyncio.wait([stopper, all_done], return_when=asyncio.FIRST_COMPLETED)

    if stop_event.is_set():
        logger.info("Shutdown signal received; leaving voice channels and closing bots")
        await asyncio.gather(*(shutdown_client(c) for c in clients), return_exceptions=True)
        await asyncio.wait([all_done], timeout=10)
    stopper.cancel()


if __name__ == "__main__":
    asyncio.run(main())