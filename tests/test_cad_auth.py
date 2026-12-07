import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import cad_server
import bot


class FakeResponse:
    def __init__(self, status, data):
        self.status = status
        self.data = data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def json(self, **kwargs):
        return self.data


class FakeSession:
    def __init__(self, responses):
        self.responses = responses

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    def post(self, url, **kwargs):
        return self.responses.pop(0)

    def get(self, url, **kwargs):
        return self.responses.pop(0)


class DepartmentSession(FakeSession):
    def __init__(self, decisions):
        super().__init__([])
        self.decisions = decisions

    def post(self, url, **kwargs):
        status, data = self.decisions[kwargs["json"]["department"]]
        return FakeResponse(status, data)


def json_request(body):
    async def read():
        return body

    return SimpleNamespace(json=read)


class CadAuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_staff_requires_staff_role_and_sheriff_team_for_selection_and_requests(self):
        players = [{"Player": "Member:1", "Team": "Sheriff"}]
        payload = {"discord_id": "42", "department": "staff"}
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value=payload))
        with patch.multiple(bot, CAD_API_KEY="key", CAD_DEPARTMENTS={"staff": {"role_id": "9", "label": "Staff"}}), \
             patch.object(bot, "cad_guild_roles", new=AsyncMock(return_value={"9"})) as roles, \
             patch.object(bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=(players, []))), \
             patch.object(bot, "resolve_linked_player", new=AsyncMock(return_value=players[0])):
            self.assertEqual((await bot.cad_internal_authorize(request)).status, 200)
            self.assertIsNone((await bot.cad_internal_authorize_detailed(payload))[1])
            roles.return_value = set()
            self.assertEqual((await bot.cad_internal_authorize(request)).status, 403)
            self.assertEqual((await bot.cad_internal_authorize_detailed(payload))[1].status, 403)
            roles.return_value = {"9"}
            players[0]["Team"] = "Police"
            self.assertEqual((await bot.cad_internal_authorize(request)).status, 403)
            self.assertEqual((await bot.cad_internal_authorize_detailed(payload))[1].status, 403)

    async def test_command_denied_without_staff_authorization(self):
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={
            "discord_id": "42", "department": "staff", "command": ":kick Player"
        }))
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(None, bot.cad_json_error("Missing role", 403)))
        ) as authorize, patch.object(bot.aiohttp, "ClientSession") as client:
            response = await bot.cad_internal_command(request)
        self.assertEqual(response.status, 403)
        authorize.assert_awaited_once_with({"discord_id": "42", "department": "staff", "command": ":kick Player"}, force_roles=True)
        client.assert_not_called()

    async def test_staff_command_submission_and_rejection_are_reported(self):
        payload = {"discord_id": "42", "department": "staff", "command": ":pm Player hello"}
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value=payload))
        auth = (("staff", {}, [], []), None)
        with patch.multiple(bot, CAD_API_KEY="key", ERLC_SERVER_KEY="server-key"), \
             patch.object(bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=auth)), \
             patch.object(bot.aiohttp, "ClientSession", side_effect=lambda **kwargs: FakeSession([FakeResponse(200, {})])):
            self.assertEqual((await bot.cad_internal_command(request)).status, 200)
        with patch.multiple(bot, CAD_API_KEY="key", ERLC_SERVER_KEY="server-key"), \
             patch.object(bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=auth)), \
             patch.object(bot.aiohttp, "ClientSession", side_effect=lambda **kwargs: FakeSession([FakeResponse(429, {})])):
            self.assertEqual((await bot.cad_internal_command(request)).status, 502)
        payload["command"] = ":kick Player\n:ban Player"
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=auth)
        ), patch.object(bot.aiohttp, "ClientSession") as client:
            self.assertEqual((await bot.cad_internal_command(request)).status, 400)
            client.assert_not_called()

    async def test_fire_and_dot_chooser_use_api_configuration_not_website_role_settings(self):
        upstream = web.Application()
        upstream.router.add_post("/api/internal/cad/authorize", bot.cad_internal_authorize)
        server = TestServer(upstream)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        website_departments = {
            "fire": {"role_id": "", "label": "Fire"},
            "dot": {"role_id": "", "label": "DOT"},
        }
        bot_departments = {
            "fire": {"role_id": "3", "label": "Fire"},
            "dot": {"role_id": "4", "label": "DOT"},
        }
        with patch.multiple(cad_server, API_URL=str(server.make_url("")).rstrip("/"), API_KEY="key"), patch.object(
            cad_server, "DEPARTMENTS", website_departments
        ), patch.object(cad_server, "session_payload", return_value={"id": "42", "exp": time.time() + 300}), patch.multiple(
            bot, CAD_API_KEY="key", CAD_DEPARTMENTS=bot_departments
        ), patch.dict(bot._links, {"42": "Member"}), patch.object(bot, "cad_guild_roles", new=AsyncMock(return_value={"3", "4"})) as roles, patch.object(
            bot, "cad_fetch_live_snapshot", new=AsyncMock()
        ) as snapshot:
            for department, team in (("fire", "Fire & Rescue"), ("dot", "Department of Transportation")):
                player = {"Player": "Member:1", "Team": team}
                snapshot.return_value = ([player], [])
                response = await cad_server.cad_departments(SimpleNamespace())
                self.assertEqual(json.loads(response.text)["departments"], [department])
                with patch.object(cad_server, "set_session"):
                    selected = await cad_server.cad_select_department(json_request({"department": department}))
                self.assertEqual(selected.status, 200)
                roles.return_value = set()
                response = await cad_server.cad_departments(SimpleNamespace())
                self.assertEqual(json.loads(response.text)["departments"], [])
                denied = await cad_server.cad_select_department(json_request({"department": department}))
                self.assertEqual(denied.status, 403)
                roles.return_value = {"3", "4"}

    async def test_unconfigured_department_is_reported_without_hiding_other_choices(self):
        departments = {"fire": {"role_id": "", "label": "Fire"}, "dot": {"role_id": "", "label": "DOT"}}
        decisions = {"fire": (503, {"code": "department_unconfigured", "error": "Fire CAD role is not configured."}),
                     "dot": (200, {"authorized": True})}
        with patch.object(cad_server, "DEPARTMENTS", departments), patch.object(
            cad_server, "session_payload", return_value={"id": "42"}
        ), patch.object(cad_server.aiohttp, "ClientSession", side_effect=lambda **kwargs: DepartmentSession(decisions)):
            response = await cad_server.cad_departments(SimpleNamespace())
        self.assertEqual(response.status, 200)
        data = json.loads(response.text)
        self.assertEqual(data["departments"], ["dot"])
        self.assertEqual(data["unconfigured"], ["fire"])

    async def test_sign_in_discord_logo_is_served(self):
        async with TestClient(TestServer(cad_server.create_app())) as client:
            page = await client.get("/cad")
            self.assertIn('src="/assets/cad/emojis/72024-discord.gif"', await page.text())
            image = await client.get("/assets/cad/emojis/72024-discord.gif")
            self.assertEqual(image.status, 200)
            self.assertEqual(image.content_type, "image/gif")
            self.assertTrue((await image.read()).startswith(b"GIF89a"))

    async def test_map_image_route_serves_png(self):
        async with TestClient(TestServer(cad_server.create_app())) as client:
            response = await client.get("/assets/cad/map.png")
            self.assertEqual(response.status, 200)
            self.assertEqual(response.content_type, "image/png")
            self.assertTrue((await response.content.read(8)).startswith(b"\x89PNG\r\n\x1a\n"))

    async def test_navigation_assets_are_served_from_the_cad_service(self):
        async with TestClient(TestServer(cad_server.create_app())) as client:
            script = await client.get("/assets/cad/navigation/navigation.js")
            self.assertEqual(script.status, 200)
            self.assertIn("createGraph", await script.text())
            roads = await client.get("/assets/cad/navigation/roads-summer.json")
            self.assertEqual(roads.status, 200)
            self.assertEqual((await roads.json())["attribution"]["by"], "ER:LC Tools")
            self.assertEqual((await client.get("/assets/cad/navigation/other.json")).status, 404)

    async def test_sign_in_stores_identity_without_a_department(self):
        settings = {
            "CLIENT_ID": "client",
            "CLIENT_SECRET": "secret",
            "REDIRECT_URI": "https://cad.example/auth/discord/callback",
            "GUILD_ID": "guild",
            "BOT_TOKEN": "token",
            "SESSION_SECRET": "x" * 32,
            "API_KEY": "key",
        }
        with patch.multiple(cad_server, **settings):
            login = await cad_server.cad_login(SimpleNamespace(query={}))
            state = parse_qs(urlsplit(login.location).query)["state"][0]
            self.assertNotIn("department", urlsplit(login.location).query)
            request = SimpleNamespace(query={"state": state, "code": "code"}, cookies={"cad_oauth_state": state})
            responses = [FakeResponse(200, {"access_token": "access"}), FakeResponse(200, {"id": "42", "username": "Dispatcher"})]
            with patch.object(cad_server.aiohttp, "ClientSession", side_effect=lambda **kwargs: FakeSession(responses)):
                callback = await cad_server.cad_callback(request)
            self.assertEqual(callback.location, "/cad")
            self.assertNotIn("cad_department", callback.cookies)
            cookie = callback.cookies["cad_session"]
            self.assertTrue(cookie["httponly"])
            payload = cad_server.session_payload(SimpleNamespace(cookies={"cad_session": cookie.value}))
            self.assertEqual(payload["id"], "42")
            self.assertNotIn("department", payload)

    async def test_invalid_state_returns_to_cad_with_error(self):
        invalid = await cad_server.cad_callback(SimpleNamespace(query={"state": "wrong", "code": "code"}, cookies={"cad_oauth_state": "saved"}))
        self.assertEqual(urlsplit(invalid.location).path, "/cad")
        self.assertIn("expired", parse_qs(urlsplit(invalid.location).query)["error"][0])

    async def test_department_list_includes_only_authorized_departments(self):
        departments = {
            "cbsa": {"role_id": "1", "label": "CBSA"},
            "opp": {"role_id": "2", "label": "OPP"},
            "fire": {"role_id": "3", "label": "Fire"},
            "dot": {"role_id": "4", "label": "DOT"},
        }
        decisions = {
            "cbsa": (200, {"authorized": True}),
            "opp": (403, {"error": "Missing department role."}),
            "fire": (200, {"authorized": True}),
            "dot": (403, {"error": "Missing department role."}),
        }
        with patch.multiple(cad_server, SESSION_SECRET="x" * 32, API_KEY="key"), patch.object(cad_server, "DEPARTMENTS", departments), patch.object(
            cad_server, "session_payload", return_value={"id": "42"}
        ), patch.object(cad_server.aiohttp, "ClientSession", side_effect=lambda **kwargs: DepartmentSession(decisions)):
            response = await cad_server.cad_departments(SimpleNamespace())
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.text)["departments"], ["cbsa", "fire"])

            decisions["fire"] = (500, {"error": "boom"})
            unavailable = await cad_server.cad_departments(SimpleNamespace())
            self.assertEqual(unavailable.status, 503)

    async def test_selecting_a_department_requires_authorization(self):
        departments = {"cbsa": {"role_id": "1", "label": "CBSA"}, "opp": {"role_id": "2", "label": "OPP"}}
        decisions = {"cbsa": (403, {"error": "Missing department role."}), "opp": (200, {"authorized": True})}
        secret = "x" * 32
        with patch.multiple(cad_server, SESSION_SECRET=secret, API_KEY="key"), patch.object(cad_server, "DEPARTMENTS", departments), patch.object(
            cad_server.aiohttp, "ClientSession", side_effect=lambda **kwargs: DepartmentSession(decisions)
        ):
            with patch.object(cad_server, "session_payload", side_effect=lambda request: {"id": "42", "exp": int(time.time()) + 300}):
                denied = await cad_server.cad_select_department(json_request({"department": "cbsa"}))
                accepted = await cad_server.cad_select_department(json_request({"department": "opp"}))
                invalid = await cad_server.cad_select_department(json_request({"department": "unknown"}))
            self.assertEqual(denied.status, 403)
            self.assertEqual(json.loads(denied.text)["error"], "Missing department role.")
            self.assertNotIn("cad_session", denied.cookies)
            self.assertEqual(invalid.status, 400)
            self.assertEqual(accepted.status, 200)
            payload = cad_server.session_payload(SimpleNamespace(cookies={"cad_session": accepted.cookies["cad_session"].value}))
            self.assertEqual(payload["department"], "opp")

    async def test_live_feed_requires_a_selected_department(self):
        with patch.multiple(cad_server, SESSION_SECRET="x" * 32), patch.object(cad_server, "session_payload", return_value={"id": "42"}):
            response = await cad_server.cad_live(SimpleNamespace())
        self.assertEqual(response.status, 409)
        self.assertTrue(json.loads(response.text)["choose_department"])

    async def test_upstream_bad_credentials_are_not_treated_as_user_logout(self):
        with patch.object(cad_server, "session_payload", return_value={"id": "42", "department": "cbsa"}), patch.object(
            cad_server.aiohttp, "ClientSession", side_effect=lambda **kwargs: FakeSession([FakeResponse(401, {"error": "Invalid CAD service credentials."})])
        ):
            response = await cad_server.cad_live(SimpleNamespace())
        self.assertEqual(response.status, 503)
        self.assertIn(b"service credentials", response.body)

    async def test_background_listing_and_images_allow_only_photo_files(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            for name in ("b.png", "a photo.jpg", "notes.txt", ".gitkeep"):
                (base / name).write_bytes(b"x")
            with patch.object(cad_server, "BACKGROUND_DIR", base):
                listing = await cad_server.cad_backgrounds(SimpleNamespace())
                self.assertEqual(json.loads(listing.text)["images"], ["/assets/cad/backgrounds/a%20photo.jpg", "/assets/cad/backgrounds/b.png"])
                image = await cad_server.cad_background_image(SimpleNamespace(match_info={"name": "b.png"}))
                self.assertIsInstance(image, web.FileResponse)
                for name in ("notes.txt", ".gitkeep", "../cad.html"):
                    with self.subTest(name=name), self.assertRaises(web.HTTPNotFound):
                        await cad_server.cad_background_image(SimpleNamespace(match_info={"name": name}))
