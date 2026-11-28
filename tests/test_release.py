"""Run the publisher with fake Git and GitHub CLI commands."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
REPO = "simonliu99/dota-replays"
REMOTE = f"https://github.com/{REPO}.git"
MERGE, END, SIDE, TAG_OID = (digit * 40 for digit in "1234")
VERSION, TAG = "1.2.3", "v1.2.3"
REF = f"refs/tags/{TAG}"
NOTES = "### Fixed\n\n- Fixed replay lookup.\n"
CHANGELOG = f"# Changelog\n\n## [{VERSION}]\n\n{NOTES}\n## [1.2.2]\n\nOlder notes.\n"
RELEASE_URL = f"https://github.com/{REPO}/releases/tag/{TAG}"
AUTH = ("-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential")
ANCESTOR = ("git", "merge-base", "--is-ancestor", MERGE, "refs/remotes/origin/master")
PARENTS = ("git", "rev-list", "--parents", "-n", "1", MERGE)
CHANGELOG_READ = ("git", "show", f"{MERGE}:CHANGELOG.md")
REMOTE_TAGS = ("git", *AUTH, "ls-remote", "--tags", "--refs", REMOTE)
LOCAL_TAG = ("git", "for-each-ref", "--format=%(objectname)%09%(refname)", REF)
TAG_TYPE = ("git", "cat-file", "-t", TAG_OID)
TAG_CONTENT = ("git", "cat-file", "tag", TAG_OID)
TAG_FETCH = (
    "git", *AUTH, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
    REMOTE, REF,
)
VIEW = ("gh", "release", "view", TAG, "-R", REPO, "--json", "body,isDraft,name,url")
TAG_WRITE = ("git", "tag", "--annotate", "--no-sign", "--message", VERSION, TAG, MERGE)
PUSH = ("git", *AUTH, "push", "--no-follow-tags", REMOTE, f"{REF}:{REF}")
CREATE = (
    "gh", "release", "create", TAG, "-R", REPO, "--verify-tag", "--title", TAG,
    "--notes-file", "-",
)

FAKE = """\
import json
import os
from pathlib import Path
import sys

root = Path(os.environ["FAKE_ROOT"])
argv = [Path(sys.argv[0]).name, *sys.argv[1:]]
notes = sys.stdin.read() if argv[-2:] == ["--notes-file", "-"] else ""
with (root / "calls").open("a") as stream:
    stream.write(json.dumps([argv, notes]) + "\\n")
for expected, rc, stdout, stderr in json.loads((root / "responses").read_text()):
    if argv == expected:
        sys.stdout.write(stdout)
        sys.stderr.write(stderr)
        sys.exit(rc)
with (root / "unexpected").open("a") as stream:
    stream.write(repr(argv) + "\\n")
sys.exit(99)
"""


def tag_object(merge=MERGE, message=VERSION):
    return (
        f"object {merge}\ntype commit\ntag {TAG}\n"
        f"tagger Release Operator <operator@example.test> 1795824000 +0000\n\n{message}\n"
    )


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        case = tempfile.TemporaryDirectory()
        self.addCleanup(case.cleanup)
        self.root = Path(case.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()
        self.publisher = self.scripts / "release"
        shutil.copy2(ROOT / "scripts" / "release", self.publisher)
        shutil.copy2(ROOT / "scripts" / "release-section.sh", self.scripts)
        (self.root / "CHANGELOG.md").write_text("Working copy without the release section.\n")
        for command in ("git", "gh"):
            fake = self.bin / command
            fake.write_text(f"#!{sys.executable}\n{FAKE}")
            fake.chmod(0o755)
        self.responses = {}
        self.reply(("git", *AUTH, "fetch", "--no-tags", "--no-recurse-submodules", REMOTE,
                    "+refs/heads/master:refs/remotes/origin/master"))
        self.reply(ANCESTOR)
        self.reply(PARENTS, f"{MERGE} {END} {SIDE}\n")
        self.reply(CHANGELOG_READ, CHANGELOG)
        self.reply(REMOTE_TAGS)
        self.reply(LOCAL_TAG)
        self.reply(VIEW, error="release not found\n", code=1)
        self.reply(TAG_WRITE)
        self.reply(PUSH)
        self.reply(CREATE, f"{RELEASE_URL}\n")

    def reply(self, command, output="", error="", code=0):
        self.responses[command] = [code, output, error]

    def run_publish(self, *, version=VERSION, merge=MERGE, end_point=END):
        (self.root / "calls").write_text("")
        (self.root / "responses").write_text(json.dumps(
            [[argv, *reply] for argv, reply in self.responses.items()]
        ))
        result = subprocess.run(
            (sys.executable, str(self.publisher), "publish", version,
             "--merge", merge, "--end-point", end_point),
            cwd=self.bin, stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=30,
            env={"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.root),
                 "FAKE_ROOT": str(self.root), "TMPDIR": str(self.root)},
        )
        unexpected = self.root / "unexpected"
        self.assertFalse(unexpected.exists(), unexpected.read_text() if unexpected.exists() else "")
        self.calls = [json.loads(row) for row in (self.root / "calls").read_text().splitlines()]
        self.writes = [row for row in self.calls if tuple(row[0]) in {TAG_WRITE, PUSH, CREATE}]
        return result

    def assert_refused(self, result, message):
        self.assertNotEqual(result.returncode, 0, "publisher accepted a release it must refuse")
        self.assertIn(message, result.stderr)
        self.assertEqual(self.writes, [])

    def assert_published(self, result, *commands):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"{RELEASE_URL}\n")
        self.assertEqual(self.writes, [
            [list(command), NOTES if command == CREATE else ""] for command in commands
        ])

    def set_local_tag(self, *, kind="tag", content=None):
        self.reply(LOCAL_TAG, f"{TAG_OID}\t{REF}\n")
        self.reply(TAG_TYPE, f"{kind}\n")
        self.reply(TAG_CONTENT, tag_object() if content is None else content)

    def set_remote_tag(self):
        self.reply(REMOTE_TAGS, f"{TAG_OID}\t{REF}\n")
        self.reply(TAG_FETCH)
        self.reply(TAG_TYPE, "tag\n")
        self.reply(TAG_CONTENT, tag_object())

    def test_first_release_uses_only_the_section_at_the_merge(self):
        self.assert_published(self.run_publish(), TAG_WRITE, PUSH, CREATE)

    def test_next_patch_uses_the_latest_tag(self):
        self.reply(REMOTE_TAGS, f"{SIDE}\trefs/tags/v1.2.2\n{END}\trefs/tags/v1.2.1\n")
        self.assert_published(self.run_publish(), TAG_WRITE, PUSH, CREATE)

    def test_keeps_matching_local_tag(self):
        self.set_local_tag()
        self.assert_published(self.run_publish(), PUSH, CREATE)

    def test_keeps_matching_remote_tag_after_a_failed_publish(self):
        self.set_remote_tag()
        self.assert_published(self.run_publish(), CREATE)

    def test_reports_existing_matching_release_without_writing(self):
        self.set_remote_tag()
        self.reply(VIEW, json.dumps({
            "body": NOTES.rstrip(), "isDraft": False, "name": TAG, "url": RELEASE_URL,
        }))
        self.assert_published(self.run_publish())

    def test_refuses_missing_section(self):
        self.reply(CHANGELOG_READ, "## [1.2.2]\n\nOlder notes.\n")
        self.assert_refused(self.run_publish(), "no section for 1.2.3")

    def test_refuses_existing_local_tag_on_another_commit(self):
        self.set_local_tag(content=tag_object(merge=SIDE))
        self.assert_refused(self.run_publish(), f"local tag {TAG} exists")

    def test_refuses_existing_lightweight_local_tag(self):
        self.set_local_tag(kind="commit")
        self.assert_refused(self.run_publish(), f"local tag {TAG} exists")

    def test_refuses_existing_local_tag_with_another_message(self):
        self.set_local_tag(content=tag_object(message="different message"))
        self.assert_refused(self.run_publish(), f"local tag {TAG} exists")

    def test_refuses_existing_remote_tag_on_another_commit(self):
        self.set_remote_tag()
        self.reply(TAG_CONTENT, tag_object(merge=SIDE))
        self.assert_refused(self.run_publish(), f"origin tag {TAG} exists")

    def test_refuses_a_merge_off_master(self):
        self.reply(ANCESTOR, code=1)
        self.assert_refused(self.run_publish(), "not on origin/master")

    def test_refuses_a_non_merge_commit(self):
        self.reply(PARENTS, f"{MERGE} {END}\n")
        self.assert_refused(self.run_publish(), "not a two-parent merge commit")

    def test_refuses_a_wrong_end_point(self):
        self.reply(PARENTS, f"{MERGE} {SIDE} {END}\n")
        self.assert_refused(self.run_publish(), "differs from the approved end point")

    def test_refuses_a_version_that_skips_a_step(self):
        self.reply(REMOTE_TAGS, f"{SIDE}\trefs/tags/v1.2.1\n")
        self.assert_refused(self.run_publish(), "one semver step above v1.2.1")

    def test_refuses_a_malformed_version(self):
        self.assert_refused(self.run_publish(version="01.2.3"), "expected a stable x.y.z version")
        self.assertEqual(self.calls, [])

    def test_refuses_an_abbreviated_merge_sha(self):
        self.assert_refused(self.run_publish(merge=MERGE[:8]), "full 40-character")
        self.assertEqual(self.calls, [])

    def test_refuses_an_existing_release_with_different_notes(self):
        self.set_remote_tag()
        self.reply(VIEW, json.dumps({
            "body": "Different notes.", "isDraft": False, "name": TAG, "url": RELEASE_URL,
        }))
        self.assert_refused(self.run_publish(), "does not match the approved release")

    def test_refuses_an_unreadable_remote_tag_list(self):
        self.reply(REMOTE_TAGS, error="network failed\n", code=128)
        self.assert_refused(self.run_publish(), "network failed")

    def test_stops_before_publication_when_tag_push_fails(self):
        self.reply(PUSH, error="push rejected\n", code=1)
        result = self.run_publish()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("push rejected", result.stderr)
        self.assertEqual(self.writes, [[list(TAG_WRITE), ""], [list(PUSH), ""]])
