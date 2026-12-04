import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot


class PlayerIdentityTests(unittest.IsolatedAsyncioTestCase):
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

    def test_department_role_mapping_covers_all_cad_departments(self):
        self.assertEqual(bot.cad_department_for_player_team("Police"), "cbsa")
        self.assertEqual(bot.cad_department_for_player_team("Sheriff"), "opp")
        self.assertEqual(bot.department_for_player_team("Police"), "police")
        self.assertEqual(bot.department_for_player_team("Fire & Rescue"), "fire")
        self.assertEqual(bot.department_for_player_team("Department of Transportation"), "dot")


if __name__ == "__main__":
    unittest.main()
