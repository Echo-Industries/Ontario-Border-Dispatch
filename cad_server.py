import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlencode, quote, urlsplit

import aiohttp
from aiohttp import web
from dotenv import load_dotenv
import cad_records

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
CAD_PATH = BASE_DIR / "cad.html"
LOGO_PATH = BASE_DIR / "Ontario Border Dispatch Logo.jpg"
KP_LOGO_PATH = BASE_DIR / "KryptonPeak Logo.png"
BACKGROUND_DIR = BASE_DIR / "assets" / "cad" / "backgrounds"
BACKGROUND_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}

CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "")
CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")
REDIRECT_URI = os.getenv("DISCORD_REDIRECT_URI", "")
GUILD_ID = os.getenv("CAD_GUILD_ID", "")
BOT_TOKEN = os.getenv("MAIN_BOT_TOKEN", "")
SESSION_SECRET = os.getenv("CAD_SESSION_SECRET", "")
API_URL = os.getenv("CAD_API_URL", "http://127.0.0.1:8080").rstrip("/")
API_KEY = os.getenv("CAD_API_KEY", "")
COOKIE_SECURE = os.getenv("CAD_COOKIE_SECURE", "true").strip().lower() not in {"0", "false", "no"}
PORT = int(os.getenv("CAD_PORT", "8081"))
SESSION_TTL = 8 * 60 * 60
CAD_DATA_DIR = Path(os.getenv("CAD_DATA_DIR", "/data/cad"))
logger = logging.getLogger(__name__)

DISCORD_INVITE_URL = os.getenv("CAD_DISCORD_INVITE_URL", "").strip()
LOGO_PATHS = {
    "dispatch": BASE_DIR / os.getenv("CAD_DISPATCH_LOGO", "Ontario Border Dispatch Logo.jpg"),
    "cbsa": BASE_DIR / os.getenv("CAD_CBSA_LOGO", "Canada Border Services Agency.png"),
    "opp": BASE_DIR / os.getenv("CAD_OPP_LOGO", "Ontario Provincial Patrol.png"),
    "fire": BASE_DIR / os.getenv("CAD_FIRE_LOGO", "Ontario Border Fire Service.png"),
    "dot": BASE_DIR / os.getenv("CAD_DOT_LOGO", "Ontario Border Department of Transportation.png"),
}
DEPARTMENTS = {
    "cbsa": {"label": "Canada Border Services Agency"},
    "opp": {"label": "Ontario Provincial Patrol"},
    "fire": {"label": "Ontario Border Fire Service"},
    "dot": {"label": "Ontario Border Department of Transportation"},
    "staff": {"label": "Staff"},
}


def session_payload(request):
    if len(SESSION_SECRET) < 32:
        return None
    value = request.cookies.get("cad_session", "")
    try:
        encoded, signature = value.rsplit(".", 1)
        expected = hmac.new(SESSION_SECRET.encode(), encoded.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        if payload.get("exp", 0) <= time.time():
            return None
        return payload
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def set_session(response, payload):
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = hmac.new(SESSION_SECRET.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    response.set_cookie("cad_session", f"{encoded}.{signature}", max_age=SESSION_TTL, httponly=True, secure=COOKIE_SECURE, samesite="Lax", path="/")


async def cad_page(request):
    return web.FileResponse(CAD_PATH, headers={"Cache-Control": "no-store"})


async def cad_config(request):
    return web.json_response({"discord_invite_url": DISCORD_INVITE_URL}, headers={"Cache-Control": "no-store"})


async def cad_health(request):
    api_configured = bool(API_URL and API_KEY)
    api_status = "unreachable"
    if api_configured:
        try:
            timeout = aiohttp.ClientTimeout(total=3)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(f"{API_URL}/health") as response:
                    api_status = "ok" if response.status == 200 else "outage"
        except (aiohttp.ClientError, asyncio.TimeoutError):
            api_status = "outage"
    return web.json_response({
        "status": "ok" if api_status == "ok" else "outage",
        "service": "cad",
        "announcer_api": api_status,
    }, status=200 if api_status == "ok" else 503)


async def cad_tab_icon(request):
    return web.FileResponse(BASE_DIR / "Ontario Border Dispatch Logo Circle.png")


async def cad_logo(request):
    department = request.match_info.get("department", "dispatch")
    logo_path = LOGO_PATHS.get(department, LOGO_PATHS["dispatch"])
    if not logo_path.exists():
        logo_path = LOGO_PATHS["dispatch"]
    return web.FileResponse(logo_path)


async def cad_kp_logo(request):
    return web.FileResponse(KP_LOGO_PATH)


async def cad_discord_logo(request):
    return web.FileResponse(BASE_DIR / "assets" / "cad" / "emojis" / "72024-discord.gif")


async def cad_emoji(request):
    name = request.match_info["name"]
    allowed = {item.name for item in (BASE_DIR / "assets" / "cad" / "emojis").glob("*.png")}
    if name not in allowed:
        raise web.HTTPNotFound()
    return web.FileResponse(BASE_DIR / "assets" / "cad" / "emojis" / name)


async def cad_map_image(request):
    return web.FileResponse(BASE_DIR / "assets" / "cad" / "map.png")

async def cad_navigation_asset(request):
    name = request.match_info["name"]
    if name not in {"navigation.js", "roads-summer.json"}:
        raise web.HTTPNotFound()
    return web.FileResponse(BASE_DIR / "assets" / "cad" / name)


def background_names():
    if not BACKGROUND_DIR.is_dir():
        return []
    return sorted(
        path.name for path in BACKGROUND_DIR.iterdir()
        if path.is_file() and path.suffix.lower() in BACKGROUND_EXTENSIONS
    )


async def cad_backgrounds(request):
    images = [f"/assets/cad/backgrounds/{quote(name)}" for name in background_names()]
    return web.json_response({"images": images}, headers={"Cache-Control": "no-store"})


async def cad_background_image(request):
    name = request.match_info["name"]
    base = BACKGROUND_DIR.resolve()
    path = (base / name).resolve()
    if path.parent != base or path.suffix.lower() not in BACKGROUND_EXTENSIONS or not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Cache-Control": "no-store"})


async def cad_login(request):
    required = (CLIENT_ID, CLIENT_SECRET, REDIRECT_URI, GUILD_ID, BOT_TOKEN, SESSION_SECRET, API_KEY)
    if not all(required) or len(SESSION_SECRET) < 32:
        return web.HTTPFound("/cad?error=CAD+sign-in+is+not+configured.")

    state = secrets.token_urlsafe(32)
    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": "identify",
        "state": state,
    }
    response = web.HTTPFound(f"https://discord.com/oauth2/authorize?{urlencode(params)}")
    response.set_cookie("cad_oauth_state", state, max_age=600, httponly=True, secure=COOKIE_SECURE, samesite="Lax", path="/")
    return response


async def cad_callback(request):
    if request.query.get("error"):
        return web.HTTPFound("/cad?error=Discord+sign-in+was+cancelled.")
    state = request.query.get("state", "")
    saved_state = request.cookies.get("cad_oauth_state", "")
    code = request.query.get("code")
    if not state or not saved_state or not hmac.compare_digest(state, saved_state) or not code:
        return web.HTTPFound("/cad?error=Sign-in+expired+or+could+not+be+verified.+Please+try+again.")

    token_data = {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
    }
    timeout = aiohttp.ClientTimeout(total=10)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post("https://discord.com/api/v10/oauth2/token", data=token_data) as response:
                if response.status != 200:
                    return web.HTTPFound("/cad?error=Discord+sign-in+could+not+be+completed.")
                token = await response.json(content_type=None)
            async with session.get("https://discord.com/api/v10/users/@me", headers={"Authorization": f"Bearer {token['access_token']}"}) as response:
                if response.status != 200:
                    return web.HTTPFound("/cad?error=Discord+identity+could+not+be+verified.")
                user = await response.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, KeyError):
        return web.HTTPFound("/cad?error=Discord+sign-in+could+not+be+completed.")

    discord_id = str(user.get("id") or "")
    avatar_hash = user.get("avatar")
    payload = {
        "id": discord_id,
        "name": user.get("global_name") or user.get("username") or "Discord user",
        "avatar": f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar_hash}.png" if avatar_hash else None,
        "exp": int(time.time()) + SESSION_TTL,
    }
    response = web.HTTPFound("/cad")
    set_session(response, payload)
    response.del_cookie("cad_oauth_state", path="/")
    return response


async def cad_logout(request):
    response = web.HTTPFound("/cad")
    response.del_cookie("cad_session", path="/")
    return response


async def cad_authorize_department(discord_id, department):
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as client:
        async with client.post(
            f"{API_URL}/api/internal/cad/authorize",
            headers={"X-CAD-API-Key": API_KEY},
            json={"discord_id": discord_id, "department": department},
        ) as response:
            return response.status, await response.json(content_type=None)


async def cad_departments(request):
    session = session_payload(request)
    if not session or not session.get("id"):
        return web.json_response({"error": "Sign in with Discord to access the CAD."}, status=401, headers={"Cache-Control": "no-store"})
    names = list(DEPARTMENTS)
    try:
        results = await asyncio.gather(*(cad_authorize_department(session["id"], name) for name in names))
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return web.json_response({"error": "CAD authorization service is unavailable."}, status=503, headers={"Cache-Control": "no-store"})
    def unconfigured(status, data):
        return status == 503 and isinstance(data, dict) and data.get("code") == "department_unconfigured"

    if any(status not in (200, 403) and not unconfigured(status, data) for status, data in results):
        message = next(
            (
                data.get("error")
                for status, data in results
                if status not in (200, 403) and not unconfigured(status, data) and isinstance(data, dict) and data.get("error")
            ),
            "CAD authorization could not be checked. Try again shortly.",
        )
        return web.json_response({"error": message}, status=503, headers={"Cache-Control": "no-store"})
    allowed = [name for name, (status, _) in zip(names, results) if status == 200]
    missing = [name for name, (status, data) in zip(names, results) if unconfigured(status, data)]
    return web.json_response({"departments": allowed, "unconfigured": missing}, headers={"Cache-Control": "no-store"})


async def cad_select_department(request):
    session = session_payload(request)
    if not session or not session.get("id"):
        return web.json_response({"error": "Sign in with Discord to access the CAD."}, status=401, headers={"Cache-Control": "no-store"})
    try:
        payload = await request.json()
    except (ValueError, TypeError):
        payload = {}
    department = str(payload.get("department") or "").casefold() if isinstance(payload, dict) else ""
    if department not in DEPARTMENTS:
        return web.json_response({"error": "Choose a valid department."}, status=400, headers={"Cache-Control": "no-store"})
    try:
        status, data = await cad_authorize_department(session["id"], department)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return web.json_response({"error": "CAD authorization service is unavailable."}, status=503, headers={"Cache-Control": "no-store"})
    if status != 200:
        message = data.get("error", "CAD authorization failed.") if isinstance(data, dict) else "CAD authorization failed."
        return web.json_response({"error": message}, status=403 if status == 403 else 503, headers={"Cache-Control": "no-store"})
    session["department"] = department
    response = web.json_response({"department": department, "label": DEPARTMENTS[department]["label"]}, headers={"Cache-Control": "no-store"})
    set_session(response, session)
    return response


def department_session(request):
    session = session_payload(request)
    if not session or not session.get("id"):
        return None, web.json_response({"error": "Sign in with Discord to access the CAD."}, status=401, headers={"Cache-Control": "no-store"})
    if session.get("department") not in DEPARTMENTS:
        return None, web.json_response({"error": "Choose a department to view.", "choose_department": True}, status=409, headers={"Cache-Control": "no-store"})
    return session, None


async def proxy_api(request, path, payload=None):
    session = session_payload(request)
    if not session or not session.get("id"):
        return web.json_response({"error": "Sign in with Discord to access the CAD."}, status=401)
    body = payload or {"discord_id": session["id"], "department": session.get("department")}
    timeout = aiohttp.ClientTimeout(total=10)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as client:
            async with client.post(f"{API_URL}{path}", headers={"X-CAD-API-Key": API_KEY}, json=body) as response:
                data = await response.json(content_type=None)
                headers = {"Cache-Control": "no-store"}
                return web.json_response(data, status=response.status, headers=headers)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return web.json_response({"error": "The live CAD API is unavailable."}, status=503)


async def cad_live(request):
    session, error = department_session(request)
    if error:
        return error
    timeout = aiohttp.ClientTimeout(total=10)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as client:
            async with client.post(
                f"{API_URL}/api/internal/cad/live",
                headers={"X-CAD-API-Key": API_KEY},
                json={"discord_id": session["id"], "department": session["department"]},
            ) as response:
                data = await response.json(content_type=None)
                if response.status == 401:
                    return web.json_response({"error": "CAD service credentials were rejected. Contact an administrator."}, status=503, headers={"Cache-Control": "no-store"})
                if isinstance(data, dict):
                    data["user"] = {"name": session.get("name"), "avatar": session.get("avatar")}
                return web.json_response(data, status=response.status, headers={"Cache-Control": "no-store"})
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return web.json_response({"error": "The live CAD API is unavailable."}, status=503)


async def cad_unit_profile(request):
    session, error = department_session(request)
    if error:
        return error
    return await proxy_api(request, "/api/internal/cad/unit-profile", {"discord_id": session["id"], "department": session["department"], "username": request.query.get("username", "")})


async def records_roster(request):
    session, error = department_session(request)
    if error:
        return None, None, error
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as client:
            async with client.post(
                f"{API_URL}/api/internal/cad/roster", headers={"X-CAD-API-Key": API_KEY},
                json={"discord_id": session["id"], "department": session["department"]},
            ) as response:
                data = await response.json(content_type=None)
                if response.status != 200:
                    status = 403 if response.status == 403 else 503
                    message = data.get("error", "CAD authorization failed.") if isinstance(data, dict) else "CAD authorization failed."
                    return None, None, web.json_response({"error": message}, status=status)
                if not isinstance(data, dict) or not isinstance(data.get("players"), list) or not data.get("own_id"):
                    return None, None, web.json_response({"error": "The in-game roster is unavailable."}, status=503)
                return session, data, None
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        logger.exception("CAD records roster request failed")
        return None, None, web.json_response({"error": "The in-game roster is unavailable."}, status=503)


async def cad_roster(request):
    _, roster, error = await records_roster(request)
    if error is not None:
        return error
    return web.json_response({**roster, "players": [cad_records.without_player_location(player) for player in roster["players"]]}, headers={"Cache-Control": "no-store"})


async def cad_unit_logs(request):
    session, roster, error = await records_roster(request)
    if error is not None:
        return error
    username = request.query.get("username", "").strip().casefold()
    if not username:
        return web.json_response({"error": "Choose a unit."}, status=400, headers={"Cache-Control": "no-store"})
    unit = next((player for player in roster["players"]
                 if player["username"].strip().casefold() == username
                 and (session["department"] == "staff"
                      or player.get("cad_department") == session["department"]
                      or (session["department"] == "cbsa" and player.get("cad_department") == "opp"))), None)
    if not unit:
        return web.json_response({"error": "That unit is no longer active in this department."}, status=404, headers={"Cache-Control": "no-store"})
    try:
        records = await asyncio.to_thread(cad_records.author_history, CAD_DATA_DIR, unit["id"], unit.get("cad_department"))
    except (OSError, sqlite3.Error):
        logger.exception("CAD unit log lookup failed")
        return web.json_response({"error": "Record storage is unavailable."}, status=503, headers={"Cache-Control": "no-store"})
    return web.json_response({"unit": unit["username"], "records": records}, headers={"Cache-Control": "no-store"})


async def cad_staff_logs(request):
    session, _, error = await records_roster(request)
    if error is not None:
        return error
    if session["department"] != "staff":
        return web.json_response({"error": "Staff access is required."}, status=403)
    offset = request.query.get("offset", "0")
    if not offset.isdecimal() or len(offset) > 9:
        return web.json_response({"error": "Invalid log page."}, status=400)
    try:
        records, has_more = await asyncio.to_thread(cad_records.recent_logs, CAD_DATA_DIR, int(offset))
    except (OSError, sqlite3.Error):
        logger.exception("Staff log lookup failed")
        return web.json_response({"error": "Record storage is unavailable."}, status=503)
    return web.json_response({"records": records, "has_more": has_more}, headers={"Cache-Control": "no-store"})


async def cad_headshots(request):
    session, error = department_session(request)
    if error is not None:
        return error
    return await proxy_api(request, "/api/internal/cad/headshots", {"discord_id": session["id"], "department": session["department"]})


async def cad_avatar(request):
    _, roster, error = await records_roster(request)
    if error is not None:
        return error
    player_id = request.match_info["player_id"]
    if not player_id.isdecimal() or not any(player["id"] == player_id for player in roster["players"]):
        return web.json_response({"error": "That player is no longer in game."}, status=404)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as client:
            async with client.get("https://thumbnails.roblox.com/v1/users/avatar", params={
                "userIds": player_id, "size": "420x420", "format": "Png", "isCircular": "false"
            }) as response:
                if response.status != 200:
                    logger.warning("Roblox avatar request returned HTTP %s", response.status)
                    return web.json_response({"error": "Roblox avatar is unavailable."}, status=503)
                result = await response.json(content_type=None)
        items = result.get("data") if isinstance(result, dict) else None
        item = next((entry for entry in items or [] if isinstance(entry, dict)
                     and str(entry.get("targetId")) == player_id and entry.get("state") == "Completed"), None)
        url = item.get("imageUrl") if item else None
        parsed = urlsplit(url) if isinstance(url, str) else None
        if not parsed or parsed.scheme != "https" or not parsed.hostname or not (
            parsed.hostname == "rbxcdn.com" or parsed.hostname.endswith(".rbxcdn.com")
        ):
            return web.json_response({"error": "Roblox avatar is not available yet."}, status=503)
        return web.json_response({"avatar_url": url}, headers={"Cache-Control": "private, max-age=60"})
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        logger.exception("Roblox avatar request failed")
        return web.json_response({"error": "Roblox avatar is unavailable."}, status=503)


async def cad_log_lookup(request):
    session, _, error = await records_roster(request)
    if error is not None:
        return error
    log_id = request.match_info["log_id"].upper()
    if not re.fullmatch(r"[A-Z]{4}[0-9]{7}", log_id):
        return web.json_response({"error": "Enter a complete log ID, such as WRNT0000001."}, status=400)
    try:
        record = await asyncio.to_thread(cad_records.lookup_log, CAD_DATA_DIR, log_id, session["department"])
    except (OSError, sqlite3.Error):
        logger.exception("CAD log lookup failed")
        return web.json_response({"error": "Record storage is unavailable."}, status=503)
    if record is None:
        return web.json_response({"error": "Log not found or not available to this department."}, status=404)
    return web.json_response({"record": record}, headers={"Cache-Control": "no-store"})


async def cad_staff_command(request):
    session, error = department_session(request)
    if error is not None:
        return error
    if session["department"] != "staff":
        return web.json_response({"error": "Staff access is required."}, status=403)
    if request.content_type != "application/json":
        return web.json_response({"error": "Commands must be submitted as JSON."}, status=415)
    try:
        body = await request.json()
    except (ValueError, TypeError):
        return web.json_response({"error": "Invalid command request."}, status=400)
    command = body.get("command") if isinstance(body, dict) else None
    if not isinstance(command, str) or not command.strip() or len(command) > 256:
        return web.json_response({"error": "Enter a command of at most 256 characters."}, status=400)
    return await proxy_api(request, "/api/internal/cad/command", {
        "discord_id": session["id"], "department": "staff", "command": command.strip()
    })


async def cad_ncic(request):
    _, roster, error = await records_roster(request)
    if error is not None:
        return error
    suspect_id = request.match_info["suspect_id"]
    suspect = next((p for p in roster["players"] if p["id"] == suspect_id), None)
    if not suspect:
        return web.json_response({"error": "That player is no longer in game. Refresh the roster."}, status=404)
    try:
        records = await asyncio.to_thread(cad_records.history, CAD_DATA_DIR, suspect_id)
    except (OSError, sqlite3.Error):
        logger.exception("CAD record lookup failed")
        return web.json_response({"error": "Record storage is unavailable."}, status=503)
    records = [{**record, "suspect": cad_records.without_player_location(record["suspect"])} for record in records]
    suspect = cad_records.without_player_location(suspect)
    active = any(record["active"] for record in records)
    stars = suspect["wanted_stars"]
    status = "not_clear" if active or (stars is not None and stars > 0) else ("unknown" if stars is None else "clear")
    return web.json_response({"suspect": suspect, "status": status, "records": records}, headers={"Cache-Control": "no-store"})


async def cad_create_record(request):
    session, roster, error = await records_roster(request)
    if error is not None:
        return error
    if request.content_type != "application/json":
        return web.json_response({"error": "Records must be submitted as JSON."}, status=415)
    try:
        payload = await request.json()
    except (ValueError, UnicodeDecodeError):
        return web.json_response({"error": "Invalid record payload."}, status=400)
    try:
        record, image, content_type = await asyncio.to_thread(
            cad_records.prepare_record, payload, roster["players"], roster["own_id"], session["department"]
        )
        record_id = await asyncio.to_thread(cad_records.save, CAD_DATA_DIR, record, image, content_type)
    except cad_records.RecordError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except (OSError, sqlite3.Error):
        logger.exception("CAD record save failed")
        return web.json_response({"error": "Record storage is unavailable. The record was not saved."}, status=503)
    return web.json_response({"id": record_id}, status=201, headers={"Cache-Control": "no-store"})


async def cad_department_reports(request):
    session, roster, error = await records_roster(request)
    if error is not None:
        return error
    department = session["department"]
    if department not in cad_records.REPORT_TYPES:
        return web.json_response({"error": "Department reports are available to fire and DOT members only."}, status=403)
    if request.method == "POST":
        if request.content_type != "application/json":
            return web.json_response({"error": "Reports must be submitted as JSON."}, status=415)
        try:
            data = await request.json()
        except (ValueError, UnicodeDecodeError):
            return web.json_response({"error": "Invalid report payload."}, status=400)
    try:
        if request.method == "POST":
            report_id = await asyncio.to_thread(cad_records.save_department_report, CAD_DATA_DIR, data, roster["players"], roster["own_id"], department)
            return web.json_response({"id": report_id}, status=201, headers={"Cache-Control": "no-store"})
        reports = await asyncio.to_thread(cad_records.department_reports, CAD_DATA_DIR, department)
        return web.json_response({"reports": reports}, headers={"Cache-Control": "no-store"})
    except cad_records.RecordError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except (OSError, sqlite3.Error):
        logger.exception("CAD department reports storage failed")
        return web.json_response({"error": "Report storage is unavailable."}, status=503)


async def cad_close_record(request):
    _, roster, error = await records_roster(request)
    if error is not None:
        return error
    if request.content_type != "application/json":
        return web.json_response({"error": "Close requests must be submitted as JSON."}, status=415)
    officer = next((p for p in roster["players"] if p["id"] == roster["own_id"]), None)
    if not officer:
        return web.json_response({"error": "The logging officer is no longer in game."}, status=403)
    try:
        closed = await asyncio.to_thread(cad_records.close, CAD_DATA_DIR, request.match_info["record_id"], officer["username"])
    except (OSError, sqlite3.Error):
        logger.exception("CAD record close failed")
        return web.json_response({"error": "Record storage is unavailable."}, status=503)
    if not closed:
        return web.json_response({"error": "This record was not found or is already closed."}, status=404)
    return web.json_response({"closed": True}, headers={"Cache-Control": "no-store"})


async def cad_mugshot(request):
    _, _, error = await records_roster(request)
    if error is not None:
        return error
    try:
        image = await asyncio.to_thread(cad_records.mugshot, CAD_DATA_DIR, request.match_info["record_id"])
    except (OSError, sqlite3.Error):
        logger.exception("CAD mugshot lookup failed")
        return web.json_response({"error": "Record storage is unavailable."}, status=503)
    if image is None:
        return web.json_response({"error": "Mugshot not found."}, status=404)
    return web.Response(body=image[0], content_type=image[1], headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


async def cad_map_calibration(request):
    _, _, error = await records_roster(request)
    if error is not None:
        return error
    if request.method == "POST":
        if request.content_type != "application/json":
            return web.json_response({"error": "Calibration must be submitted as JSON."}, status=415)
        try:
            data = await request.json()
        except (ValueError, UnicodeDecodeError):
            return web.json_response({"error": "Invalid calibration payload."}, status=400)
        if not isinstance(data, dict):
            return web.json_response({"error": "Invalid calibration payload."}, status=400)
    try:
        if request.method == "POST":
            calibration = await asyncio.to_thread(cad_records.save_map_calibration, CAD_DATA_DIR, data.get("points"))
        elif request.method == "DELETE":
            await asyncio.to_thread(cad_records.clear_map_calibration, CAD_DATA_DIR)
            calibration = None
        else:
            calibration = await asyncio.to_thread(cad_records.map_calibration, CAD_DATA_DIR)
    except cad_records.RecordError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except (OSError, sqlite3.Error):
        logger.exception("CAD map calibration storage failed")
        return web.json_response({"error": "Map calibration storage is unavailable."}, status=503)
    return web.json_response({"calibration": calibration}, headers={"Cache-Control": "no-store"})



def error_page(code, title, detail):
    code_labels = {
        403: "ACCESS DENIED",
        404: "ROUTE NOT FOUND",
        500: "SERVICE EXCEPTION",
        503: "SERVICE UNAVAILABLE",
    }
    label = code_labels.get(code, "REQUEST ERROR")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{code} - {title} | OBD CAD</title><style>
:root{{color-scheme:dark;--bg:#0a0a0a;--panel:#111113;--line:#26262a;--text:#f4f4f5;--muted:#a1a1aa}}
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--text);font-family:Poppins,system-ui,sans-serif}}
.card{{width:min(560px,calc(100vw - 32px));padding:40px 36px;border:1px solid var(--line);border-radius:16px;background:var(--panel);text-align:center}}
.code{{font-size:64px;font-weight:600;line-height:1;letter-spacing:-.02em}}
.label{{margin-top:10px;color:var(--muted);font-size:12px;letter-spacing:.08em;text-transform:uppercase}}
h1{{margin:22px 0 8px;font-size:24px;font-weight:600}}p{{margin:0 auto;max-width:420px;color:var(--muted);font-size:14px;line-height:1.6}}
.actions{{display:flex;justify-content:center;gap:10px;margin-top:26px}}
a{{display:inline-flex;align-items:center;height:42px;padding:0 20px;border-radius:999px;background:#2a2a2d;color:var(--text);font-size:14px;font-weight:500;text-decoration:none;transition:background .18s}}a:hover{{background:#3a3a3e}}
</style></head><body><main class="card"><div class="code">{code}</div><div class="label">{label}</div><h1>{title}</h1><p>{detail}</p><div class="actions"><a href="/">Return to CAD</a><a href="javascript:location.reload()">Retry</a></div></main></body></html>"""


async def cad_action(request, path, field):
    session, error = department_session(request)
    if error:
        return error
    try:
        body = await request.json()
    except (ValueError, TypeError):
        return web.json_response({"error": "Invalid request."}, status=400)
    value = str(body.get(field) or "").strip()[:128] if isinstance(body, dict) else ""
    if not value:
        return web.json_response({"error": "Invalid request."}, status=400)
    return await proxy_api(request, path, {"discord_id": session["id"], "department": session["department"], field: value})


async def cad_enroute(request):
    return await cad_action(request, "/api/internal/cad/enroute", "call_number")


async def cad_panic_clear(request):
    return await cad_action(request, "/api/internal/cad/panic-clear", "username")


@web.middleware
async def cad_error_middleware(request, handler):
    try:
        if (request.method == "POST" and (request.path.startswith("/api/cad/records") or request.path in {"/api/cad/map-calibration", "/api/cad/reports", "/api/cad/enroute", "/api/cad/panic/clear", "/api/cad/staff/command"})) or (request.method == "DELETE" and request.path == "/api/cad/map-calibration"):
            origin = request.headers.get("Origin")
            if origin:
                parsed = urlsplit(origin)
                if parsed.scheme not in {"http", "https"} or parsed.netloc.casefold() != request.host.casefold():
                    return web.json_response({"error": "Cross-origin record changes are not allowed."}, status=403)
        response = await handler(request)
        if response.status in {403, 404, 500, 503}:
            return response
        return response
    except web.HTTPException as exception:
        code = exception.status
        if code in {403, 404, 500, 503}:
            if code == 403:
                return web.Response(status=403, text=error_page(403, "Department access denied", "Your identity is not authorized for this department, role, or live service state."), content_type="text/html")
            if code == 404:
                return web.Response(status=404, text=error_page(404, "Dispatch route not found", "The requested CAD system page or route does not exist on this service."), content_type="text/html")
        raise
    except Exception:
        logger.exception("Unhandled CAD request error")
        return web.Response(status=500, text=error_page(500, "Dispatch system exception", "An unexpected service fault occurred. The dispatch log has recorded the event."), content_type="text/html")


def create_app():
    app = web.Application(middlewares=[cad_error_middleware], client_max_size=3 * 1024 * 1024)
    app.router.add_get("/", cad_page)
    app.router.add_get("/cad", cad_page)
    app.router.add_get("/health", cad_health)
    app.router.add_get("/api/cad/config", cad_config)
    app.router.add_get("/Ontario Border Dispatch Logo.jpg", cad_logo)
    app.router.add_get("/Ontario Border Dispatch Logo Circle.png", cad_tab_icon)
    app.router.add_get("/KryptonPeak Logo.png", cad_kp_logo)
    app.router.add_get("/assets/cad/emojis/72024-discord.gif", cad_discord_logo)
    app.router.add_get("/assets/cad/emojis/{name}", cad_emoji)
    app.router.add_get("/assets/cad/map.png", cad_map_image)
    app.router.add_get("/assets/cad/navigation/{name}", cad_navigation_asset)
    app.router.add_get("/assets/cad/{department}.png", cad_logo)
    app.router.add_get("/api/cad/backgrounds", cad_backgrounds)
    app.router.add_get("/assets/cad/backgrounds/{name}", cad_background_image)
    app.router.add_get("/auth/discord", cad_login)
    app.router.add_get("/auth/discord/callback", cad_callback)
    app.router.add_get("/auth/logout", cad_logout)
    app.router.add_get("/api/cad/departments", cad_departments)
    app.router.add_post("/api/cad/department", cad_select_department)
    app.router.add_get("/api/cad/live", cad_live)
    app.router.add_post("/api/cad/enroute", cad_enroute)
    app.router.add_post("/api/cad/panic/clear", cad_panic_clear)
    app.router.add_get("/api/cad/unit-profile", cad_unit_profile)
    app.router.add_get("/api/cad/unit-logs", cad_unit_logs)
    app.router.add_get("/api/cad/staff/logs", cad_staff_logs)
    app.router.add_post("/api/cad/staff/command", cad_staff_command)
    app.router.add_get("/api/cad/headshots", cad_headshots)
    app.router.add_get("/api/cad/avatar/{player_id}", cad_avatar)
    app.router.add_get("/api/cad/logs/{log_id}", cad_log_lookup)
    app.router.add_get("/api/cad/roster", cad_roster)
    app.router.add_get("/api/cad/ncic/{suspect_id}", cad_ncic)
    app.router.add_post("/api/cad/records", cad_create_record)
    app.router.add_get("/api/cad/reports", cad_department_reports)
    app.router.add_post("/api/cad/reports", cad_department_reports)
    app.router.add_post("/api/cad/records/{record_id}/close", cad_close_record)
    app.router.add_get("/api/cad/records/{record_id}/mugshot", cad_mugshot)
    app.router.add_get("/api/cad/map-calibration", cad_map_calibration)
    app.router.add_post("/api/cad/map-calibration", cad_map_calibration)
    app.router.add_delete("/api/cad/map-calibration", cad_map_calibration)
    return app


if __name__ == "__main__":
    print(f"CAD website listening on port {PORT}")
    web.run_app(create_app(), host="0.0.0.0", port=PORT)
