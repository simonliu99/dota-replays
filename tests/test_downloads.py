"""Cases for the replay download paths, against a local replay server."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import replay_folder
from database import Database
from dota_replays import DotaReplays
from opendota_client import OpenDotaClient
from tests.support import (
    DAY,
    HOUR,
    ReplayServer,
    WorkingDirectory,
    closed_port,
    daylight_time_began,
    daylight_time_ended,
)

PLAYER_ID = 1
MATCH_ID = 8554321
BZIP2_MAGIC = b"BZh"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
BODY = BZIP2_MAGIC + bytes(value % 256 for value in range(200_000))
# The age a replay's part file reaches before an update removes it. The cases
# keep their own copy of the 4-hour bound (D31-3) instead of importing it, so
# a revision without the cleanup fails at an assertion, not an import.
PART_AGE_BOUND = 4 * HOUR


class ReplayDownloadTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = Database(str(self.root / "dota_replays.db"))
        self.addCleanup(self.db.close)
        self.replay_dir = self.root / "replays"

    def app(self) -> DotaReplays:
        return DotaReplays(
            db=self.db,
            client=OpenDotaClient(base_url=f"http://127.0.0.1:{closed_port()}/api"),
            replay_dir=self.replay_dir,
            wait_for_parse=False,
        )

    def target(self) -> Path:
        return self.replay_dir / f"{MATCH_ID}.dem.bz2"

    def zst_target(self) -> Path:
        return self.replay_dir / f"{MATCH_ID}.dem.zst"

    def part(self) -> Path:
        target = self.target()
        return target.with_name(f"{target.name}.part")

    def match_row(self, match_id: int, age_days: int = 0, age_seconds: int = 0) -> dict:
        return {
            "match_id": match_id,
            "start_time": int(time.time()) - age_days * 86400 - age_seconds,
            "duration": 1200,
            "hero_id": 1,
            "kills": 0,
            "deaths": 0,
            "assists": 0,
            "radiant_win": True,
            "player_slot": 0,
        }

    def seed(self, replay_url: str, age_days: int = 0, age_seconds: int = 0) -> None:
        self.db.upsert_player(PLAYER_ID, "Test Player")
        self.db.insert_matches(
            PLAYER_ID, [self.match_row(MATCH_ID, age_days, age_seconds)]
        )
        self.db.upsert_match_details(
            MATCH_ID,
            {"match_id": MATCH_ID, "version": 21, "replay_url": replay_url},
        )

    def test_download_streams_to_the_file_and_records_its_size(self):
        server = ReplayServer(BODY)
        self.addCleanup(server.close)
        self.seed(f"{server.base_url}/570/{MATCH_ID}.dem.bz2")
        app = self.app()
        run_dir = self.root / "run"
        run_dir.mkdir()

        with WorkingDirectory(run_dir):
            with self.assertLogs("dota_replays", level="INFO") as captured:
                app._download_replays()

        target = self.target()
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), BODY)
        self.assertEqual(target.stat().st_size, len(BODY))
        self.assertFalse(self.part().exists())
        self.assertEqual(os.listdir(run_dir), [])
        downloads = self.db.get_downloads()
        self.assertEqual(
            [(row["match_id"], row["file_size"]) for row in downloads],
            [(MATCH_ID, len(BODY))],
        )
        self.assertEqual(len(server.requests), 1)
        log = "\n".join(captured.output)
        self.assertIn(f"match {MATCH_ID}: {len(BODY)} bytes", log)

    def test_half_a_body_leaves_no_replay_and_the_next_run_finishes(self):
        server = ReplayServer(BODY, truncate_first=True)
        self.addCleanup(server.close)
        self.seed(f"{server.base_url}/570/{MATCH_ID}.dem.bz2")
        app = self.app()

        app._download_replays()

        self.assertFalse(self.target().exists())
        self.assertFalse(self.part().exists())
        self.assertEqual(self.db.get_downloads(), [])
        attempt = self.db.get_download_attempt(MATCH_ID)
        self.assertIsNotNone(attempt)
        self.assertEqual(attempt["attempt_count"], 1)

        app._download_replays()

        self.assertTrue(self.target().is_file())
        self.assertEqual(self.target().read_bytes(), BODY)
        self.assertEqual(
            [row["file_size"] for row in self.db.get_downloads()], [len(BODY)]
        )
        self.assertEqual(len(server.requests), 2)
        self.assertIsNone(self.db.get_download_attempt(MATCH_ID))

    def test_a_match_older_than_21_days_is_not_requested(self):
        server = ReplayServer(BODY)
        self.addCleanup(server.close)
        self.seed(f"{server.base_url}/570/{MATCH_ID}.dem.bz2", age_days=22)
        app = self.app()

        app._download_replays()

        self.assertEqual(server.requests, [])
        self.assertEqual(self.db.get_downloads(), [])
        self.assertFalse(self.target().exists())

    def test_only_a_match_newer_than_the_cutoff_is_requested(self):
        now = int(time.time())
        cutoff = now - 21 * DAY
        server = ReplayServer(BODY)
        self.addCleanup(server.close)
        starts = {MATCH_ID: cutoff - 1, MATCH_ID + 1: cutoff, MATCH_ID + 2: cutoff + 1}
        self.db.upsert_player(PLAYER_ID, "Test Player")
        self.db.insert_matches(
            PLAYER_ID,
            [{**self.match_row(match_id), "start_time": start} for match_id, start in starts.items()],
        )
        for match_id in starts:
            self.db.upsert_match_details(
                match_id,
                {
                    "match_id": match_id,
                    "version": 21,
                    "replay_url": f"{server.base_url}/570/{match_id}.dem.bz2",
                },
            )

        with patch("dota_replays._now", return_value=now):
            self.app()._download_replays()

        self.assertEqual(server.requests, [("GET", f"/570/{MATCH_ID + 2}.dem.bz2")])

    def test_a_match_inside_21_days_across_a_spring_forward_change_is_downloaded(self):
        daylight_time_began(self)
        server = ReplayServer(BODY)
        self.addCleanup(server.close)
        self.seed(
            f"{server.base_url}/570/{MATCH_ID}.dem.bz2",
            age_seconds=21 * DAY - 2 * HOUR,
        )

        self.app()._download_replays()

        self.assertEqual(len(server.requests), 1)
        self.assertEqual(self.target().read_bytes(), BODY)

    def test_a_match_past_21_days_across_a_spring_forward_change_is_not_requested(self):
        daylight_time_began(self)
        server = ReplayServer(BODY)
        self.addCleanup(server.close)
        self.seed(
            f"{server.base_url}/570/{MATCH_ID}.dem.bz2",
            age_seconds=21 * DAY + 2 * HOUR,
        )

        self.app()._download_replays()

        self.assertEqual(server.requests, [])
        self.assertFalse(self.target().exists())

    def test_a_match_past_21_days_across_a_fall_back_change_is_not_requested(self):
        daylight_time_ended(self)
        server = ReplayServer(BODY)
        self.addCleanup(server.close)
        self.seed(
            f"{server.base_url}/570/{MATCH_ID}.dem.bz2",
            age_seconds=21 * DAY + 2 * HOUR,
        )

        self.app()._download_replays()

        self.assertEqual(server.requests, [])
        self.assertFalse(self.target().exists())

    def test_two_failed_attempts_stop_the_download_until_a_forced_retry(self):
        server = ReplayServer(BODY, status=503)
        self.addCleanup(server.close)
        self.seed(f"{server.base_url}/570/{MATCH_ID}.dem.bz2")
        app = self.app()

        app._download_replays()
        app._download_replays()
        self.assertEqual(len(server.requests), 2)
        self.assertEqual(self.db.get_download_attempt(MATCH_ID)["attempt_count"], 2)

        server.status = 200
        app._download_replays()
        self.assertEqual(len(server.requests), 2)
        self.assertFalse(self.target().exists())

        app._download_replays(force_retry=True)
        self.assertEqual(len(server.requests), 3)
        self.assertEqual(self.target().read_bytes(), BODY)

    def test_an_odd_replay_url_records_no_download(self):
        for url_end in ("570/", "570/.."):
            with self.subTest(url_end=url_end):
                server = ReplayServer(BODY)
                self.addCleanup(server.close)
                self.seed(f"{server.base_url}/{url_end}")
                app = self.app()

                app._download_replays()

                self.assertEqual(self.db.get_downloads(), [])
                self.assertEqual(server.requests, [])
                attempt = self.db.get_download_attempt(MATCH_ID)
                self.assertIn("unexpected replay URL name", attempt["last_error"])
                self.db.clear_download_attempts(MATCH_ID)

    def test_verify_marks_a_missing_or_wrong_sized_replay_off_disk(self):
        server = ReplayServer(BODY)
        self.addCleanup(server.close)
        self.seed(f"{server.base_url}/570/{MATCH_ID}.dem.bz2")
        other = MATCH_ID + 1
        self.db.insert_matches(PLAYER_ID, [self.match_row(other)])
        app = self.app()
        self.target().write_bytes(BODY)
        for match_id in (MATCH_ID, other):
            self.db.record_download(match_id, f"{match_id}.dem.bz2", len(BODY))

        app.verify_downloads()

        self.assertEqual(
            {row["match_id"]: row["on_disk"] for row in self.db.get_downloads()},
            {MATCH_ID: 1, other: 0},
        )

        for label, body in (("truncated", BODY[:1000]), ("empty", b"")):
            with self.subTest(label=label):
                self.target().write_bytes(body)

                app.verify_downloads()

                self.assertEqual(
                    {row["match_id"]: row["on_disk"] for row in self.db.get_downloads()},
                    {MATCH_ID: 0, other: 0},
                )
        self.assertEqual(server.requests, [])

    def test_redownload_writes_a_part_file_before_renaming(self):
        server = ReplayServer(BODY, truncate_first=True)
        self.addCleanup(server.close)
        filename = f"{MATCH_ID}.dem.bz2"
        self.seed(f"{server.base_url}/570/{filename}")
        self.db.record_download(MATCH_ID, filename, len(BODY))
        app = self.app()

        app.verify_downloads(redownload=True)

        self.assertFalse(self.target().exists())
        self.assertFalse(self.part().exists())

        app.verify_downloads(redownload=True)

        self.assertTrue(self.target().is_file())
        self.assertEqual(self.target().read_bytes(), BODY)
        self.assertEqual(
            [row["file_size"] for row in self.db.get_downloads()], [len(BODY)]
        )

    def test_a_zstd_body_at_a_bz2_url_is_stored_as_dem_zst(self):
        body = ZSTD_MAGIC + b"a zstd body"
        server = ReplayServer(body)
        self.addCleanup(server.close)
        self.seed(f"{server.base_url}/570/{MATCH_ID}.dem.bz2")
        app = self.app()

        app._download_replays()

        self.assertTrue(self.zst_target().is_file())
        self.assertEqual(self.zst_target().read_bytes(), body)
        self.assertFalse(self.target().exists())
        self.assertFalse(self.part().exists())
        self.assertEqual(
            [row["filename"] for row in self.db.get_downloads()],
            [f"{MATCH_ID}.dem.zst"],
        )
        self.assertEqual(len(server.requests), 1)

    def test_an_unknown_body_leaves_no_replay_and_records_an_attempt(self):
        server = ReplayServer(b"<html>not a replay</html>")
        self.addCleanup(server.close)
        self.seed(f"{server.base_url}/570/{MATCH_ID}.dem.bz2")
        app = self.app()

        app._download_replays()

        self.assertEqual(os.listdir(self.replay_dir), [])
        self.assertEqual(self.db.get_downloads(), [])
        attempt = self.db.get_download_attempt(MATCH_ID)
        self.assertIsNotNone(attempt)
        self.assertEqual(attempt["attempt_count"], 1)
        self.assertIn("unknown replay format", attempt["last_error"])

    def test_a_content_encoded_response_is_refused(self):
        server = ReplayServer(BODY, content_encoding="zstd")
        self.addCleanup(server.close)
        self.seed(f"{server.base_url}/570/{MATCH_ID}.dem.bz2")
        app = self.app()

        app._download_replays()

        self.assertEqual(os.listdir(self.replay_dir), [])
        self.assertEqual(self.db.get_downloads(), [])
        attempt = self.db.get_download_attempt(MATCH_ID)
        self.assertIsNotNone(attempt)
        self.assertIn("unexpected Content-Encoding", attempt["last_error"])

    def test_redownload_stores_a_zstd_body_as_dem_zst(self):
        body = ZSTD_MAGIC + b"a zstd body"
        server = ReplayServer(body)
        self.addCleanup(server.close)
        filename = f"{MATCH_ID}.dem.bz2"
        self.seed(f"{server.base_url}/570/{filename}")
        self.db.record_download(MATCH_ID, filename, len(body))
        app = self.app()

        app.verify_downloads(redownload=True)

        self.assertTrue(self.zst_target().is_file())
        self.assertEqual(self.zst_target().read_bytes(), body)
        self.assertFalse(self.target().exists())
        self.assertEqual(
            [row["filename"] for row in self.db.get_downloads()],
            [f"{MATCH_ID}.dem.zst"],
        )
        self.assertEqual(len(server.requests), 1)

    def test_a_dem_zst_already_on_disk_is_recorded_without_a_request(self):
        server = ReplayServer(ZSTD_MAGIC + b"a zstd body")
        self.addCleanup(server.close)
        self.seed(f"{server.base_url}/570/{MATCH_ID}.dem.bz2")
        app = self.app()
        body = ZSTD_MAGIC + b"already here"
        self.zst_target().write_bytes(body)

        app._download_replays()

        self.assertEqual(server.requests, [])
        self.assertEqual(
            [(row["filename"], row["file_size"]) for row in self.db.get_downloads()],
            [(f"{MATCH_ID}.dem.zst", len(body))],
        )

    def test_a_dem_bz2_already_on_disk_is_recorded_without_a_request(self):
        server = ReplayServer(BODY)
        self.addCleanup(server.close)
        self.seed(f"{server.base_url}/570/{MATCH_ID}.dem.bz2")
        app = self.app()
        body = BZIP2_MAGIC + b"already here"
        self.target().write_bytes(body)

        app._download_replays()

        self.assertEqual(server.requests, [])
        self.assertEqual(self.target().read_bytes(), body)
        self.assertEqual(
            [(row["filename"], row["file_size"]) for row in self.db.get_downloads()],
            [(f"{MATCH_ID}.dem.bz2", len(body))],
        )

    def test_scan_registers_dem_zst_files(self):
        other_match = MATCH_ID + 1
        self.seed(f"http://replay.invalid/570/{MATCH_ID}.dem.bz2")
        self.db.insert_matches(PLAYER_ID, [self.match_row(other_match)])
        self.db.upsert_match_details(
            other_match,
            {
                "match_id": other_match,
                "version": 21,
                "replay_url": "http://replay.invalid/570/abcd_205.dem.bz2",
            },
        )
        app = self.app()
        self.zst_target().write_bytes(ZSTD_MAGIC + b"one")
        (self.replay_dir / "abcd_205.dem.zst").write_bytes(ZSTD_MAGIC + b"two")

        app.scan_replay_directory()

        self.assertEqual(
            {row["match_id"]: row["filename"] for row in self.db.get_downloads()},
            {MATCH_ID: f"{MATCH_ID}.dem.zst", other_match: "abcd_205.dem.zst"},
        )


class StalePartTestCase(unittest.TestCase):
    """Cases for the part files a stopped download leaves in the replay folder.

    Every case runs against a fixed clock and sets each seeded file's own
    modification time, a symlink's without following it.
    """

    # A match whose replay name differs from every seeded part: the old
    # revision already overwrites and renames the part of a match it downloads.
    ELIGIBLE_NAME = f"{MATCH_ID}_9.dem.bz2"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = Database(str(self.root / "dota_replays.db"))
        self.addCleanup(self.db.close)
        self.replay_dir = self.root / "replays"
        self.replay_dir.mkdir()
        self.now = int(time.time())

    def app(self) -> DotaReplays:
        return DotaReplays(
            db=self.db,
            client=OpenDotaClient(base_url=f"http://127.0.0.1:{closed_port()}/api"),
            replay_dir=self.replay_dir,
            wait_for_parse=False,
        )

    def age(self, path: Path, seconds: int) -> None:
        stamp = self.now - seconds
        os.utime(path, (stamp, stamp), follow_symlinks=False)

    def seed_file(self, path: Path, body: bytes = b"partial", seconds: int = 2 * DAY) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        self.age(path, seconds)
        return path

    def seed_eligible_match(self) -> ReplayServer:
        server = ReplayServer(BODY)
        self.addCleanup(server.close)
        self.db.upsert_player(PLAYER_ID, "Test Player")
        self.db.insert_matches(
            PLAYER_ID,
            [
                {
                    "match_id": MATCH_ID,
                    "start_time": self.now,
                    "duration": 1200,
                    "hero_id": 1,
                    "kills": 0,
                    "deaths": 0,
                    "assists": 0,
                    "radiant_win": True,
                    "player_slot": 0,
                }
            ],
        )
        self.db.upsert_match_details(
            MATCH_ID,
            {
                "match_id": MATCH_ID,
                "version": 21,
                "replay_url": f"{server.base_url}/570/{self.ELIGIBLE_NAME}",
            },
        )
        return server

    def run_downloads(self, now: int | None = None) -> list:
        """Run one update's downloads at the fixed clock; return its log records."""
        with patch("dota_replays._now", return_value=self.now if now is None else now):
            with self.assertLogs("dota_replays", level="INFO") as captured:
                self.app()._download_replays()
        return captured.records

    def warnings(self, records: list) -> list[str]:
        return [record.getMessage() for record in records if record.levelname == "WARNING"]

    def messages(self, records: list) -> str:
        return "\n".join(record.getMessage() for record in records)

    def test_a_stale_part_is_removed_and_the_folder_check_passes(self):
        bz2_part = self.seed_file(self.replay_dir / "5_1.dem.bz2.part")
        zst_part = self.seed_file(self.replay_dir / "6_2.dem.zst.part")

        records = self.run_downloads()

        self.assertFalse(bz2_part.exists())
        self.assertFalse(zst_part.exists())
        log = self.messages(records)
        self.assertIn("Removed stale part file 5_1.dem.bz2.part", log)
        self.assertIn("Removed stale part file 6_2.dem.zst.part", log)
        with patch.dict(os.environ, {"DOTA_REPLAY_DIR": str(self.replay_dir)}):
            with self.assertLogs("replay_folder", level="INFO"):
                self.assertEqual(replay_folder.main(), 0)

    def test_a_completed_replay_is_never_removed(self):
        bz2 = self.seed_file(self.replay_dir / "6_2.dem.bz2", BZIP2_MAGIC + b"bz2")
        zst = self.seed_file(self.replay_dir / "7_3.dem.zst", ZSTD_MAGIC + b"zst")
        part = self.seed_file(self.replay_dir / "6_2.dem.bz2.part")

        self.run_downloads()

        self.assertTrue(bz2.is_file())
        self.assertEqual(bz2.read_bytes(), BZIP2_MAGIC + b"bz2")
        self.assertTrue(zst.is_file())
        self.assertEqual(zst.read_bytes(), ZSTD_MAGIC + b"zst")
        self.assertFalse(part.exists())

    def test_a_symlink_or_folder_named_as_a_part_is_never_removed(self):
        # The targets are aged too: a cleanup that follows a link reads the
        # target's time, so a fresh target would hide that fault.
        outside = self.seed_file(self.root / "outside.bin", b"outside")
        replay = self.seed_file(self.replay_dir / "8_4.dem.bz2", BZIP2_MAGIC + b"replay")
        link_out = self.replay_dir / "7_3.dem.bz2.part"
        link_out.symlink_to(outside)
        self.age(link_out, 2 * DAY)
        link_in = self.replay_dir / "8_4.dem.bz2.part"
        link_in.symlink_to(replay)
        self.age(link_in, 2 * DAY)
        folder = self.replay_dir / "9_5.dem.bz2.part"
        folder.mkdir()
        self.age(folder, 2 * DAY)
        control = self.seed_file(self.replay_dir / "4_0.dem.bz2.part")

        self.run_downloads()

        self.assertFalse(control.exists())
        self.assertTrue(link_out.is_symlink())
        self.assertTrue(link_in.is_symlink())
        self.assertEqual(outside.read_bytes(), b"outside")
        self.assertEqual(replay.read_bytes(), BZIP2_MAGIC + b"replay")
        self.assertTrue(folder.is_dir())

    def test_a_part_outside_the_top_level_or_of_another_name_is_kept(self):
        kept = [
            self.root / "5_1.dem.bz2.part",
            self.replay_dir / "db-backups" / "5_1.dem.bz2.part",
            self.replay_dir / "sub" / "5_1.dem.bz2.part",
            self.replay_dir / "notes.part",
            self.replay_dir / "5_1.dem.part",
            self.replay_dir / "5_1.dem.bz2.part.part",
            self.replay_dir / ".5_1.dem.bz2.part",
        ]
        for path in kept:
            self.seed_file(path, path.name.encode())
        control = self.seed_file(self.replay_dir / "4_0.dem.bz2.part")

        self.run_downloads()

        self.assertFalse(control.exists())
        for path in kept:
            self.assertTrue(path.is_file(), path)
            self.assertEqual(path.read_bytes(), path.name.encode(), path)

    def test_a_part_still_being_written_is_kept(self):
        part = self.seed_file(
            self.replay_dir / "5_1.dem.bz2.part", seconds=PART_AGE_BOUND - 60
        )

        records = self.run_downloads()

        self.assertTrue(part.exists())
        self.assertIn("Kept recent part file 5_1.dem.bz2.part", self.messages(records))

        # 120 s later the part is past the 4-hour bound, not a looser one.
        self.run_downloads(now=self.now + 120)

        self.assertFalse(part.exists())

    def test_the_cleanup_runs_before_an_eligible_download(self):
        server = self.seed_eligible_match()
        part = self.seed_file(self.replay_dir / "5_1.dem.bz2.part")

        self.run_downloads()

        self.assertFalse(part.exists())
        self.assertEqual((self.replay_dir / self.ELIGIBLE_NAME).read_bytes(), BODY)
        self.assertEqual(len(server.requests), 1)

    def test_a_part_that_cannot_be_removed_does_not_stop_the_run(self):
        self.seed_eligible_match()
        parts = [
            self.seed_file(self.replay_dir / "5_1.dem.bz2.part"),
            self.seed_file(self.replay_dir / "6_2.dem.bz2.part"),
        ]
        real_unlink = os.unlink
        calls = []

        # The first call fails, not a named file: scandir order is not fixed.
        def unlink(path, *args, **kwargs):
            calls.append(path)
            if len(calls) == 1:
                raise PermissionError(13, "Permission denied")
            return real_unlink(path, *args, **kwargs)

        with patch("dota_replays.os.unlink", side_effect=unlink):
            records = self.run_downloads()

        left = [part for part in parts if part.exists()]
        self.assertEqual(len(left), 1)
        warnings = self.warnings(records)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn(left[0].name, warnings[0])
        self.assertEqual((self.replay_dir / self.ELIGIBLE_NAME).read_bytes(), BODY)

    def test_a_folder_that_cannot_be_scanned_does_not_stop_the_run(self):
        self.seed_eligible_match()

        with patch(
            "dota_replays.os.scandir",
            side_effect=PermissionError(13, "Permission denied"),
        ):
            try:
                records = self.run_downloads()
            except OSError as error:
                self.fail(f"the scan's error stopped the downloads: {error}")

        warnings = self.warnings(records)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertEqual((self.replay_dir / self.ELIGIBLE_NAME).read_bytes(), BODY)


if __name__ == "__main__":
    unittest.main()
