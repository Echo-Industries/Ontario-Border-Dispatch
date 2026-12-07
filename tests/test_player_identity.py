import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot


class PlayerIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def test_cbsa_sees_opp_and_staff_sees_all_teams(self):
        players = [
            {"Player": f"{name}:{number}", "Team": team, "Location": {"LocationX": number, "LocationZ": 2}}
            for number, (name, team) in enumerate(
                [("CBSA", "Police"), ("OPP", "Sheriff"), ("Fire", "Fire & Rescue"), ("Civ", "Civilian")], 1)
        ]
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={}))
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock()
        ) as authorize, patch.object(bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=(players, []))), patch.dict(
            bot._cad_player_snapshot, {"vehicles": []}
        ), patch.object(bot.main_bot, "tracked_calls", {}):
            for department, expected in (("cbsa", {"CBSA", "OPP"}), ("opp", {"OPP"}), ("staff", {"CBSA", "OPP", "Fire", "Civ"})):
                authorize.return_value = ((department, players[0], players, []), None)
                response = await bot.cad_internal_live(request)
                self.assertEqual({unit["username"] for unit in json.loads(response.text)["units"]}, expected)

    async def test_cad_units_use_spawned_vehicle_owner(self):
        players = [{"Player": "Officer:123", "Team": "Police", "Callsign": "1A", "Location": {"LocationX": 1, "LocationZ": 2}}]
        vehicles = [{"Owner": "officer", "Name": "Police Cruiser", "Plate": "ABC"}, {"Owner": "SomeoneElse", "Name": "Other"}]
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={}))
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(("cbsa", players[0], players, []), None))
        ), patch.object(bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=(players, []))), patch.dict(
            bot._cad_player_snapshot, {"vehicles": vehicles}
        ), patch.object(bot.main_bot, "tracked_calls", {}):
            response = await bot.cad_internal_live(request)
        self.assertEqual(json.loads(response.text)["units"][0]["vehicle"], "Police Cruiser")

    async def test_navigation_exposes_only_latest_active_response_for_viewer_and_department(self):
        player = {"Player": "Fire:1", "Team": "Fire & Rescue", "Location": {"LocationX": 1, "LocationZ": 2}}
        live = [{"Team": "Fire & Rescue", "CallNumber": 8, "Position": [50, 60]}]
        def tracked(number, at, responders=None, **extra):
            return {"call_number": number, "departments": ["fire"], "call_position": [10, 20],
                    "responders": responders if responders is not None else {"42": {"department": "fire", "at": at}},
                    **extra}
        calls = {
            "older": tracked("7", 1),
            "newer": tracked("8", 2, observed_active=True),
            "another-user": tracked("9", 10, responders={"99": {"department": "fire", "at": 10}}),
            "completed": tracked("10", 11, completed=True),
            "other-department": {"call_number": "11", "departments": ["dot"], "responders": {"42": {"department": "dot", "at": 12}}},
        }
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={"discord_id": "42", "department": "fire"}))
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(("fire", player, [player], live), None))
        ), patch.object(bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=([player], live))), patch.dict(
            bot._cad_player_snapshot, {"vehicles": []}
        ), patch.object(bot.main_bot, "tracked_calls", calls):
            result = json.loads((await bot.cad_internal_live(request)).text)
        self.assertEqual(result["own_username"], "Fire")
        self.assertEqual(result["navigation"], {"id": "newer", "call_number": "8",
                         "destination": {"x": 50.0, "z": 60.0}, "arrival_radius": bot.ON_SCENE_RADIUS})
        self.assertNotIn("responders", json.dumps(result))

    async def test_navigation_skips_closed_observed_call_and_preserves_unnumbered_identity(self):
        player = {"Player": "DOT:2", "Team": "DOT", "Location": {"LocationX": 1, "LocationZ": 2}}
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={"discord_id": "42", "department": "dot"}))
        calls = {
            "closed": {"call_number": "7", "departments": ["dot"], "observed_active": True,
                       "responders": {"42": {"department": "dot", "at": 3}}},
            "unnumbered": {"departments": ["dot"], "call_position": None,
                           "responders": {"42": {"department": "dot", "at": 2}}},
        }
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(("dot", player, [player], []), None))
        ), patch.object(bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=([player], []))), patch.dict(
            bot._cad_player_snapshot, {"vehicles": []}
        ), patch.object(bot.main_bot, "tracked_calls", calls):
            result = json.loads((await bot.cad_internal_live(request)).text)
        self.assertEqual(result["navigation"]["id"], "unnumbered")
        self.assertEqual(result["navigation"]["call_number"], "Unnumbered")
        self.assertIsNone(result["navigation"]["destination"])

    async def test_navigation_reports_call_feed_failure_instead_of_assuming_closure(self):
        player = {"Player": "DOT:2", "Team": "DOT", "Location": {"LocationX": 1, "LocationZ": 2}}
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={"discord_id": "42", "department": "dot"}))
        tracked = {"call_number": "7", "departments": ["dot"], "observed_active": True,
                   "responders": {"42": {"department": "dot", "at": 3}}}
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(("dot", player, [player], []), None))
        ), patch.object(bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=([player], []))), patch.dict(
            bot._cad_player_snapshot, {"vehicles": []}
        ), patch.dict(bot._cad_emergency_snapshot, {"available": False}), patch.object(bot.main_bot, "tracked_calls", {"id": tracked}):
            result = json.loads((await bot.cad_internal_live(request)).text)
        self.assertEqual(result["navigation"]["id"], "id")
        self.assertEqual(result["navigation_error"], "Live call status is unavailable.")

    async def test_linked_player_match_ignores_surrounding_whitespace(self):
        member = SimpleNamespace(id=123, name="DiscordUser", display_name="DiscordUser", global_name=None)
        players = [{"Player": " LinkedUser :Unit-12", "Team": "Police", "Callsign": " Unit-12 "}]

        with patch.dict(bot._links, {"123": " LinkedUser "}), patch(
            "bot.fetch_erlc_players", new=AsyncMock(return_value=players)
        ):
            player, status = await bot.fetch_user_game_data(member)

        self.assertEqual(status, "success")
        self.assertEqual(player["username"], "LinkedUser")
        self.assertEqual(player["callsign"], "Unit-12")

    def test_callsign_prefix_is_trimmed_and_kept_at_nickname_start(self):
        self.assertEqual(
            bot.format_callsign_prefix(" Unit-12 ", "DiscordUser"),
            "Unit-12 | DiscordUser",
        )
        self.assertIsNone(bot.format_callsign_prefix(" ", "DiscordUser"))

    def test_player_name_parser_strips_whitespace_before_callsign(self):
        self.assertEqual(bot.parse_player_name({"Player": " LinkedUser :Unit-12"}), "LinkedUser")
        self.assertEqual(bot.parse_player_id({"Player": " LinkedUser :987654321"}), "987654321")

    async def test_display_name_link_resolves_by_melonly_roblox_id_and_heals_link(self):
        member = SimpleNamespace(id=123, name="DiscordUser", display_name="DiscordUser", global_name=None)
        players = [{"Player": "ActualUsername:987654321", "Team": "Police", "Callsign": "Unit-12"}]
        melonly_profile = {"username": "ActualUsername", "roblox_id": "987654321", "source": "melonly"}

        with patch.dict(bot._links, {"123": "Officer DisplayName"}), patch(
            "bot.fetch_erlc_players", new=AsyncMock(return_value=players)
        ), patch(
            "bot.fetch_melonly_profile", new=AsyncMock(return_value=melonly_profile)
        ), patch("bot.save_links", return_value=True) as save_links_mock:
            player, status = await bot.fetch_user_game_data(member)
            self.assertEqual(bot._links.get("123"), "ActualUsername")

        self.assertEqual(status, "success")
        self.assertEqual(player["username"], "ActualUsername")
        save_links_mock.assert_called_once()

    def test_department_role_mapping_covers_all_cad_departments(self):
        self.assertEqual(bot.cad_department_for_player_team("Police"), "cbsa")
        self.assertEqual(bot.cad_department_for_player_team("Sheriff"), "opp")
        self.assertEqual(bot.cad_department_for_player_team("Ontario Border Fire Service"), "fire")
        self.assertEqual(bot.cad_department_for_player_team("Ontario Border Department of Transportation"), "dot")
        self.assertEqual(bot.department_for_player_team("Police"), "police")
        self.assertEqual(bot.department_for_player_team("Fire & Rescue"), "fire")
        self.assertEqual(bot.department_for_player_team("Department of Transportation"), "dot")

    async def test_cad_live_routes_department_calls_and_units(self):
        players = [
            {"Player": "Fire:1", "Team": "Fire & Rescue", "Location": {"LocationX": 1, "LocationZ": 2}},
            {"Player": "DOT:2", "Team": "DOT", "Location": {"LocationX": 3, "LocationZ": 4}},
            {"Player": "Police:3", "Team": "Police", "Location": {"LocationX": 5, "LocationZ": 6}},
        ]
        calls = [{"Team": team, "CallNumber": i, "Position": [1, 2]} for i, team in enumerate(["Fire & Rescue", "DOT", "Police"], 1)]
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={}))
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=(players, calls))
        ), patch.dict(bot._cad_player_snapshot, {"vehicles": []}), patch.object(bot.main_bot, "tracked_calls", {}):
            for department, player, number in (("fire", players[0], "1"), ("dot", players[1], "2"), ("cbsa", players[2], "3"), ("opp", players[2], "3")):
                with patch.object(bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=((department, player, players, calls), None))):
                    result = json.loads((await bot.cad_internal_live(request)).text)
                self.assertEqual([str(call["call_number"]) for call in result["calls"]], [number])
                if department != "opp":
                    self.assertEqual([unit["username"] for unit in result["units"]], [bot.parse_player_name(player)])

    async def test_service_departments_authorize_matching_roles_and_live_teams(self):
        for department, team in (("fire", "Fire & Rescue"), ("dot", "Department of Transportation")):
            player = {"Player": "Member:1", "Team": team, "Location": {"LocationX": 12, "LocationZ": 34}}
            request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={"discord_id": "42", "department": department}))
            with patch.object(bot, "CAD_API_KEY", "key"), patch.dict(bot.CAD_DEPARTMENTS, {
                department: {"label": department, "role_id": "123"}
            }), patch.object(bot, "cad_guild_roles", new=AsyncMock(return_value={"123"})), patch.object(
                bot, "resolve_linked_player", new=AsyncMock(return_value=player)
            ), patch.object(bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=([player], []))), patch.dict(
                bot._cad_player_snapshot, {"vehicles": []}
            ), patch.object(bot.main_bot, "tracked_calls", {}):
                authorized = await bot.cad_internal_authorize(request)
                response = await bot.cad_internal_live(request)
            self.assertEqual(authorized.status, 200)
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.text)["units"][0]["x"], 12)

    async def test_service_department_requires_configured_role_and_matching_team(self):
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={"discord_id": "42", "department": "fire"}))
        with patch.object(bot, "CAD_API_KEY", "key"), patch.dict(bot.CAD_DEPARTMENTS, {
            "fire": {"label": "Fire", "role_id": ""}
        }):
            response = await bot.cad_internal_authorize(request)
            self.assertEqual(response.status, 503)
            self.assertEqual(json.loads(response.text)["code"], "department_unconfigured")
        player = {"Player": "Member:1", "Team": "DOT"}
        with patch.object(bot, "CAD_API_KEY", "key"), patch.dict(bot.CAD_DEPARTMENTS, {
            "fire": {"label": "Fire", "role_id": "3"}
        }), patch.object(bot, "cad_guild_roles", new=AsyncMock(return_value={"3"})), patch.object(
            bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=([player], []))
        ), patch.object(bot, "resolve_linked_player", new=AsyncMock(return_value=player)):
            self.assertEqual((await bot.cad_internal_authorize(request)).status, 403)


class CadUnitStatusTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bot._cad_panics.clear()
        bot._cad_unavailable_units.clear()

    def test_status_commands_are_parsed_from_webhook_events(self):
        self.assertEqual(bot.parse_cad_status_command({"Command": ";panic", "Player": "Officer:12"}), ("panic", "Officer", "12"))
        self.assertEqual(bot.parse_cad_status_command({"Type": "Custom"}, {"content": ";Busy now", "Author": {"Name": "A", "Id": 5}}), ("unavailable", "A", "5"))
        self.assertIsNone(bot.parse_cad_status_command({"Command": ";kick", "Player": "Officer:12"}))
        self.assertIsNone(bot.parse_cad_status_command({"Command": "panic", "Player": "Officer:12"}))

    async def test_commands_and_live_calls_drive_unit_status_and_panics(self):
        players = [
            {"Player": "Medic:1", "Team": "Fire & Rescue", "Callsign": "M1", "Location": {"LocationX": 1, "LocationZ": 2}},
            {"Player": "Busy:2", "Team": "Fire & Rescue", "Callsign": "M2", "Location": {"LocationX": 3, "LocationZ": 4}},
            {"Player": "Free:3", "Team": "Fire & Rescue", "Callsign": "M3", "Location": {"LocationX": 5, "LocationZ": 6}},
            {"Player": "Cop:4", "Team": "Police", "Callsign": "P1", "Location": {"LocationX": 7, "LocationZ": 8}},
        ]
        live = [{"Team": "Fire & Rescue", "CallNumber": 9, "Position": [500, 500], "Players": [1]}]
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={}))
        with patch.object(bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=(players, live))):
            self.assertTrue(await bot.apply_cad_status_command("unavailable", "Busy", ""))
            self.assertTrue(await bot.apply_cad_status_command("panic", "", "3"))
            self.assertTrue(await bot.apply_cad_status_command("panic", "Cop", ""))
            self.assertFalse(await bot.apply_cad_status_command("panic", "Nobody", ""))
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(("fire", players[0], players, live), None))
        ), patch.object(bot, "cad_fetch_live_snapshot", new=AsyncMock(return_value=(players, live))), patch.dict(
            bot._cad_player_snapshot, {"vehicles": []}
        ), patch.object(bot.main_bot, "tracked_calls", {}):
            result = json.loads((await bot.cad_internal_live(request)).text)
        statuses = {unit["username"]: (unit["status"], unit["call_number"]) for unit in result["units"]}
        self.assertEqual(statuses, {"Medic": ("enroute", "9"), "Busy": ("unavailable", None), "Free": ("panic", None)})
        self.assertEqual([panic["username"] for panic in result["panics"]], ["Free"])

    async def test_enroute_endpoint_registers_responder_for_matching_department_only(self):
        player = {"Player": "Medic:1", "Team": "Fire & Rescue", "Callsign": "M1"}
        tracked = {"call_number": "9", "departments": ["fire"], "responders": {}}
        other = {"call_number": "10", "departments": ["dot"], "responders": {}}
        calls = {"a": tracked, "b": other}
        def request(number):
            return SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={"discord_id": "42", "department": "fire", "call_number": number}))
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(("fire", player, [player], []), None))
        ), patch.object(bot.main_bot, "tracked_calls", calls), patch.object(bot, "save_dispatch_calls", return_value=True), patch.object(
            bot.main_bot, "refresh_call_messages", new=AsyncMock()
        ):
            self.assertEqual((await bot.cad_internal_enroute(request("10"))).status, 404)
            self.assertEqual((await bot.cad_internal_enroute(request("9"))).status, 200)
            self.assertEqual((await bot.cad_internal_enroute(request("9"))).status, 409)
        self.assertEqual(tracked["responders"]["42"]["callsign"], "M1")
        self.assertEqual(other["responders"], {})

    async def test_enroute_accepts_live_call_before_dispatch_record_exists(self):
        player = {"Player": "Medic:1", "Team": "Fire & Rescue", "Callsign": "M1"}
        live = [{"Team": "Fire & Rescue", "CallNumber": 19, "Description": "Fire", "PositionDescriptor": "Main", "Position": [50, 60], "Caller": 2}]
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={"discord_id": "42", "department": "fire", "call_number": "19"}))
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(("fire", player, [player], live), None))
        ), patch.object(bot.main_bot, "tracked_calls", {}), patch.object(bot, "save_dispatch_calls", return_value=True), patch.object(
            bot.main_bot, "refresh_call_messages", new=AsyncMock()
        ):
            response = await bot.cad_internal_enroute(request)
            self.assertEqual(response.status, 200)
            tracked = next(iter(bot.main_bot.tracked_calls.values()))
            self.assertEqual(tracked["responders"]["42"]["callsign"], "M1")
            self.assertEqual(tracked["call_position"], [50, 60])

    async def test_live_enroute_checks_department_and_rolls_back_failed_save(self):
        player = {"Player": "Medic:1", "Team": "Fire & Rescue", "Callsign": "M1"}
        call = {"Team": "DOT", "CallNumber": 19, "Description": "Fire", "PositionDescriptor": "Main", "Caller": 2}
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={"discord_id": "42", "department": "fire", "call_number": "19"}))
        calls = {}
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(("fire", player, [player], [call]), None))
        ), patch.object(bot.main_bot, "tracked_calls", calls), patch.object(bot, "save_dispatch_calls", return_value=False):
            self.assertEqual((await bot.cad_internal_enroute(request)).status, 404)
            call["Team"] = "Fire & Rescue"
            self.assertEqual((await bot.cad_internal_enroute(request)).status, 500)
            self.assertEqual(calls, {})
            with patch.object(bot, "cad_internal_authorize_detailed", new=AsyncMock(
                return_value=(("fire", player, [player], [call, dict(call)]), None)
            )):
                self.assertEqual((await bot.cad_internal_enroute(request)).status, 409)
            with patch.dict(bot._cad_emergency_snapshot, {"available": False}):
                self.assertEqual((await bot.cad_internal_enroute(request)).status, 503)

    async def test_enroute_attaches_only_a_unique_matching_unnumbered_dispatch(self):
        player = {"Player": "Medic:1", "Team": "Fire & Rescue", "Callsign": "M1"}
        live = [{"Team": "Fire & Rescue", "CallNumber": 19, "Description": "Fire", "PositionDescriptor": "Main", "Caller": 2}]
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={"discord_id": "42", "department": "fire", "call_number": "19"}))
        def tracked():
            return {"call_number": None, "departments": ["fire"], "details": "Fire", "location": "Main", "caller": "Caller:2", "responders": {}}
        calls = {"a": tracked(), "b": tracked()}
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(("fire", player, [player], live), None))
        ), patch.object(bot.main_bot, "tracked_calls", calls), patch.object(bot, "save_dispatch_calls", return_value=False) as save, patch.object(
            bot.main_bot, "refresh_call_messages", new=AsyncMock()
        ):
            self.assertEqual((await bot.cad_internal_enroute(request)).status, 409)
            calls.pop("b")
            self.assertEqual((await bot.cad_internal_enroute(request)).status, 500)
            self.assertIsNone(calls["a"]["call_number"])
            self.assertEqual(calls["a"]["responders"], {})
            save.return_value = True
            self.assertEqual((await bot.cad_internal_enroute(request)).status, 200)
            self.assertEqual(calls["a"]["call_number"], "19")
            self.assertEqual(calls["a"]["responders"]["42"]["callsign"], "M1")

    async def test_panic_clear_is_scoped_to_the_viewers_department(self):
        bot._cad_panics["cop"] = {"username": "Cop", "department": "cbsa", "at": time.time()}
        player = {"Player": "Medic:1", "Team": "Fire & Rescue"}
        request = SimpleNamespace(headers={"X-CAD-API-Key": "key"}, json=AsyncMock(return_value={"discord_id": "42", "department": "fire", "username": "Cop"}))
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(("fire", player, [player], []), None))
        ):
            self.assertEqual((await bot.cad_internal_panic_clear(request)).status, 404)
        self.assertIn("cop", bot._cad_panics)
        with patch.object(bot, "CAD_API_KEY", "key"), patch.object(
            bot, "cad_internal_authorize_detailed", new=AsyncMock(return_value=(("cbsa", player, [player], []), None))
        ):
            self.assertEqual((await bot.cad_internal_panic_clear(request)).status, 200)
        self.assertNotIn("cop", bot._cad_panics)


class RtoStrikeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.member_id = 987654321
        self.member = SimpleNamespace(
            id=self.member_id,
            name="DiscordUser",
            voice=SimpleNamespace(channel=SimpleNamespace(id=5, name="RTO 1")),
            move_to=AsyncMock(),
        )
        self.waiting_room = SimpleNamespace(id=9)
        self.client = bot.main_bot
        self.client._forget_rto_member(self.member_id)
        self.warning = patch.object(self.client, "play_waiting_room_warning", new=AsyncMock())
        self.warning.start()

    def tearDown(self):
        self.warning.stop()
        self.client._forget_rto_member(self.member_id)

    async def _fail_check(self):
        await self.client.kick_to_waiting_room(self.member, self.waiting_room, "Not verified", "warning")

    async def test_member_is_not_kicked_during_join_grace_period(self):
        self.client.rto_entered_at[self.member_id] = time.monotonic()
        await self._fail_check()
        await self._fail_check()
        self.member.move_to.assert_not_awaited()
        self.assertNotIn(self.member_id, self.client.rto_strikes)

    async def test_two_strikes_must_be_spaced_apart_before_kick(self):
        self.client.rto_entered_at[self.member_id] = time.monotonic() - 300
        await self._fail_check()
        await self._fail_check()  # same stale snapshot seen by the join event and the loop
        self.member.move_to.assert_not_awaited()
        self.client.rto_last_strike[self.member_id] -= bot.RTO_STRIKE_SPACING_SECONDS
        await self._fail_check()
        self.member.move_to.assert_awaited_once()

    async def test_old_strike_expires_instead_of_combining_with_a_new_miss(self):
        now = time.monotonic()
        self.client.rto_entered_at[self.member_id] = now - 600
        self.client.rto_strikes[self.member_id] = 1
        self.client.rto_last_strike[self.member_id] = now - bot.RTO_STRIKE_WINDOW_SECONDS - 1
        await self._fail_check()
        self.member.move_to.assert_not_awaited()
        self.assertEqual(self.client.rto_strikes[self.member_id], 1)


class CallNumberReuseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = bot.main_bot
        for name, value in (
            ("tracked_calls", {}),
            ("seen_call_numbers", set()),
            ("call_first_seen", {}),
            ("registered_call_views", set()),
            ("_calls_baselined", True),
        ):
            patcher = patch.object(self.client, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for patcher in (
            patch.object(bot, "workers", {}),
            patch.object(bot, "get_text_channel", new=AsyncMock(return_value=None)),
            patch("bot.save_dispatch_calls"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_completed_call_does_not_block_reused_call_number(self):
        self.client.tracked_calls["old"] = {"call_number": "9", "completed": True}
        with self.assertLogs(bot.logger, level="INFO") as logs:
            await bot.handle_911_event({"Caller": "Caller", "CallNumber": 9}, event_ref="webhook")
        self.assertTrue(any("911 call accepted" in line for line in logs.output))

    async def test_active_call_with_same_number_is_still_ignored(self):
        self.client.tracked_calls["old"] = {"call_number": "9", "completed": False}
        with self.assertLogs(bot.logger, level="WARNING") as logs:
            await bot.handle_911_event({"Caller": "Caller", "CallNumber": 9}, event_ref="webhook")
        self.assertTrue(any("Duplicate active call ignored" in line for line in logs.output))
        self.assertEqual(len(self.client.tracked_calls), 1)

    async def test_polling_redispatches_number_after_it_leaves_live_list(self):
        handle = AsyncMock()
        call = {"CallNumber": 5, "Caller": "1:2"}
        self.client.seen_call_numbers.add("5")
        self.client.call_first_seen["5"] = time.monotonic() - 100
        with patch("bot.handle_911_event", new=handle):
            await self.client.dispatch_untracked_calls([], [])
            self.assertNotIn("5", self.client.seen_call_numbers)
            await self.client.dispatch_untracked_calls([call], [])
        handle.assert_awaited_once()

    async def test_polling_does_not_redispatch_active_tracked_call(self):
        handle = AsyncMock()
        self.client.tracked_calls["t"] = {"call_number": "7", "completed": False}
        with patch("bot.handle_911_event", new=handle):
            await self.client.dispatch_untracked_calls([{"CallNumber": 7}], [])
        handle.assert_not_awaited()

    async def test_webhook_adopts_cad_response_and_preserves_it_when_channels_fail(self):
        tracked = {"call_number": "7", "departments": ["fire"], "details": "Fire", "location": "Main",
                   "caller": "2", "responders": {"42": {"callsign": "M1"}}, "messages": [],
                   "message_refs": [], "cad_only": True, "completed": False}
        self.client.tracked_calls["cad"] = tracked
        await bot.handle_911_event({"Caller": "Caller:2", "Team": "Fire", "Description": "Fire", "Location": "Main"})
        self.assertEqual(list(self.client.tracked_calls), ["cad"])
        self.assertEqual(tracked["responders"]["42"]["callsign"], "M1")
        self.assertFalse(tracked["cad_only"])
        await bot.handle_911_event({"CallNumber": 7, "Team": "Fire"})
        self.assertEqual(list(self.client.tracked_calls), ["cad"])

    async def test_polling_adopts_cad_response_even_if_number_was_baselined(self):
        tracked = {"call_number": "7", "departments": ["fire"], "details": "Fire", "location": "Main",
                   "caller": "2", "responders": {"42": {"callsign": "M1"}}, "messages": [],
                   "message_refs": [], "cad_only": True, "completed": False}
        self.client.tracked_calls["cad"] = tracked
        self.client.seen_call_numbers.add("7")
        self.client.call_first_seen["7"] = time.monotonic() - 100
        await self.client.dispatch_untracked_calls([{"CallNumber": 7, "Team": "Fire", "Caller": 2,
                                                     "Description": "Fire", "PositionDescriptor": "Main"}], [])
        self.assertEqual(list(self.client.tracked_calls), ["cad"])
        self.assertFalse(tracked["cad_only"])
        self.assertIn("42", tracked["responders"])


if __name__ == "__main__":
    unittest.main()
