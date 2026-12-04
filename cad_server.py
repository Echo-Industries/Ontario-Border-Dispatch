import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode, quote_plus

import aiohttp
from aiohttp import web
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
CAD_PATH = BASE_DIR / "cad.html"
LOGO_PATH = BASE_DIR / "Ontario Border Dispatch Logo.jpg"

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

DISCORD_INVITE_URL = os.getenv("CAD_DISCORD_INVITE_URL", "").strip()
LOGO_PATHS = {
    "dispatch": BASE_DIR / os.getenv("CAD_DISPATCH_LOGO", "Ontario Border Dispatch Logo.jpg"),
    "cbsa": BASE_DIR / os.getenv("CAD_CBSA_LOGO", "Canada Border Services Agency.png"),
    "opp": BASE_DIR / os.getenv("CAD_OPP_LOGO", "Ontario Provincial Patrol.png"),
    "fire": BASE_DIR / os.getenv("CAD_FIRE_LOGO", "Ontario Border Fire Service.png"),
    "dot": BASE_DIR / os.getenv("CAD_DOT_LOGO", "Ontario Border Department of Transportation.png"),
}
DEPARTMENTS = {
    "cbsa": {"label": "Canada Border Services Agency", "role_id": os.getenv("CAD_CBSA_ROLE_ID", os.getenv("CAD_POLICE_ROLE_ID", ""))},
    "opp": {"label": "Ontario Provincial Patrol", "role_id": os.getenv("CAD_OPP_ROLE_ID", os.getenv("CAD_POLICE_ROLE_ID", ""))},
    "fire": {"label": "Ontario Border Fire Service", "role_id": os.getenv("CAD_FIRE_ROLE_ID", "")},
    "dot": {"label": "Ontario Border Department of Transportation", "role_id": os.getenv("CAD_DOT_ROLE_ID", "")},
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


async def cad_logo(request):
    department = request.match_info.get("department", "dispatch")
    logo_path = LOGO_PATHS.get(department, LOGO_PATHS["dispatch"])
    if not logo_path.exists():
        logo_path = LOGO_PATHS["dispatch"]
    return web.FileResponse(logo_path)


async def cad_login(request):
    department = request.query.get("department", "").casefold()
    config = DEPARTMENTS.get(department)
    required = (CLIENT_ID, CLIENT_SECRET, REDIRECT_URI, GUILD_ID, BOT_TOKEN, SESSION_SECRET, API_KEY)
    if not config or not all(required) or len(SESSION_SECRET) < 32 or not config["role_id"].isdecimal():
        return web.HTTPFound("/?error=CAD+sign-in+is+not+configured+for+this+department.")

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
    response.set_cookie("cad_department", department, max_age=600, httponly=True, secure=COOKIE_SECURE, samesite="Lax", path="/")
    return response


async def cad_callback(request):
    if request.query.get("error"):
        return web.HTTPFound("/?error=Discord+sign-in+was+cancelled.")
    state = request.query.get("state", "")
    saved_state = request.cookies.get("cad_oauth_state", "")
    department = request.cookies.get("cad_department", "")
    code = request.query.get("code")
    if not state or not saved_state or not hmac.compare_digest(state, saved_state) or not code or department not in DEPARTMENTS:
        return web.HTTPFound("/?error=Sign-in+expired+or+could+not+be+verified.+Please+try+again.")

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
                    return web.HTTPFound("/?error=Discord+sign-in+could+not+be+completed.")
                token = await response.json(content_type=None)
            async with session.get("https://discord.com/api/v10/users/@me", headers={"Authorization": f"Bearer {token['access_token']}"}) as response:
                if response.status != 200:
                    return web.HTTPFound("/?error=Discord+identity+could+not+be+verified.")
                user = await response.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, KeyError):
        return web.HTTPFound("/?error=Discord+sign-in+could+not+be+completed.")

    discord_id = str(user.get("id") or "")
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                f"{API_URL}/api/internal/cad/authorize",
                headers={"X-CAD-API-Key": API_KEY},
                json={"discord_id": discord_id, "department": department},
            ) as response:
                authorized = await response.json(content_type=None)
                if response.status != 200:
                    message = authorized.get("error", "CAD authorization failed.") if isinstance(authorized, dict) else "CAD authorization failed."
                    return web.HTTPFound("/?error=" + quote_plus(message))
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return web.HTTPFound("/?error=CAD+authorization+service+is+unavailable.")

    avatar_hash = user.get("avatar")
    payload = {
        "id": discord_id,
        "name": user.get("global_name") or user.get("username") or "Discord user",
        "avatar": f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar_hash}.png" if avatar_hash else None,
        "department": department,
        "exp": int(time.time()) + SESSION_TTL,
    }
    response = web.HTTPFound("/")
    set_session(response, payload)
    response.del_cookie("cad_oauth_state", path="/")
    response.del_cookie("cad_department", path="/")
    return response


async def cad_logout(request):
    response = web.HTTPFound("/")
    response.del_cookie("cad_session", path="/")
    return response


async def proxy_api(request, path, payload=None):
    session = session_payload(request)
    if not session or not session.get("id"):
        return web.json_response({"error": "Sign in with Discord to access the CAD."}, status=401)
    body = payload or {"discord_id": session["id"], "department": session["department"]}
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
    session = session_payload(request)
    if not session:
        return web.json_response({"error": "Sign in with Discord to access the CAD."}, status=401)
    timeout = aiohttp.ClientTimeout(total=10)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as client:
            async with client.post(
                f"{API_URL}/api/internal/cad/live",
                headers={"X-CAD-API-Key": API_KEY},
                json={"discord_id": session["id"], "department": session["department"]},
            ) as response:
                data = await response.json(content_type=None)
                if isinstance(data, dict):
                    data["user"] = {"name": session.get("name"), "avatar": session.get("avatar")}
                return web.json_response(data, status=response.status, headers={"Cache-Control": "no-store"})
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return web.json_response({"error": "The live CAD API is unavailable."}, status=503)


async def cad_unit_profile(request):
    session = session_payload(request)
    if not session:
        return web.json_response({"error": "Sign in with Discord to access the CAD."}, status=401)
    return await proxy_api(request, "/api/internal/cad/unit-profile", {"discord_id": session["id"], "department": session["department"], "username": request.query.get("username", "")})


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
:root{{color-scheme:dark;--bg:#090d10;--panel:#11181b;--line:#2c393f;--text:#edf2f3;--muted:#91a0a5;--cyan:#83bac5;--amber:#e7b65d}}
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:grid;place-items:center;overflow:hidden;background:radial-gradient(circle at 50% 25%,rgba(94,139,145,.14),transparent 30rem),linear-gradient(rgba(255,255,255,.018) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.018) 1px,transparent 1px),var(--bg);background-size:auto,28px 28px,28px 28px,auto;color:var(--text);font-family:"Arial Narrow","Roboto Condensed",sans-serif}}
body:before{{content:"";position:fixed;inset:-30%;background:conic-gradient(from 180deg at 50% 50%,transparent,rgba(126,185,195,.035),transparent 18%);animation:radar 12s linear infinite;pointer-events:none}}
.card{{position:relative;width:min(760px,calc(100vw - 32px));overflow:hidden;border:1px solid var(--line);border-radius:16px;background:rgba(17,24,27,.96);box-shadow:0 24px 80px rgba(0,0,0,.48);animation:arrive .7s cubic-bezier(.2,.75,.2,1)}}
.card:before{{content:"";position:absolute;left:0;right:0;top:0;height:2px;background:linear-gradient(90deg,var(--amber),var(--cyan),transparent);animation:sweep 3.5s ease-in-out infinite}}
.header{{display:flex;justify-content:space-between;align-items:center;height:52px;padding:0 18px;border-bottom:1px solid var(--line);color:var(--muted);font:10px monospace;letter-spacing:.12em}}
.status{{display:flex;align-items:center;gap:8px}}.status i{{width:7px;height:7px;border-radius:50%;background:var(--amber);box-shadow:0 0 14px var(--amber);animation:pulse 1.8s ease-in-out infinite}}
.content{{display:grid;grid-template-columns:180px 1fr;gap:28px;padding:38px}}.code{{font-size:112px;line-height:.8;font-weight:700;color:transparent;-webkit-text-stroke:1px rgba(164,195,202,.52);letter-spacing:-.06em;animation:codeIn .9s .1s both}}
h1{{margin:7px 0 10px;font-size:34px;letter-spacing:.02em;text-transform:uppercase}}p{{max-width:520px;margin:0;color:var(--muted);font:13px/1.7 monospace}}
.actions{{display:flex;gap:8px;margin-top:22px}}a{{display:inline-flex;align-items:center;height:38px;padding:0 14px;border:1px solid var(--line);border-radius:8px;background:#171f22;color:var(--text);font:11px monospace;text-decoration:none;transition:.18s}}a:first-child{{border-color:#4a686f;background:#1a292d}}a:hover{{transform:translateY(-2px);border-color:#6d9299}}
@keyframes radar{{to{{transform:rotate(360deg)}}}}@keyframes pulse{{50%{{opacity:.35;transform:scale(.75)}}}}@keyframes sweep{{0%,100%{{transform:translateX(-75%)}}50%{{transform:translateX(75%)}}}}@keyframes arrive{{from{{opacity:0;transform:translateY(18px) scale(.98)}}to{{opacity:1;transform:none}}}}@keyframes codeIn{{from{{opacity:0;transform:translateX(-20px)}}to{{opacity:1;transform:none}}}}
@media(max-width:620px){{.content{{grid-template-columns:1fr;padding:28px 22px}}.code{{font-size:76px}}h1{{font-size:27px}}}}
@media(prefers-reduced-motion:reduce){{*{{animation-duration:.01ms!important}}}}
</style></head><body><main class="card"><div class="header"><span>ONTARIO BORDER DISPATCH / CAD</span><span class="status"><i></i>{label}</span></div><div class="content"><div class="code">{code}</div><div><h1>{title}</h1><p>{detail}</p><div class="actions"><a href="/">Return to CAD</a><a href="javascript:location.reload()">Retry system</a></div></div></div></main></body></html>"""


@web.middleware
async def cad_error_middleware(request, handler):
    try:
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
        return web.Response(status=500, text=error_page(500, "Dispatch system exception", "An unexpected service fault occurred. The dispatch log has recorded the event."), content_type="text/html")


def create_app():
    app = web.Application(middlewares=[cad_error_middleware])
    app.router.add_get("/", cad_page)
    app.router.add_get("/cad", cad_page)
    app.router.add_get("/health", cad_health)
    app.router.add_get("/api/cad/config", cad_config)
    app.router.add_get("/Ontario Border Dispatch Logo.jpg", cad_logo)
    app.router.add_get("/assets/cad/{department}.png", cad_logo)
    app.router.add_get("/auth/discord", cad_login)
    app.router.add_get("/auth/discord/callback", cad_callback)
    app.router.add_get("/auth/logout", cad_logout)
    app.router.add_get("/api/cad/live", cad_live)
    app.router.add_get("/api/cad/unit-profile", cad_unit_profile)
    return app


if __name__ == "__main__":
    print(f"CAD website listening on port {PORT}")
    web.run_app(create_app(), host="0.0.0.0", port=PORT)
