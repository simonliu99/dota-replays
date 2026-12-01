"""Cases for the publisher, its check mode and the fake hub's store."""

import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import publish
from database import Database
from tests.fake_hub import FakeHub
from tests.support import RecordedOpenDota, _LocalServer

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "tests" / "golden"
TOKEN = "sbm_test_token"
# int(publish.time.time() * 1000) while a case runs: 2025-10-29T05:40:00Z.
PUBLISHED_MS = 1761716400000
PLAYER = 86745912
OTHER_PLAYER = 111620041
FEBRUARY = "y:797597"   # 2024-02
FAILURE_MONTH = "y:797596"  # 2024-03
JANUARY = "y:797598"    # 2024-01


def stamp(year: int, month: int, day: int, hour: int = 18) -> int:
    """Return a UTC timestamp for a fixture match's start time."""
    return int(datetime(year, month, day, hour, tzinfo=timezone.utc).timestamp())


class _SilentServer(_LocalServer):
    """A server that accepts a request and never answers it."""

    def handle_request(self, handler, method):
        time.sleep(2)


GOLDEN_STAMPS = (
    (8634561781, 52_428_800, "2024-02-25T06:12:00.000001", "2025-10-28T05:30:00.000002"),
    (8634561782, 48_234_496, "2024-02-21 03:00:00", "2025-10-28T05:30:01.000003"),
    (8634561783, 31_457_280, "2024-02-17T06:12:00.000004", None),
    (8634561784, 60_817_408, "2024-02-13T06:12:00.000005", "2025-10-27 23:59:59"),
    (8634561785, None, "2024-02-09T06:12:00.000006", "2025-10-28T05:30:02.000007"),
    (8634561791, 41_943_040, "2024-02-19T06:12:00.000008", "2025-10-28T05:30:03.000009"),
    (8634561792, 39_845_888, "2024-02-15T06:12:00.000010", "2025-10-28T05:30:04.000011"),
    (8634561793, 35_651_584, "2024-01-16T06:12:00.000012", "2025-10-28T05:30:05.000013"),
)


def seed_database(path, players, matches, details=(), downloads=(), off_disk=(),
                  stamps=()):
    """Write a fixture database and close it."""
    database = Database(str(path))
    try:
        for player_id, persona_name in players:
            database.upsert_player(player_id, persona_name)
        by_player: dict[int, list[dict]] = {}
        for match in matches:
            row = dict(match)
            by_player.setdefault(row.pop("player_id"), []).append(row)
        for player_id, rows in by_player.items():
            database.insert_matches(player_id, rows)
        for match_id, data in details:
            database.upsert_match_details(match_id, data)
        if downloads:
            database.conn.executemany(
                "INSERT INTO downloads (match_id, filename, on_disk) VALUES (?, ?, 1)",
                list(downloads),
            )
            database.conn.commit()
        for match_id in off_disk:
            database.update_on_disk_status(match_id, False)
        if stamps:
            database.conn.executemany(
                "UPDATE downloads SET file_size = ?, downloaded_at = ?, verified_at = ? "
                "WHERE match_id = ?",
                [(size, down, ver, mid) for mid, size, down, ver in stamps],
            )
            database.conn.commit()
    finally:
        database.close()


def golden_seed():
    """Return the fixed fixture the golden documents are built from."""
    players = [(PLAYER, "Arteezy"), (OTHER_PLAYER, "SumaiL")]
    matches = [
        {
            "player_id": PLAYER,
            "match_id": 8634561781,
            "start_time": stamp(2024, 2, 24),
            "duration": 2410,
            "hero_id": 1,
            "kills": 12,
            "deaths": 3,
            "assists": 9,
            "radiant_win": True,
            "player_slot": 0,
        },
        {
            "player_id": PLAYER,
            "match_id": 8634561782,
            "start_time": stamp(2024, 2, 20),
            "duration": 3320,
            "hero_id": 2,
            "kills": 4,
            "deaths": 8,
            "assists": 14,
            "radiant_win": False,
            "player_slot": 128,
        },
        {
            "player_id": PLAYER,
            "match_id": 8634561783,
            "start_time": stamp(2024, 2, 16),
            "duration": 1875,
            "hero_id": 11,
            "kills": 20,
            "deaths": 1,
            "assists": 5,
            "radiant_win": True,
            "player_slot": 128,
        },
        {
            "player_id": PLAYER,
            "match_id": 8634561784,
            "start_time": stamp(2024, 2, 12),
            "duration": 4500,
            "hero_id": 25,
            "kills": 2,
            "deaths": 11,
            "assists": 6,
            "radiant_win": False,
            "player_slot": 0,
        },
        {
            "player_id": PLAYER,
            "match_id": 8634561785,
            "start_time": stamp(2024, 2, 8),
            "duration": 2900,
            "hero_id": 100,
            "kills": 7,
            "deaths": 7,
            "assists": 7,
            "radiant_win": True,
            "player_slot": 1,
        },
        {
            "player_id": PLAYER,
            "match_id": 8634561790,
            "start_time": stamp(2024, 1, 20),
            "duration": 2100,
            "hero_id": 3,
            "kills": 3,
            "deaths": 3,
            "assists": 3,
            "radiant_win": None,
            "player_slot": None,
        },
        {
            "player_id": OTHER_PLAYER,
            "match_id": 8634561791,
            "start_time": stamp(2024, 2, 18),
            "duration": 2600,
            "hero_id": 5,
            "kills": 6,
            "deaths": 2,
            "assists": 18,
            "radiant_win": True,
            "player_slot": 0,
        },
        {
            "player_id": OTHER_PLAYER,
            "match_id": 8634561792,
            "start_time": stamp(2024, 2, 14),
            "duration": 3060,
            "hero_id": 6,
            "kills": 1,
            "deaths": 9,
            "assists": 4,
            "radiant_win": False,
            "player_slot": 128,
        },
        {
            "player_id": OTHER_PLAYER,
            "match_id": 8634561793,
            "start_time": stamp(2024, 1, 15),
            "duration": 1900,
            "hero_id": 7,
            "kills": 9,
            "deaths": 0,
            "assists": 2,
            "radiant_win": True,
            "player_slot": 0,
        },
    ]
    details = [
        (8634561781, {"version": 22, "replay_url": "http://replay.example/a.dem.bz2"}),
        (8634561782, {"version": None}),
        (8634561783, {"version": 7}),
        (8634561784, {"version": None}),
        (8634561785, {"version": None}),
        (8634561790, {"version": None}),
        (8634561791, {"version": 22, "replay_url": "http://replay.example/b.dem.bz2"}),
        (8634561792, {"version": None}),
        (8634561793, {"version": None}),
    ]
    downloads = [
        (8634561781, "8634561781_1891250204.dem.bz2"),
        (8634561782, "8634561782_1891250204.dem.bz2"),
        (8634561783, "8634561783_1891250204.dem.bz2"),
        (8634561784, "8634561784_1891250204.dem.bz2"),
        (8634561785, "8634561785_1891250204.dem.bz2"),
        (8634561791, "8634561791_1891250204.dem.bz2"),
        (8634561792, "../x.dem.bz2"),
        (8634561793, "8634561793_1891250204.dem.bz2"),
    ]
    return players, matches, details, downloads, (8634561793,)


class PublishTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bulk = self.root / "bulk"
        self.bulk.mkdir()
        self.path = self.bulk / "dota_replays.db"
        self.hub = FakeHub(token=TOKEN)
        self.addCleanup(self.hub.close)
        self.opendota = RecordedOpenDota()
        self.addCleanup(self.opendota.close)
        environment = mock.patch.dict(
            os.environ,
            {
                "SWITCHBOARD_BULK": str(self.bulk),
                "SWITCHBOARD_HUB": self.hub.base_url,
                "SWITCHBOARD_MODULE_TOKEN": TOKEN,
                "OPENDOTA_BASE_URL": f"{self.opendota.base_url}/api",
            },
        )
        environment.start()
        self.addCleanup(environment.stop)

    def run_main(self, *arguments, published_ms=PUBLISHED_MS):
        """Run the publisher on a fixed clock and return its code and log."""
        with mock.patch("publish.time.time", return_value=published_ms / 1000):
            with self.assertLogs("publish", level="DEBUG") as captured:
                code = publish.main(list(arguments))
        return code, "\n".join(captured.output)

    def seed_golden(self):
        players, matches, details, downloads, off_disk = golden_seed()
        seed_database(self.path, players, matches, details, downloads, off_disk,
                      GOLDEN_STAMPS)

    def seed_one_match_per_month(self, players, months=156):
        """Seed one match in each month from 2013-01, for every player."""
        matches = []
        for index, (player_id, _) in enumerate(players):
            for step in range(months):
                year = 2013 + step // 12
                month = step % 12 + 1
                matches.append(
                    {
                        "player_id": player_id,
                        "match_id": 8_000_000_000 + index * 1_000 + step,
                        "start_time": stamp(year, month, 5),
                        "duration": 2_400,
                        "hero_id": 1 + step % 100,
                        "kills": step % 15,
                        "deaths": step % 7,
                        "assists": step % 11,
                        "radiant_win": step % 2 == 0,
                        "player_slot": 0 if step % 2 == 0 else 128,
                    }
                )
        seed_database(self.path, players, matches)

    def test_the_first_publish_puts_every_month_and_five_meta_documents(self):
        self.seed_one_match_per_month([(1, "One"), (2, "Two"), (3, "Three")])

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        self.assertEqual(self.hub.writes("PUT"), 3 * 156 + 5)
        self.assertEqual(self.hub.writes("DELETE"), 0)
        self.assertEqual(len(self.hub.documents), 3 * 156 + 5)
        self.assertTrue(
            self.hub.paths("PUT")[-1].endswith("/docs/meta/summary"),
            self.hub.paths("PUT")[-1],
        )
        summary = self.hub.document("meta", "summary")
        self.assertEqual(summary["indexed_matches"], 468)
        self.assertEqual(summary["total_matches"], 468)
        self.assertEqual(summary["players"], 3)
        self.assertEqual(summary["oldest_indexed_month"], "2013-01")

    def test_a_second_publish_with_no_change_puts_only_the_summary(self):
        self.seed_golden()
        self.assertEqual(self.run_main()[0], 0)
        puts, deletes = self.hub.writes("PUT"), self.hub.writes("DELETE")

        code, log = self.run_main(published_ms=PUBLISHED_MS + 60_000)

        self.assertEqual(code, 0, log)
        self.assertEqual(self.hub.writes("PUT") - puts, 1)
        self.assertEqual(self.hub.paths("PUT")[-1].rsplit("/", 2)[-2:], ["meta", "summary"])
        self.assertEqual(self.hub.writes("DELETE"), deletes)

    def test_a_new_match_puts_its_month_the_disk_document_and_the_summary(self):
        self.seed_one_match_per_month([(1, "One")], months=2)
        self.assertEqual(self.run_main()[0], 0)
        database = Database(str(self.path))
        try:
            database.insert_matches(
                1,
                [
                    {
                        "match_id": 8_000_009_999,
                        "start_time": stamp(2013, 2, 20),
                        "duration": 2_500,
                        "hero_id": 9,
                        "kills": 5,
                        "deaths": 4,
                        "assists": 8,
                        "radiant_win": True,
                        "player_slot": 0,
                    }
                ],
            )
        finally:
            database.close()
        puts = self.hub.writes("PUT")

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        self.assertEqual(self.hub.writes("PUT") - puts, 3)
        self.assertEqual(
            self.hub.document("matches.1", "y:798697")["matches"][0]["match_id"],
            8_000_009_999,
        )
        self.assertEqual(self.hub.document("meta", "summary")["indexed_matches"], 3)

    def test_a_month_the_database_no_longer_holds_is_deleted(self):
        self.seed_one_match_per_month([(1, "One")], months=2)
        self.assertEqual(self.run_main()[0], 0)
        database = Database(str(self.path))
        try:
            database.conn.execute("DELETE FROM matches WHERE match_id = ?", (8_000_000_000,))
            database.conn.commit()
        finally:
            database.close()

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        self.assertEqual(self.hub.writes("DELETE"), 1)
        self.assertIsNone(self.hub.document("matches.1", "y:798698"))
        self.assertEqual(self.hub.document("meta", "summary")["indexed_matches"], 1)

    def test_a_player_the_store_lists_but_the_database_dropped_is_deleted(self):
        self.seed_one_match_per_month([(1, "One"), (2, "Two")], months=2)
        self.assertEqual(self.run_main()[0], 0)
        database = Database(str(self.path))
        try:
            database.conn.execute("DELETE FROM matches WHERE player_id = 2")
            database.conn.execute("DELETE FROM players WHERE player_id = 2")
            database.conn.commit()
        finally:
            database.close()

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        self.assertEqual(self.hub.collection("matches.2"), {})
        self.assertEqual(self.hub.document("meta", "players")["players"], [
            {"player_id": 1, "persona_name": "One"}
        ])

    def test_the_cap_keeps_whole_months_newest_first(self):
        players = [(1, "Cap Player")]
        matches = []
        per_month = 1_250
        for step in range(60):
            year = 2020 + step // 12
            month = step % 12 + 1
            for number in range(per_month):
                matches.append(
                    {
                        "player_id": 1,
                        "match_id": 8_500_000_000 + step * per_month + number,
                        "start_time": stamp(year, month, 1 + number % 27),
                        "duration": 2_400,
                        "hero_id": 1 + number % 100,
                        "kills": number % 15,
                        "deaths": number % 7,
                        "assists": number % 11,
                        "radiant_win": number % 2 == 0,
                        "player_slot": 0 if number % 2 == 0 else 128,
                    }
                )
        downloads = [
            (match["match_id"], f"{match['match_id']}_1891250204.dem.bz2")
            for match in matches
        ]
        seed_database(self.path, players, matches, downloads=downloads)

        code, log = self.run_main()
        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        self.assertLessEqual(self.hub.size(), publish.MODULE_BUDGET)
        stored = [
            key for (collection, key) in self.hub.documents if collection == "matches.1"
        ]
        self.assertLess(len(stored), 60)
        summary = self.hub.document("meta", "summary")
        oldest = min(999999 - int(key[2:]) for key in stored)
        self.assertEqual(
            summary["oldest_indexed_month"], f"{oldest // 100:04d}-{oldest % 100:02d}"
        )
        self.assertLess(summary["indexed_matches"], summary["total_matches"])
        # Month keys sort newest first, so the kept months are the smallest keys.
        all_keys = sorted(
            f"y:{999999 - ((2020 + step // 12) * 100 + step % 12 + 1)}"
            for step in range(60)
        )
        self.assertEqual(sorted(stored), all_keys[: len(stored)])
        self.assertIn("y:797587", stored)  # 2024-12, the newest month
        for (collection, key), value in self.hub.documents.items():
            if collection == "matches.1":
                self.assertLessEqual(len(value), publish.MAX_VALUE)
        self.assertIn("Published ", log)

    def test_months_past_the_first_list_page_are_deleted_and_checked(self):
        self.seed_one_match_per_month([(1, "One")])
        code, log = self.run_main()
        self.assertEqual(code, 0, log)
        keys = sorted(self.hub.collection("matches.1"))
        # The store lists 20 documents a page; this month is on page two.
        self.assertGreater(len(keys), 2 * publish.LIST_PAGE)
        stale = keys[publish.LIST_PAGE + 5]
        match_id = self.hub.document("matches.1", stale)["matches"][0]["match_id"]
        database = Database(str(self.path))
        try:
            database.conn.execute("DELETE FROM matches WHERE match_id = ?", (match_id,))
            database.conn.commit()
        finally:
            database.close()
        self.hub.requests.clear()
        self.hub.targets.clear()

        code, log = self.run_main(published_ms=PUBLISHED_MS + 60_000)

        self.assertEqual(code, 0, log)
        self.assertEqual(
            self.hub.paths("DELETE"), [f"/api/m/dota-replays/docs/matches.1/{stale}"]
        )
        self.assertIsNone(self.hub.document("matches.1", stale))
        self.assertTrue(
            any("after=" in target for method, target in self.hub.targets
                if method == "GET"),
            self.hub.targets,
        )

        code, log = self.run_main("--check")
        self.assertEqual(code, 0, log)

        tampered = keys[2 * publish.LIST_PAGE + 3]
        value = self.hub.document("matches.1", tampered)
        value["matches"][0]["kills"] += 1
        self.hub.replace_document("matches.1", tampered, value)

        code, log = self.run_main("--check")
        self.assertEqual(code, 1, log)
        self.assertIn(tampered, log)

    def test_a_month_over_the_value_limit_is_skipped_and_the_run_exits_1(self):
        # The measured width of one match in a month document, from the golden
        # fixture's February month, which has a replay file on every match.
        february = (GOLDEN / "matches.86745912" / f"{FEBRUARY}.json").read_bytes()
        per_match = (len(february) - len(b'{"matches":[]}')) / 5
        self.assertGreater(per_match, 0)
        count = int(publish.MAX_VALUE / per_match) + 2
        self.assertGreater(count * per_match, publish.MAX_VALUE)
        matches = [
            {
                "player_id": PLAYER,
                "match_id": 8_600_000_000 + number,
                "start_time": stamp(2024, 2, 1 + number % 28),
                "duration": 2_400,
                "hero_id": 1 + number % 100,
                "kills": 3,
                "deaths": 2,
                "assists": 9,
                "radiant_win": number % 2 == 0,
                "player_slot": 0,
            }
            for number in range(count)
        ]
        matches.append(
            {
                "player_id": PLAYER,
                "match_id": 8_600_000_001 + count,
                "start_time": stamp(2024, 1, 10),
                "duration": 2_000,
                "hero_id": 3,
                "kills": 1,
                "deaths": 1,
                "assists": 1,
                "radiant_win": True,
                "player_slot": 0,
            }
        )
        downloads = [
            (match["match_id"], f"{match['match_id']}_1891250204.dem.bz2")
            for match in matches
        ]
        seed_database(self.path, [(PLAYER, "Arteezy")], matches, downloads=downloads)

        code, log = self.run_main()

        self.assertEqual(code, 1, log)
        self.assertIn(f"Skipped 2024-02 of player {PLAYER}", log)
        self.assertIsNone(self.hub.document(f"matches.{PLAYER}", FEBRUARY))
        self.assertIsNotNone(self.hub.document(f"matches.{PLAYER}", JANUARY))
        summary = self.hub.document("meta", "summary")
        self.assertEqual(summary["indexed_matches"], 1)
        self.assertEqual(summary["total_matches"], count + 1)
        self.assertEqual(summary["oldest_indexed_month"], "2024-01")
        self.assertIn("in 1 month documents", log)

    def test_an_oversized_month_beside_another_players_month_is_skipped(self):
        matches = [
            {
                "player_id": PLAYER,
                "match_id": 8_600_000_000 + number,
                "start_time": stamp(2024, 2, 1 + number % 28),
                "duration": 2_400,
                "hero_id": 100 + number % 30,
                "kills": 10 + number % 20,
                "deaths": 10 + number % 20,
                "assists": 10 + number % 20,
                "radiant_win": number % 2 == 0,
                "player_slot": 0,
            }
            for number in range(2_000)
        ]
        matches.append(
            {
                "player_id": PLAYER,
                "match_id": 8_600_003_000,
                "start_time": stamp(2024, 1, 10),
                "duration": 2_000,
                "hero_id": 3,
                "kills": 1,
                "deaths": 1,
                "assists": 1,
                "radiant_win": True,
                "player_slot": 0,
            }
        )
        matches.append(
            {
                "player_id": OTHER_PLAYER,
                "match_id": 8_600_002_000,
                "start_time": stamp(2024, 2, 10),
                "duration": 2_000,
                "hero_id": 3,
                "kills": 1,
                "deaths": 1,
                "assists": 1,
                "radiant_win": True,
                "player_slot": 0,
            }
        )
        downloads = [
            (match["match_id"], f"{match['match_id']}_1891250204.dem.bz2")
            for match in matches
        ]
        seed_database(
            self.path,
            [(PLAYER, "Arteezy"), (OTHER_PLAYER, "SumaiL")],
            matches,
            downloads=downloads,
        )

        code, log = self.run_main()

        self.assertEqual(code, 1, log)
        self.assertIn(f"Skipped 2024-02 of player {PLAYER}", log)
        self.assertIsNone(self.hub.document(f"matches.{PLAYER}", FEBRUARY))
        self.assertIsNotNone(self.hub.document(f"matches.{OTHER_PLAYER}", FEBRUARY))
        self.assertIsNotNone(self.hub.document(f"matches.{PLAYER}", JANUARY))
        summary = self.hub.document("meta", "summary")
        self.assertIsNotNone(summary)
        self.assertEqual(summary["indexed_matches"], 2)

    def test_a_forced_413_exits_1_and_writes_no_summary(self):
        self.seed_golden()
        self.hub.fail("PUT", f"matches.{PLAYER}", FEBRUARY, 413)

        code, log = self.run_main()

        self.assertEqual(code, 1, log)
        self.assertIn("413", log)
        self.assertIn(f"/docs/matches.{PLAYER}/{FEBRUARY}", log)
        self.assertIsNone(self.hub.document("meta", "summary"))

    def test_a_401_exits_1_and_prints_no_token(self):
        self.seed_golden()
        wrong = "sbm_wrong_token"
        os.environ["SWITCHBOARD_MODULE_TOKEN"] = wrong

        code, log = self.run_main()

        self.assertEqual(code, 1, log)
        self.assertIn("401", log)
        self.assertNotIn(wrong, log)
        self.assertNotIn(TOKEN, log)
        self.assertEqual(self.hub.documents, {})

    def test_a_missing_variable_exits_1(self):
        self.seed_golden()
        del os.environ["SWITCHBOARD_HUB"]

        code, log = self.run_main()

        self.assertEqual(code, 1)
        self.assertIn("SWITCHBOARD_HUB is not set", log)

    def test_a_hero_fetch_timeout_keeps_the_stored_heroes(self):
        self.seed_golden()
        self.assertEqual(self.run_main()[0], 0)
        stored = self.hub.document("meta", "heroes")

        with mock.patch("publish.OpenDotaClient") as client:
            client.return_value.get_heroes.side_effect = TimeoutError("timed out")
            code, log = self.run_main(published_ms=PUBLISHED_MS + 60_000)

        self.assertEqual(code, 0, log)
        self.assertIn("Could not read OpenDota's hero constants (timed out)", log)
        self.assertEqual(self.hub.document("meta", "heroes"), stored)

    def test_a_hero_fetch_rate_limit_keeps_the_stored_heroes(self):
        self.seed_golden()
        self.assertEqual(self.run_main()[0], 0)
        stored = self.hub.document("meta", "heroes")
        self.opendota.fail_next("/api/heroes", [429] * 8)

        with mock.patch("opendota_client.time.sleep"):
            code, log = self.run_main(published_ms=PUBLISHED_MS + 60_000)

        self.assertEqual(code, 0, log)
        self.assertIn("still answered 429", log)
        self.assertEqual(self.hub.document("meta", "heroes"), stored)

    def test_a_replay_file_is_the_recorded_name_or_null(self):
        self.seed_golden()

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        february = {
            match["match_id"]: match
            for match in self.hub.document(f"matches.{OTHER_PLAYER}", FEBRUARY)["matches"]
        }
        self.assertEqual(
            february[8634561791]["replay_file"], "8634561791_1891250204.dem.bz2"
        )
        self.assertIsNone(february[8634561792]["replay_file"])
        self.assertIn("Published null for 1 recorded replay file name", log)
        january = self.hub.document(f"matches.{OTHER_PLAYER}", JANUARY)["matches"]
        self.assertIsNone(january[0]["replay_file"])
        self.assertIsNone(
            self.hub.document(f"matches.{PLAYER}", JANUARY)["matches"][0]["replay_file"]
        )

    def test_a_replay_moved_off_disk_changes_the_disk_document(self):
        self.seed_golden()
        self.assertEqual(self.run_main()[0], 0)
        self.assertIsNotNone(self.hub.document("meta", "disk"))
        before = self.hub.document("meta", "disk")
        size = next(
            size for match_id, size, _, _ in GOLDEN_STAMPS if match_id == 8634561781
        )
        database = Database(str(self.path))
        try:
            database.update_on_disk_status(8634561781, False)
        finally:
            database.close()

        code, log = self.run_main(published_ms=PUBLISHED_MS + 60_000)

        self.assertEqual(code, 0, log)
        after = self.hub.document("meta", "disk")
        self.assertEqual(after["replays"], before["replays"] - 1)
        self.assertEqual(after["bytes"], before["bytes"] - size)

    def test_wins_and_losses_follow_the_player_slot(self):
        self.seed_golden()

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        self.assertIsNotNone(self.hub.document("meta", "disk"))
        players = {
            entry["player_id"]: entry
            for entry in self.hub.document("meta", "disk")["players"]
        }
        # 8634561783 has radiant_win true and a Dire slot, so it is a loss, and
        # 8634561790 has no result, so it counts in `matches` only.
        self.assertEqual(
            players[PLAYER],
            {
                "player_id": PLAYER,
                "matches": 6,
                "wins": 3,
                "losses": 2,
                "replays": 5,
                "bytes": 192_937_984,
                "bytes_unknown": 1,
            },
        )
        self.assertEqual(
            players[OTHER_PLAYER],
            {
                "player_id": OTHER_PLAYER,
                "matches": 3,
                "wins": 3,
                "losses": 0,
                "replays": 2,
                "bytes": 81_788_928,
                "bytes_unknown": 0,
            },
        )

    def test_a_match_two_players_share_is_indexed_for_each(self):
        now_s = PUBLISHED_MS // 1000
        shared = {
            "match_id": 8_634_563_001,
            "start_time": now_s - 86_400,
            "duration": 2_400,
            "deaths": 2,
            "assists": 3,
            "radiant_win": True,
        }
        matches = [
            dict(shared, player_id=PLAYER, hero_id=1, kills=5, player_slot=0),
            dict(shared, player_id=OTHER_PLAYER, hero_id=2, kills=7, player_slot=128),
        ]
        details = [
            (
                shared["match_id"],
                {"version": None, "replay_url": "http://replay.example/e.dem.bz2"},
            ),
        ]
        seed_database(
            self.path, [(PLAYER, "Arteezy"), (OTHER_PLAYER, "Other")], matches, details
        )

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        entries = {}
        for player_id in (PLAYER, OTHER_PLAYER):
            collection = self.hub.collection(f"matches.{player_id}")
            self.assertEqual(len(collection), 1, player_id)
            (month,) = collection.values()
            entries[player_id] = [
                (entry["match_id"], entry["hero_id"], entry["kills"], entry["win"])
                for entry in month["matches"]
            ]
        self.assertEqual(
            entries,
            {
                PLAYER: [(shared["match_id"], 1, 5, True)],
                OTHER_PLAYER: [(shared["match_id"], 2, 7, False)],
            },
        )
        disk = self.hub.document("meta", "disk")
        self.assertEqual(
            {entry["player_id"]: (entry["matches"], entry["wins"], entry["losses"])
             for entry in disk["players"]},
            {PLAYER: (1, 1, 0), OTHER_PLAYER: (1, 0, 1)},
        )
        self.assertEqual(disk["waiting"], 1)
        summary = self.hub.document("meta", "summary")
        self.assertEqual(
            (summary["indexed_matches"], summary["total_matches"]), (2, 2)
        )

    def test_a_match_past_21_days_is_not_waiting(self):
        now_s = PUBLISHED_MS // 1000
        matches = [
            {
                "player_id": PLAYER,
                "match_id": 8_634_562_001,
                "start_time": now_s - 86_400,
                "duration": 2_400,
                "hero_id": 1,
                "kills": 1,
                "deaths": 2,
                "assists": 3,
                "radiant_win": True,
                "player_slot": 0,
            },
            {
                "player_id": PLAYER,
                "match_id": 8_634_562_002,
                "start_time": now_s - 22 * 86_400,
                "duration": 2_400,
                "hero_id": 2,
                "kills": 2,
                "deaths": 3,
                "assists": 4,
                "radiant_win": True,
                "player_slot": 0,
            },
        ]
        details = [
            (
                8_634_562_001,
                {"version": None, "replay_url": "http://replay.example/c.dem.bz2"},
            ),
            (
                8_634_562_002,
                {"version": None, "replay_url": "http://replay.example/d.dem.bz2"},
            ),
        ]
        seed_database(self.path, [(PLAYER, "Arteezy")], matches, details)

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        self.assertIsNotNone(self.hub.document("meta", "disk"))
        self.assertEqual(self.hub.document("meta", "disk")["waiting"], 1)

    def test_a_null_file_size_counts_as_unknown(self):
        self.seed_golden()

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        self.assertIsNotNone(self.hub.document("meta", "disk"))
        disk = self.hub.document("meta", "disk")
        on_disk = {match_id for match_id, _ in golden_seed()[3]} - {8634561793}
        self.assertEqual(disk["bytes_unknown"], 1)
        self.assertEqual(
            disk["bytes"],
            sum(
                size
                for match_id, size, _, _ in GOLDEN_STAMPS
                if match_id in on_disk and size is not None
            ),
        )

    def test_a_timestamp_publishes_as_its_date(self):
        players, matches, details, downloads, off_disk = golden_seed()
        stamps = tuple(
            (
                match_id,
                size,
                "2026-10-30T05:31:12.123456" if match_id == 8634561781 else downloaded,
                "2026-10-30 12:31:12" if match_id == 8634561781 else verified,
            )
            for match_id, size, downloaded, verified in GOLDEN_STAMPS
        )
        seed_database(self.path, players, matches, details, downloads, off_disk, stamps)

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        self.assertIsNotNone(self.hub.document("meta", "disk"))
        disk = self.hub.document("meta", "disk")
        self.assertEqual(disk["last_download"], "2026-10-30")
        self.assertEqual(disk["last_verified"], "2026-10-30")

    def test_no_replay_on_disk_publishes_zeros_and_nulls(self):
        players, matches, details, _, _ = golden_seed()
        seed_database(self.path, players, matches, details)

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        self.assertIsNotNone(self.hub.document("meta", "disk"))
        disk = self.hub.document("meta", "disk")
        self.assertEqual(disk["replays"], 0)
        self.assertEqual(disk["bytes"], 0)
        self.assertEqual(disk["bytes_unknown"], 0)
        self.assertEqual(disk["waiting"], 0)
        self.assertIsNone(disk["oldest_start"])
        self.assertIsNone(disk["newest_start"])
        self.assertIsNone(disk["last_download"])
        self.assertIsNone(disk["last_verified"])

    def test_a_replay_file_name_ending_in_a_newline_is_null(self):
        invalid = []
        name = "8634561791_1891250204.dem.bz2\n"

        result = publish._replay_file({"on_disk": 1, "filename": name}, invalid)

        self.assertIsNone(result)
        self.assertEqual(invalid, [name])

    def seed_failed_matches(self):
        one, two = 8_700_000_001, 8_700_000_002
        rows = [
            {
                "match_id": match_id,
                "player_id": player_id,
                "start_time": stamp(2024, 3, day),
                "duration": 2_400,
                "hero_id": 2 if match_id == two and player_id == OTHER_PLAYER else 1,
                "kills": 5,
                "deaths": 2,
                "assists": 3,
                "radiant_win": True,
                "player_slot": 128 if match_id == two and player_id == OTHER_PLAYER else 0,
            }
            for match_id, player_id, day in (
                (one, PLAYER, 19),
                (two, PLAYER, 20),
                (two, OTHER_PLAYER, 20),
                (8_700_000_003, OTHER_PLAYER, 18),
            )
        ]
        seed_database(self.path, [(PLAYER, "Arteezy"), (OTHER_PLAYER, "SumaiL")], rows)
        with closing(Database(str(self.path))) as database:
            database.record_download_attempt(one)
            database.record_download_attempt(two)
            database.record_download_attempt(two, "HTTP Error 502: upstream reason")
            self.assertTrue(database.should_retry_download(one))
            self.assertFalse(database.should_retry_download(two))
        return one, two

    def assert_failure_counts(self, total, exhausted):
        for key in ("disk", "summary"):
            with self.subTest(document=key):
                document = self.hub.document("meta", key)
                self.assertEqual(document["failed_downloads"], total)
                self.assertEqual(document["exhausted_retries"], exhausted)

    def test_failures_golden_preserves_shared_and_expired_attempts(self):
        one, two = self.seed_failed_matches()
        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        document = self.hub.document("meta", "failures")
        self.assertIsNotNone(document, "meta/failures was not published")
        self.assertEqual(
            self.hub.documents[("meta", "failures")],
            (GOLDEN / "meta" / "failures.json").read_bytes(),
        )
        self.assertEqual(
            [(entry["match_id"], entry["exhausted"]) for entry in document["failures"]],
            [(two, True), (one, False)],
        )
        self.assert_failure_counts(2, 1)
        paths = self.hub.paths("PUT")
        self.assertLess(paths.index("/api/m/dota-replays/docs/meta/failures"),
                        paths.index("/api/m/dota-replays/docs/meta/summary"))

        with closing(Database(str(self.path))) as database:
            database.record_download(two, "recovered.dem.zst", 123)
            database.clear_download_attempts(two)
        code, log = self.run_main()
        self.assertEqual(code, 0, log)
        self.assertEqual(
            [entry["match_id"] for entry in self.hub.document("meta", "failures")["failures"]],
            [one],
        )
        self.assert_failure_counts(1, 0)
        for player_id in (PLAYER, OTHER_PLAYER):
            collection = f"matches.{player_id}"
            row = next(row for row in self.hub.document(collection, FAILURE_MONTH)["matches"]
                       if row["match_id"] == two)
            self.assertNotIn("download", row)
            self.assertEqual(row["replay_file"], "recovered.dem.zst")

    def test_month_goldens_show_match_retry_state_for_each_tracked_player(self):
        _, shared = self.seed_failed_matches()
        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        collections = [f"matches.{player_id}" for player_id in (PLAYER, OTHER_PLAYER)]
        first, second = [
            self.hub.document(collection, FAILURE_MONTH)["matches"]
            for collection in collections
        ]
        self.assertEqual([first[0]["match_id"], second[0]["match_id"]], [shared, shared])
        self.assertEqual([first[0].get("download"), second[0].get("download")],
                         ["exhausted", "exhausted"])
        self.assertEqual([(first[0]["hero_id"], first[0]["win"]),
                          (second[0]["hero_id"], second[0]["win"])], [(1, True), (2, False)])
        self.assertEqual(first[1]["download"], "failed")
        self.assertNotIn("download", second[1])
        for collection in collections:
            self.assertEqual(
                self.hub.documents[(collection, FAILURE_MONTH)],
                (GOLDEN / collection / f"{FAILURE_MONTH}.json").read_bytes(),
            )

    def test_a_verify_marked_missing_file_omits_the_month_download_field(self):
        failed, _ = self.seed_failed_matches()
        with closing(Database(str(self.path))) as database:
            database.record_download(failed, "now-missing.dem.zst", 123)
            database.update_on_disk_status(failed, False)
        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        match = self.hub.document(f"matches.{PLAYER}", FAILURE_MONTH)["matches"][1]
        self.assertEqual(match["match_id"], failed)
        self.assertIsNone(match["replay_file"])
        self.assertNotIn("download", match)
        entries = self.hub.document("meta", "failures")["failures"]
        self.assertIn(failed, [entry["match_id"] for entry in entries])
        self.assert_failure_counts(2, 1)

    def test_only_fixed_download_error_diagnostics_are_published(self):
        self.seed_one_match_per_month([(1, "One")], months=7)
        errors = [
            None,
            "/dev/null/review-probe.part",
            "HTTP Error 502: synthetic private reason",
            "timed out",
            "<urlopen error timed out>",
            "HTTP Error 600: synthetic private reason",
            "HTTP Error ５０２: synthetic private reason",
        ]
        expected = [None, None, "HTTP 502", "Timeout", "Timeout", None, None]
        first_id = 8_000_000_000
        with closing(Database(str(self.path))) as database:
            for match_id, error in enumerate(errors, first_id):
                database.record_download_attempt(match_id, error)
        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        entries = self.hub.document("meta", "failures")["failures"]
        self.assertEqual({entry["match_id"]: entry["last_error"] for entry in entries},
                         dict(enumerate(expected, first_id)))

    def test_check_rejects_reordered_and_duplicate_failures(self):
        self.seed_failed_matches()
        self.assertEqual(self.run_main()[0], 0)
        code, log = self.run_main("--check")
        self.assertEqual(code, 0, log)
        first, second = self.hub.document("meta", "failures")["failures"]

        for label, failures in (("reordered", [second, first]),
                                 ("duplicate", [first, first, second])):
            with self.subTest(label=label):
                self.hub.replace_document("meta", "failures", {
                    "schema": 1, "failures": failures,
                })
                code, log = self.run_main("--check")
                self.assertEqual(code, 1, log)
                self.assertIn("meta/failures differs", log)

    def test_check_and_publish_distinguish_a_numeric_exhausted_flag(self):
        self.seed_failed_matches()
        self.assertEqual(self.run_main()[0], 0)
        document = self.hub.document("meta", "failures")
        self.assertIs(document["failures"][1]["exhausted"], False)
        document["failures"][1]["exhausted"] = 0
        self.hub.replace_document("meta", "failures", document)

        code, log = self.run_main("--check")
        self.assertEqual(code, 1, log)
        self.assertIn("meta/failures differs", log)
        code, log = self.run_main()
        self.assertEqual(code, 0, log)
        repaired = self.hub.document("meta", "failures")
        self.assertIs(repaired["failures"][1]["exhausted"], False)

    def test_check_and_publish_handle_an_escaped_surrogate_in_stored_failures(self):
        self.seed_failed_matches()
        self.assertEqual(self.run_main()[0], 0)
        slot = ("meta", "failures")
        original = self.hub.documents[slot]
        document = self.hub.document(*slot)
        document["failures"][1]["last_error"] = chr(0xD800)
        # The hub can hold this escaped JSON string even though it has no UTF-8 spelling.
        self.hub.documents[slot] = json.dumps(document).encode("ascii")
        self.assertEqual(self.hub.document(*slot)["failures"][1]["last_error"], chr(0xD800))

        code, log = self.run_main("--check")
        self.assertEqual(code, 1, log)
        self.assertIn("meta/failures differs", log)
        code, log = self.run_main()
        self.assertEqual(code, 0, log)
        self.assertEqual(self.hub.documents[slot], original)

    def test_failure_counts_keep_orphans(self):
        one, two = self.seed_failed_matches()
        with closing(Database(str(self.path))) as database:
            database.conn.execute("DELETE FROM players WHERE player_id = ?", (PLAYER,))
            database.record_download_attempt(8_700_000_004)
        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        entries = self.hub.document("meta", "failures")["failures"]
        self.assertEqual([entry["match_id"] for entry in entries], [two])
        self.assertEqual(entries[0]["player_ids"], [OTHER_PLAYER])
        self.assert_failure_counts(3, 1)

    def test_failures_keep_the_newest_200_matches_with_ascending_id_ties(self):
        first_id = 8_000_000_000
        self.seed_one_match_per_month([(1, "One")], months=201)
        with closing(Database(str(self.path))) as database:
            for match_id in range(first_id, first_id + 201):
                database.record_download_attempt(match_id)
            database.conn.execute(
                "UPDATE matches SET start_time = ? WHERE match_id IN (?, ?)",
                (stamp(2013, 1, 5), first_id, first_id + 1),
            )
            database.conn.commit()
        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        entries = self.hub.document("meta", "failures")["failures"]
        self.assertEqual([entry["match_id"] for entry in entries],
                         [*range(first_id + 200, first_id + 1, -1), first_id])
        self.assert_failure_counts(201, 0)
        oldest_month = self.hub.document("matches.1", "y:798698")["matches"]
        excluded = next(row for row in oldest_month if row["match_id"] == first_id + 1)
        self.assertEqual(excluded["download"], "failed")

    def test_failures_keep_only_the_ordered_prefix_that_fits_the_byte_limit(self):
        player_ids = list(range(1_000_000_000, 1_000_000_128))
        start_time = stamp(2024, 3, 20)
        with closing(Database(str(self.path))) as database:
            database.conn.executemany(
                "INSERT INTO players (player_id, persona_name) VALUES (?, 'Player')",
                [(player_id,) for player_id in player_ids],
            )
            database.conn.executemany(
                "INSERT INTO matches (match_id, player_id, start_time) VALUES (?, ?, ?)",
                [(match_id, player_id, start_time)
                 for match_id in range(1, 201) for player_id in player_ids],
            )
            database.conn.executemany(
                "INSERT INTO download_attempts (match_id, attempt_count) VALUES (?, 2)",
                [(match_id,) for match_id in range(1, 201)],
            )
            database.conn.commit()
            documents, _ = publish.build_index(database.conn, PUBLISHED_MS)

        encoded = documents[("meta", "failures")]
        value = json.loads(encoded)
        entries = value["failures"]
        self.assertGreater(len(entries), 0)
        self.assertLess(len(entries), 200)
        self.assertEqual([entry["match_id"] for entry in entries],
                         list(range(1, len(entries) + 1)))
        self.assertTrue(all(entry["player_ids"] == player_ids for entry in entries))
        self.assertLessEqual(len(encoded), 256 * 1024)
        entries.append(dict(entries[-1], match_id=len(entries) + 1))
        self.assertGreater(len(publish.encode(value)), 256 * 1024)
        for key in ("disk", "summary"):
            document = json.loads(documents[("meta", key)])
            self.assertEqual(document["failed_downloads"], 200)
            self.assertEqual(document["exhausted_retries"], 200)

    def test_the_golden_documents_match_byte_for_byte(self):
        self.seed_golden()

        code, log = self.run_main()

        self.assertEqual(code, 0, log)
        golden = {
            (path.parent.name, path.stem): path.read_bytes()
            for path in GOLDEN.glob("*/*.json")
            if path.stem not in {"failures", FAILURE_MONTH}
        }
        self.assertTrue(golden, "tests/golden holds no documents")
        golden[("meta", "failures")] = b'{"failures":[],"schema":1}'
        self.assertEqual(set(golden), set(self.hub.documents))
        for slot, value in golden.items():
            self.assertEqual(self.hub.documents[slot], value, f"{slot[0]}/{slot[1]}")

    def test_an_unchanged_index_checks_and_a_deletion_fails(self):
        self.seed_golden()
        self.assertEqual(self.run_main()[0], 0)

        code, log = self.run_main("--check")

        self.assertEqual(code, 0, log)
        self.assertIn("The index matches the database", log)

        self.hub.delete_document(f"matches.{PLAYER}", FEBRUARY)

        code, log = self.run_main("--check")

        self.assertEqual(code, 1, log)
        self.assertIn(f"matches.{PLAYER}/{FEBRUARY} is missing from the store", log)

    def test_check_compares_each_matched_replay_file(self):
        self.seed_golden()
        self.assertEqual(self.run_main()[0], 0)
        document = self.hub.document(f"matches.{PLAYER}", FEBRUARY)
        document["matches"][0]["replay_file"] = "8634561781_9999999999.dem.bz2"
        self.hub.replace_document(f"matches.{PLAYER}", FEBRUARY, document)

        code, log = self.run_main("--check")

        self.assertEqual(code, 1, log)
        self.assertIn("replay_file", log)
        self.assertIn("8634561781", log)
        self.assertIn("8634561781_9999999999.dem.bz2", log)


class StoreTimeoutTestCase(unittest.TestCase):
    def test_a_store_read_timeout_is_a_store_error(self):
        silent = _SilentServer()
        self.addCleanup(silent.close)
        store = publish.Store(silent.base_url, TOKEN, timeout=0.1)

        with self.assertRaises(publish.StoreError) as caught:
            store.list("meta")

        self.assertIn("timed out", str(caught.exception))


class FakeHubRulesTestCase(unittest.TestCase):
    """The fake applies the store's rules, not only the publisher's reading."""

    def setUp(self):
        self.hub = FakeHub(token=TOKEN)
        self.addCleanup(self.hub.close)
        self.store = publish.Store(self.hub.base_url, TOKEN)

    def raw(self, method, path, body=None, token=TOKEN, authorization=None):
        request = urllib.request.Request(
            self.hub.base_url + path,
            data=body,
            method=method,
            headers={
                "Authorization": authorization or f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def test_a_value_over_the_limit_answers_413_and_changes_nothing(self):
        value = json.dumps(
            {"x": "a" * (publish.MAX_VALUE - 7)}, separators=(",", ":")
        ).encode()
        self.assertEqual(len(value), publish.MAX_VALUE + 1)

        status, body = self.raw("PUT", "/api/m/dota-replays/docs/c/k", value)

        self.assertEqual(status, 413)
        self.assertIn(b"too-large", body)
        self.assertEqual(self.hub.documents, {})

    def test_a_name_outside_the_pattern_answers_400(self):
        for name in ("bad name", "a/b", "a+b", "x" * 129):
            with self.subTest(name=name[:10]):
                path = f"/api/m/dota-replays/docs/{urllib.parse.quote(name, safe='')}"
                status, body = self.raw("GET", path)
                self.assertEqual(status, 400)
                self.assertIn(b"invalid", body)

    def test_an_escaped_and_a_plain_name_are_the_same_document(self):
        # switchboard's recorded put-escaped-colon and get-plain-colon
        # (tests/contracts/switchboard), on every method.
        escaped = "/api/m/dota-replays/docs/y%3A1/y%3A797597"
        plain = "/api/m/dota-replays/docs/y:1/y:797597"

        self.assertEqual(self.raw("PUT", escaped, b'{"x":1}')[0], 204)
        for path in (escaped, plain):
            self.assertEqual(self.raw("GET", path), (200, b'{"x":1}'), path)
        self.assertEqual(self.raw("PUT", plain, b'{"x":2}')[0], 204)
        self.assertEqual(self.raw("GET", escaped), (200, b'{"x":2}'))
        self.assertEqual(self.raw("DELETE", escaped)[0], 204)
        self.assertEqual(self.raw("GET", plain)[0], 404)

        status, body = self.raw("GET", "/api/m/dota-replays/docs/y%zz1")
        self.assertEqual(status, 400)

    def test_a_body_over_the_limit_as_sent_answers_413(self):
        value = b'{"x": "a"}' + b" " * publish.MAX_VALUE

        status, body = self.raw("PUT", "/api/m/dota-replays/docs/c/k", value)

        self.assertEqual(status, 413)
        self.assertIn(b"too-large", body)
        self.assertEqual(self.hub.documents, {})

    def test_a_value_is_stored_compacted_as_sent(self):
        sent = b'{ "b": 1.50, "a": "caf\\u00e9", "c": [1, 2] }'

        self.assertEqual(self.raw("PUT", "/api/m/dota-replays/docs/c/k", sent)[0], 204)

        self.assertEqual(
            self.raw("GET", "/api/m/dota-replays/docs/c/k"),
            (200, b'{"b":1.50,"a":"caf\\u00e9","c":[1,2]}'),
        )

    def test_a_value_holding_nan_answers_400(self):
        for value in (b'{"x": NaN}', b'{"x": Infinity}'):
            with self.subTest(value=value):
                status, body = self.raw("PUT", "/api/m/dota-replays/docs/c/k", value)
                self.assertEqual(status, 400)
                self.assertIn(b"invalid", body)
        self.assertEqual(self.hub.documents, {})

    def test_a_request_without_a_bearer_token_answers_no_token(self):
        cases = {
            "basic": ("Basic dXNlcjpwYXNz", "no-token"),
            "empty bearer": ("Bearer ", "no-token"),
            "unknown token": ("Bearer sbm_other_token", "invalid-token"),
        }
        for label, (authorization, code) in cases.items():
            with self.subTest(label=label):
                status, body = self.raw(
                    "GET", "/api/m/dota-replays/docs/meta", authorization=authorization
                )
                self.assertEqual(status, 401)
                self.assertEqual(json.loads(body)["code"], code)

    def test_a_list_page_over_200_answers_400(self):
        status, body = self.raw("GET", "/api/m/dota-replays/docs/meta?limit=201")

        self.assertEqual(status, 400)
        self.assertIn(b"invalid", body)

    def test_the_module_quota_counts_collection_key_and_value(self):
        # 63 values of 256 KiB fill 16,515,387 of the module's 16,777,216
        # bytes; the 64th would pass it.
        value = json.dumps(
            {"x": "a" * (publish.MAX_VALUE - 8)}, separators=(",", ":")
        ).encode()
        for number in range(63):
            self.store.put("c", f"k{number:03d}", value)
        self.assertLessEqual(self.hub.size(), 16 * 1024 * 1024)

        with self.assertRaises(publish.StoreError) as caught:
            self.store.put("c", "k063", value)

        self.assertIn("413", str(caught.exception))
        self.assertEqual(len(self.hub.documents), 63)


if __name__ == "__main__":
    unittest.main()
