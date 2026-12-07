import asyncio
import base64
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

import bot
import cad_records
import cad_server


def player(player_id, username, **values):
    return {
        "id": player_id, "username": username, "team": "Police", "callsign": "",
        "wanted_stars": 0, "postal": "123", "street": "Main", "building": "",
        "vehicles": [], "officer": True, "cad_department": "cbsa", **values,
    }


class CadRecordsTests(unittest.IsolatedAsyncioTestCase):
    async def test_ncic_and_roster_do_not_expose_live_or_recorded_player_positions(self):
        self.players[1].update(x=123, z=456, postal="111", street="Secret", building="77")
        record = cad_records.prepare_record({"type": "warrant", "suspect_id": "2", "reason": "Wanted", "risk": "low"}, self.players, "1", "cbsa")[0]
        self.assertTrue({"x", "z", "postal", "street", "building"}.isdisjoint(record["suspect"]))
        record["suspect"] = dict(self.players[1])  # A record saved before location snapshots were removed.
        cad_records.save(self.folder.name, record, None, None)
        roster = await (await self.client.get("/api/cad/roster")).json()
        result = await (await self.client.get("/api/cad/ncic/2")).json()
        for suspect in (roster["players"][1], result["suspect"], result["records"][0]["suspect"]):
            self.assertTrue({"x", "z", "postal", "street", "building"}.isdisjoint(suspect))

    async def test_log_lookup_by_id_respects_report_department_and_allows_offline_suspects(self):
        record = cad_records.prepare_record({"type": "warrant", "suspect_id": "2", "reason": "Wanted", "risk": "low"}, self.players, "1", "cbsa")[0]
        cad_records.save(self.folder.name, record, None, None)
        cad_records.save_department_report(self.folder.name, {"type": "fire", "location": "Main", "details": "Response"}, self.players, "1", "fire")
        self.roster["players"] = [self.players[0]]
        result = await self.client.get("/api/cad/logs/wrnt0000001")
        self.assertEqual((await result.json())["record"]["suspect"]["username"], "Suspect")
        self.assertEqual((await self.client.get("/api/cad/logs/FIRE0000001")).status, 404)
        self.assertEqual((await self.client.get("/api/cad/logs/invalid")).status, 400)
        for department, status in (("fire", 200), ("dot", 404), ("staff", 200)):
            with patch.object(cad_server, "records_roster", new=AsyncMock(
                return_value=({"id": "discord", "department": department}, self.roster, None)
            )):
                self.assertEqual((await self.client.get("/api/cad/logs/FIRE0000001")).status, status)
        with patch.object(cad_server, "records_roster", new=AsyncMock(
            return_value=(None, None, web.json_response({"error": "Unauthorized"}, status=403))
        )):
            self.assertEqual((await self.client.get("/api/cad/logs/WRNT0000001")).status, 403)

    async def test_avatar_only_returns_completed_roblox_cdn_images_for_active_players(self):
        class FakeResponse:
            status = 200
            def __init__(self, data): self.data = data
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def json(self, **kwargs): return self.data

        class FakeClient:
            def __init__(self, data): self.data = data
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            def get(self, url, **kwargs): return FakeResponse(self.data)

        request = SimpleNamespace(match_info={"player_id": "2"})
        image = {"targetId": 2, "state": "Completed", "imageUrl": "https://tr.rbxcdn.com/avatar.png"}
        with patch.object(cad_server.aiohttp, "ClientSession", side_effect=lambda **kwargs: FakeClient({"data": [image]})):
            result = await cad_server.cad_avatar(request)
            self.assertEqual(json.loads(result.text)["avatar_url"], image["imageUrl"])
            image["imageUrl"] = "https://example.com/avatar.png"
            self.assertEqual((await cad_server.cad_avatar(request)).status, 503)
            image["state"] = "Pending"
            self.assertEqual((await cad_server.cad_avatar(request)).status, 503)
            request.match_info["player_id"] = "99"
            self.assertEqual((await cad_server.cad_avatar(request)).status, 404)

    async def test_staff_logs_include_records_and_reports_but_are_staff_only(self):
        record = cad_records.prepare_record({"type": "warrant", "suspect_id": "2", "reason": "Wanted", "risk": "low"}, self.players, "1", "cbsa")[0]
        cad_records.save(self.folder.name, record, None, None)
        cad_records.save_department_report(self.folder.name, {"type": "fire", "location": "Main", "details": "Response"}, self.players, "1", "fire")
        self.assertEqual((await self.client.get("/api/cad/staff/logs")).status, 403)
        with patch.object(cad_server, "records_roster", new=AsyncMock(
            return_value=({"id": "discord", "department": "staff"}, self.roster, None)
        )):
            response = await self.client.get("/api/cad/staff/logs")
            self.assertEqual({item["type"] for item in (await response.json())["records"]}, {"warrant", "fire"})

    async def test_staff_logs_paginate_across_record_and_report_types(self):
        record = cad_records.prepare_record({"type": "warrant", "suspect_id": "2", "reason": "Wanted", "risk": "low"}, self.players, "1", "cbsa")[0]
        cad_records.save(self.folder.name, record, None, None)
        with cad_records.connect(self.folder.name) as db:
            data = {"type": "fire", "created_at": "2020-01-01", "officer": {"username": "Officer"}}
            db.executemany("INSERT INTO department_reports(id,department,created_at,data) VALUES (?,?,?,?)", [
                (f"FIRE{i:07}", "fire", data["created_at"], json.dumps({**data, "id": f"FIRE{i:07}"})) for i in range(101)
            ])
        with patch.object(cad_server, "records_roster", new=AsyncMock(
            return_value=({"id": "discord", "department": "staff"}, self.roster, None)
        )):
            first = await (await self.client.get("/api/cad/staff/logs")).json()
            second = await (await self.client.get("/api/cad/staff/logs?offset=100")).json()
            self.assertEqual(len(first["records"]), 100)
            self.assertTrue(first["has_more"])
            self.assertEqual(len(second["records"]), 2)
            self.assertFalse(second["has_more"])
            self.assertEqual(len({record["id"] for record in first["records"] + second["records"]}), 102)
            self.assertEqual((await self.client.get("/api/cad/staff/logs?offset=-1")).status, 400)

    def test_logs_cannot_target_department_members(self):
        players = [player("1", "Officer"), player("3", "Backup"), player("2", "Civ", team="Civilian", officer=False, cad_department=None)]
        with self.assertRaisesRegex(cad_records.RecordError, "civilians"):
            cad_records.prepare_record({"type": "warrant", "suspect_id": "3", "reason": "x", "risk": "low"}, players, "1", "cbsa")
        record = cad_records.prepare_record({"type": "warrant", "suspect_id": "2", "reason": "x", "risk": "low"}, players, "1", "cbsa")[0]
        self.assertEqual(record["suspect_id"], "2")

    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = patch.object(cad_server, "CAD_DATA_DIR", Path(self.folder.name))
        self.path.start()
        self.addCleanup(self.path.stop)
        self.players = [
            player("1", "Officer", callsign="1A"),
            player("2", "Suspect", team="Civilian", officer=False, cad_department=None,
                   vehicles=[{"name": "Car", "plate": "ABC", "color": "Red", "texture": ""}]),
            player("3", "Backup"),
        ]
        self.roster = {"players": self.players, "own_id": "1"}
        self.auth = patch.object(cad_server, "records_roster", new=AsyncMock(
            return_value=({"id": "discord", "department": "cbsa"}, self.roster, None)
        ))
        self.auth.start()
        self.addCleanup(self.auth.stop)
        self.client = TestClient(TestServer(cad_server.create_app()))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_records_persist_ids_lookup_categories_status_and_mugshot(self):
        image = io.BytesIO()
        Image.new("RGB", (4, 4), "red").save(image, format="PNG")
        arrest = {"type": "arrest", "suspect_id": "2", "charges": "Theft", "secondary_id": "3",
                  "mugshot": base64.b64encode(image.getvalue()).decode(), "officer": "spoof"}
        response = await self.client.post("/api/cad/records", json=arrest)
        self.assertEqual(response.status, 201)
        self.assertEqual((await response.json())["id"], "ARST0000001")
        citation = {"type": "citation", "suspect_id": "2", "reason": "Speeding",
                    "location": "Main Street", "vehicle": "Car", "plate": "ABC", "vehicle_confirmed": True}
        bolo = {"type": "bolo", "suspect_id": "2", "reason": "Armed", "risk": "high",
                "vehicle": "Car", "plate": "ABC", "vehicle_confirmed": True}
        warrant = {"type": "warrant", "suspect_id": "2", "reason": "Wanted", "risk": "medium"}
        for payload, expected in ((citation, "CITN0000001"), (bolo, "BOLO0000001"), (warrant, "WRNT0000001")):
            response = await self.client.post("/api/cad/records", json=payload)
            self.assertEqual(response.status, 201)
            self.assertEqual((await response.json())["id"], expected)

        response = await self.client.get("/api/cad/ncic/2")
        result = await response.json()
        self.assertEqual(result["status"], "not_clear")
        self.assertEqual({record["type"] for record in result["records"]}, {"arrest", "citation", "bolo", "warrant"})
        saved = next(record for record in result["records"] if record["type"] == "arrest")
        self.assertEqual(saved["officer"]["username"], "Officer")
        self.assertEqual(saved["secondary_officer"]["username"], "Backup")
        self.assertEqual(saved["suspect"]["vehicles"][0]["plate"], "ABC")
        self.assertTrue(saved["has_mugshot"])
        mugshot = await self.client.get("/api/cad/records/ARST0000001/mugshot")
        self.assertEqual(mugshot.content_type, "image/png")
        self.assertEqual(await mugshot.read(), image.getvalue())

        for record_id in ("BOLO0000001", "WRNT0000001"):
            response = await self.client.post(f"/api/cad/records/{record_id}/close", json={})
            self.assertEqual(response.status, 200)
        self.assertEqual((await (await self.client.get("/api/cad/ncic/2")).json())["status"], "clear")
        self.players[1]["wanted_stars"] = None
        self.assertEqual((await (await self.client.get("/api/cad/ncic/2")).json())["status"], "unknown")
        self.players[1]["wanted_stars"] = 1
        self.assertEqual((await (await self.client.get("/api/cad/ncic/2")).json())["status"], "not_clear")
        self.assertEqual(len(cad_records.history(self.folder.name, "2")), 4)

    async def test_validation_auth_and_cross_origin(self):
        payload = {"type": "citation", "suspect_id": "2", "reason": "Speeding", "location": "Main",
                   "vehicle": "Car", "plate": "ABC", "vehicle_confirmed": False}
        self.assertEqual((await self.client.post("/api/cad/records", json=payload)).status, 400)
        self.assertEqual((await self.client.post("/api/cad/records", json={**payload, "suspect_id": "99"})).status, 400)
        self.assertEqual((await self.client.post("/api/cad/records", json={**payload, "type": "bolo",
            "risk": "high", "plate": "", "vehicle_confirmed": True})).status, 400)
        self.assertEqual((await self.client.post("/api/cad/records", json={"type": "arrest", "suspect_id": "2",
            "charges": "Theft", "mugshot": base64.b64encode(b"not an image").decode()})).status, 400)
        self.assertEqual((await self.client.post("/api/cad/records", json={"type": "arrest", "suspect_id": "2",
            "charges": "Theft", "mugshot": base64.b64encode(b"x" * (cad_records.MAX_IMAGE_BYTES + 1)).decode()})).status, 400)
        self.assertEqual((await self.client.post("/api/cad/records", json=payload, headers={"Origin": "https://evil.example"})).status, 403)
        self.auth.stop()
        response = await self.client.get("/api/cad/roster")
        self.assertEqual(response.status, 401)
        self.assertEqual((await self.client.get("/api/cad/records/ARST0000001/mugshot")).status, 401)

    async def test_storage_failure_is_reported_without_success(self):
        broken_path = Path(self.folder.name) / "not-a-directory"
        broken_path.write_text("x")
        payload = {"type": "warrant", "suspect_id": "2", "reason": "Wanted", "risk": "low"}
        with patch.object(cad_server, "CAD_DATA_DIR", broken_path):
            response = await self.client.post("/api/cad/records", json=payload)
        self.assertEqual(response.status, 503)
        self.assertIn("not saved", (await response.json())["error"])

    async def test_railway_rejects_storage_outside_volume(self):
        payload = {"type": "warrant", "suspect_id": "2", "reason": "Wanted", "risk": "low"}
        with tempfile.TemporaryDirectory() as mount, patch.dict(os.environ, {
            "RAILWAY_ENVIRONMENT_ID": "environment", "RAILWAY_VOLUME_MOUNT_PATH": mount,
        }):
            self.assertEqual((await self.client.post("/api/cad/records", json=payload)).status, 503)
            with patch.object(cad_server, "CAD_DATA_DIR", Path(mount) / "cad"):
                response = await self.client.post("/api/cad/records", json=payload)
                self.assertEqual(response.status, 201)
                self.assertTrue((Path(mount) / "cad" / "records.sqlite3").is_file())

    async def test_concurrent_allocations_are_unique_and_persistent(self):
        payload = {"type": "warrant", "suspect_id": "2", "reason": "Wanted", "risk": "low"}
        responses = await asyncio.gather(*(self.client.post("/api/cad/records", json=payload) for _ in range(12)))
        self.assertTrue(all(response.status == 201 for response in responses))
        ids = {(await response.json())["id"] for response in responses}
        self.assertEqual(len(ids), 12)
        self.assertEqual(len(cad_records.history(self.folder.name, "2")), 12)

    async def test_id_sequence_does_not_exceed_seven_digits(self):
        with cad_records.connect(self.folder.name) as db:
            db.execute("INSERT INTO counters(type, next) VALUES (?, ?)", ("warrant", 9999999))
        payload = {"type": "warrant", "suspect_id": "2", "reason": "Wanted", "risk": "low"}
        response = await self.client.post("/api/cad/records", json=payload)
        self.assertEqual((await response.json())["id"], "WRNT9999999")
        response = await self.client.post("/api/cad/records", json=payload)
        self.assertEqual(response.status, 400)
        self.assertEqual(len(cad_records.history(self.folder.name, "2")), 1)

    async def test_calibration_persists_and_rejects_bad_orientation(self):
        points = [{"x": -500, "z": -800, "map_x": -1000, "map_y": 1600},
                  {"x": 500, "z": 800, "map_x": 1000, "map_y": -1600}]
        response = await self.client.post("/api/cad/map-calibration", json={"points": points})
        self.assertEqual(response.status, 200)
        self.assertEqual((await response.json())["calibration"]["x_scale"], 2)
        saved = await (await self.client.get("/api/cad/map-calibration")).json()
        self.assertEqual(saved["calibration"]["z_scale"], -2)
        bad = [points[0], {**points[1], "map_y": 2000}]
        self.assertEqual((await self.client.post("/api/cad/map-calibration", json={"points": bad})).status, 400)
        self.assertEqual((await (await self.client.get("/api/cad/map-calibration")).json())["calibration"], saved["calibration"])
        self.assertEqual((await self.client.delete("/api/cad/map-calibration", headers={"Origin": "https://evil.example"})).status, 403)
        self.assertEqual((await self.client.delete("/api/cad/map-calibration")).status, 200)
        self.assertIsNone((await (await self.client.get("/api/cad/map-calibration")).json())["calibration"])

    async def test_department_reports_validate_and_are_isolated(self):
        payload = {"type": "fire", "location": "Main Street", "details": "Fire extinguished"}
        self.assertEqual((await self.client.post("/api/cad/reports", json=payload)).status, 403)
        self.auth.stop()
        with patch.object(cad_server, "records_roster", new=AsyncMock(
            return_value=({"id": "discord", "department": "fire"}, self.roster, None)
        )):
            response = await self.client.post("/api/cad/reports", json=payload)
            self.assertEqual((await response.json())["id"], "FIRE0000001")
            self.assertEqual((await self.client.post("/api/cad/reports", json={**payload, "type": "maintenance"})).status, 400)
            self.assertEqual((await self.client.post("/api/cad/reports", json={**payload, "details": ""})).status, 400)
            self.assertEqual((await self.client.post("/api/cad/reports", json=payload, headers={"Origin": "https://evil.example"})).status, 403)
            reports = (await (await self.client.get("/api/cad/reports")).json())["reports"]
            self.assertEqual(reports[0]["officer"]["username"], "Officer")
            self.assertEqual(reports[0]["details"], "Fire extinguished")
        with patch.object(cad_server, "records_roster", new=AsyncMock(
            return_value=({"id": "discord", "department": "dot"}, self.roster, None)
        )):
            self.assertEqual((await (await self.client.get("/api/cad/reports")).json())["reports"], [])
            response = await self.client.post("/api/cad/reports", json={**payload, "type": "maintenance"})
            self.assertEqual((await response.json())["id"], "MNTN0000001")

    async def test_unit_written_logs_use_stable_id_and_restrict_department_reports(self):
        warrant = {"type": "warrant", "suspect_id": "2", "reason": "Wanted", "risk": "low"}
        self.assertEqual((await self.client.post("/api/cad/records", json=warrant)).status, 201)
        other = cad_records.prepare_record(warrant, self.players, "3", "opp")[0]
        cad_records.save(self.folder.name, other, None, None)
        report = {"type": "fire", "location": "Main", "details": "Fire response"}
        cad_records.save_department_report(self.folder.name, report, self.players, "1", "fire")
        cad_records.save_department_report(self.folder.name, {**report, "type": "maintenance"}, self.players, "1", "dot")
        with cad_records.connect(self.folder.name) as db:
            data = {"type": "fire", "location": "Main", "details": "Earlier", "officer": {"id": "1", "username": "OldName", "callsign": ""}, "created_at": "2020-01-01", "department": "fire"}
            db.executemany("INSERT INTO department_reports(id,department,created_at,data) VALUES (?,?,?,?)", [
                (f"OLD{i:07}", "fire", data["created_at"], json.dumps({**data, "id": f"OLD{i:07}"})) for i in range(101)
            ])
        self.players[0]["username"] = "NewName"
        response = await self.client.get("/api/cad/unit-logs?username=newname")
        result = await response.json()
        self.assertEqual([entry["id"] for entry in result["records"]], ["WRNT0000001"])
        self.assertEqual((await self.client.get("/api/cad/unit-logs?username=Suspect")).status, 404)
        self.assertEqual((await self.client.get("/api/cad/unit-logs?username=")).status, 400)
        self.players[0]["cad_department"] = "fire"
        with patch.object(cad_server, "records_roster", new=AsyncMock(
            return_value=({"id": "discord", "department": "fire"}, self.roster, None)
        )):
            result = await (await self.client.get("/api/cad/unit-logs?username=NewName")).json()
            ids = {entry["id"] for entry in result["records"]}
            self.assertEqual(len(ids), 103)
            self.assertIn("FIRE0000001", ids)
            self.assertIn("OLD0000000", ids)
            self.assertNotIn("MNTN0000001", ids)
            self.assertNotIn("WRNT0000002", ids)
        self.players[0]["cad_department"] = "dot"
        with patch.object(cad_server, "records_roster", new=AsyncMock(
            return_value=({"id": "discord", "department": "dot"}, self.roster, None)
        )):
            result = await (await self.client.get("/api/cad/unit-logs?username=NewName")).json()
            self.assertEqual({entry["id"] for entry in result["records"]}, {"WRNT0000001", "MNTN0000001"})
        self.auth.stop()
        self.assertEqual((await self.client.get("/api/cad/unit-logs?username=NewName")).status, 401)


class CadRosterTests(unittest.IsolatedAsyncioTestCase):
    async def test_denied_roster_does_not_read_records(self):
        request = type("Request", (), {"cookies": {}})()
        with patch.object(cad_server, "SESSION_SECRET", "x" * 32):
            _, roster, error = await cad_server.records_roster(request)
        self.assertIsNone(roster)
        self.assertEqual(error.status, 401)

    async def test_end_to_end_roster_authorization_and_record_write(self):
        players = [
            {"Player": "Officer:1", "Team": "Police", "Callsign": "1A", "WantedStars": 0},
            {"Player": "Suspect:2", "Team": "Civilian", "WantedStars": 2,
             "Location": {"LocationX": 42, "LocationZ": -50, "PostalCode": "123"}},
        ]
        upstream = web.Application()
        upstream.router.add_post("/api/internal/cad/roster", bot.cad_internal_roster)
        server = TestServer(upstream)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        with tempfile.TemporaryDirectory() as folder, patch.multiple(
            bot, CAD_API_KEY="shared-key"
        ), patch.multiple(
            cad_server, API_KEY="shared-key",
            API_URL=str(server.make_url("")).rstrip("/"), SESSION_SECRET="s" * 32,
            CAD_DATA_DIR=Path(folder), COOKIE_SECURE=False,
        ), patch.dict(bot.CAD_DEPARTMENTS, {"cbsa": {"label": "CBSA", "role_id": "1"}}), patch.dict(bot._cad_player_snapshot, {"vehicles": [
            {"Owner": "Suspect", "Name": "Coupe", "Plate": "XYZ", "ColorName": "Red"}
        ]}), patch.object(bot, "cad_guild_roles", new=AsyncMock(return_value={"1"})) as roles, patch.object(
            bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=(players, []))
        ), patch.object(bot, "resolve_linked_player", new=AsyncMock(return_value=players[0])):
            response = web.Response()
            cad_server.set_session(response, {"id": "42", "department": "cbsa", "exp": time.time() + 300})
            async with TestClient(TestServer(cad_server.create_app())) as client:
                client.session.cookie_jar.update_cookies({"cad_session": response.cookies["cad_session"].value}, response_url=client.make_url("/"))
                roster_response = await client.get("/api/cad/roster")
                self.assertEqual(roster_response.status, 200)
                roster = await roster_response.json()
                self.assertEqual(roster["own_id"], "1")
                self.assertEqual(roster["players"][0]["cad_department"], "cbsa")
                suspect = roster["players"][1]
                self.assertEqual((suspect["id"], suspect["wanted_stars"]), ("2", 2))
                self.assertNotIn("x", suspect)
                self.assertEqual(suspect["vehicles"][0]["plate"], "XYZ")
                record = await client.post("/api/cad/records", json={"type": "warrant", "suspect_id": "2",
                                                                      "reason": "Wanted", "risk": "high"})
                self.assertEqual(record.status, 201)
                logs = await (await client.get("/api/cad/unit-logs?username=Officer")).json()
                self.assertEqual([entry["id"] for entry in logs["records"]], ["WRNT0000001"])
                result = await (await client.get("/api/cad/ncic/2")).json()
                self.assertEqual(result["status"], "not_clear")
                self.assertEqual(result["records"][0]["officer"]["username"], "Officer")
                roles.return_value = set()
                self.assertEqual((await client.get("/api/cad/ncic/2")).status, 403)
                self.assertEqual((await client.get("/api/cad/unit-logs?username=Officer")).status, 403)
                roles.return_value = None
                self.assertEqual((await client.get("/api/cad/ncic/2")).status, 503)
