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
REPO = "github.com/simonliu99/dota-replays"
REMOTE = f"https://{REPO}.git"
MERGE, END, SIDE, TAG_OID, OTHER_TAG, MASTER_TIP = (digit * 40 for digit in "123456")
VERSION, TAG = "1.2.3", "v1.2.3"
REF = f"refs/tags/{TAG}"
NOTES = "### Fixed\n\n- Fixed replay lookup.\n"
CHANGELOG = f"# Changelog\n\n## [{VERSION}]\n\n{NOTES}\n## [1.2.2]\n\nOlder notes.\n"
RELEASE_URL = f"https://{REPO}/releases/tag/{TAG}"
AUTH = ("-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential")
ANCESTOR = ("git", "merge-base", "--is-ancestor", MERGE, "refs/remotes/origin/master")
MASTER_FETCH = (
    "git", *AUTH, "fetch", "--no-tags", "--no-recurse-submodules", REMOTE,
    "+refs/heads/master:refs/remotes/origin/master",
)
MASTER_HISTORY = ("git", "rev-list", "--first-parent", "refs/remotes/origin/master")
PARENTS = ("git", "rev-list", "--parents", "-n", "1", MERGE)
CHANGELOG_READ = ("git", "show", f"{MERGE}:CHANGELOG.md")
REMOTE_TAGS = ("git", *AUTH, "ls-remote", "--tags", "--refs", REMOTE)
REMOTE_TAG_RECHECK = (*REMOTE_TAGS, REF)
LOCAL_TAG = ("git", "for-each-ref", "--format=%(objectname)%09%(refname)", REF)
TAG_TYPE = ("git", "cat-file", "-t", TAG_OID)
TAG_CONTENT = ("git", "cat-file", "tag", TAG_OID)
OLD_TAG_FETCH = (
    "git", *AUTH, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
    REMOTE, REF,
)
TAG_FETCH = (
    "git", *AUTH, "fetch", "--porcelain", "--verbose", "--no-tags", "--no-recurse-submodules",
    REMOTE, REF,
)
READ_LOCAL_TAG_OID = ("git", "rev-parse", "--verify", REF)
VIEW = ("gh", "release", "view", TAG, "-R", REPO, "--json", "body,isDraft,name,url")
TAG_WRITE = ("git", "tag", "--annotate", "--no-sign", "--message", VERSION, TAG, MERGE)
PUSH = ("git", *AUTH, "push", "--no-follow-tags", REMOTE, f"{TAG_OID}:{REF}")
CREATE = (
    "gh", "release", "create", TAG, "-R", REPO, "--verify-tag", "--title", TAG,
    "--notes-file", "-",
)

# The fake understands the earlier forms too. Its log keeps the received
# arguments intact so tests can assert behavior on either implementation.
OLD_VIEW = (*VIEW[:5], "simonliu99/dota-replays", *VIEW[6:])
OLD_CREATE = (*CREATE[:5], "simonliu99/dota-replays", *CREATE[6:])
OLD_PUSH = (*PUSH[:-1], f"{REF}:{REF}")
WRITES = {TAG_WRITE, PUSH, CREATE, OLD_PUSH, OLD_CREATE}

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
        self.reply(MASTER_FETCH)
        self.reply(ANCESTOR)
        self.reply(MASTER_HISTORY, f"{MERGE}\n{END}\n")
        self.reply(PARENTS, f"{MERGE} {END} {SIDE}\n")
        self.reply(CHANGELOG_READ, CHANGELOG)
        self.reply(REMOTE_TAGS)
        self.reply(REMOTE_TAG_RECHECK, f"{TAG_OID}\t{REF}\n")
        self.reply(LOCAL_TAG)
        self.reply(READ_LOCAL_TAG_OID, f"{TAG_OID}\n")
        self.reply(TAG_TYPE, "tag\n")
        self.reply(TAG_CONTENT, tag_object())
        self.reply(VIEW, error="release not found\n", code=1)
        self.reply(TAG_WRITE)
        self.reply(PUSH)
        self.reply(CREATE, f"{RELEASE_URL}\n")

    def reply(self, command, output="", error="", code=0):
        self.responses[command] = [code, output, error]
        old_form = {VIEW: OLD_VIEW, CREATE: OLD_CREATE, PUSH: OLD_PUSH, TAG_FETCH: OLD_TAG_FETCH}
        if command in old_form:
            self.responses[old_form[command]] = [code, output, error]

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
                 "FAKE_ROOT": str(self.root), "TMPDIR": str(self.root),
                 "GH_HOST": "github.example.test"},
        )
        unexpected = self.root / "unexpected"
        self.assertFalse(unexpected.exists(), unexpected.read_text() if unexpected.exists() else "")
        self.calls = [json.loads(row) for row in (self.root / "calls").read_text().splitlines()]
        self.writes = [row for row in self.calls if tuple(row[0]) in WRITES]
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

    def set_remote_tag(self, fetched_oid=TAG_OID):
        self.reply(REMOTE_TAGS, f"{TAG_OID}\t{REF}\n")
        self.reply(TAG_FETCH, f"* {'0' * 40} {fetched_oid} FETCH_HEAD\n")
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
        self.assertEqual([tuple(argv) for argv, _ in self.calls], [
            MASTER_FETCH, MASTER_HISTORY, PARENTS, CHANGELOG_READ, REMOTE_TAGS,
            LOCAL_TAG, TAG_FETCH, TAG_TYPE, TAG_CONTENT, VIEW, REMOTE_TAG_RECHECK, CREATE,
        ])

    def set_existing_release(self):
        self.reply(VIEW, json.dumps({
            "body": NOTES.rstrip(), "isDraft": False, "name": TAG, "url": RELEASE_URL,
        }))

    def test_reports_existing_matching_release_without_writing(self):
        self.set_remote_tag()
        self.set_existing_release()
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

    def test_refuses_if_the_listed_tag_differs_from_the_fetched_tag(self):
        self.set_remote_tag(fetched_oid=OTHER_TAG)
        self.reply(("git", "cat-file", "-t", OTHER_TAG), "tag\n")
        self.reply(("git", "cat-file", "tag", OTHER_TAG), tag_object(merge=SIDE))
        for matching_release in (False, True):
            with self.subTest(matching_release=matching_release):
                if matching_release:
                    self.set_existing_release()
                result = self.run_publish()
                self.assert_refused(result, "changed between listing and fetch")
                self.assertEqual(result.stdout, "")

    def test_refuses_if_the_remote_tag_changes_before_creation(self):
        self.set_remote_tag()
        self.reply(REMOTE_TAG_RECHECK, f"{OTHER_TAG}\t{REF}\n")
        self.assert_refused(self.run_publish(), "changed before publication")

    def test_refuses_if_the_remote_tag_changes_before_returning_a_release(self):
        self.set_remote_tag()
        self.set_existing_release()
        self.reply(REMOTE_TAG_RECHECK, f"{OTHER_TAG}\t{REF}\n")
        result = self.run_publish()
        self.assert_refused(result, "changed before publication")
        self.assertEqual(result.stdout, "")

    def test_checks_the_pushed_object_before_creating_a_release(self):
        self.reply(REMOTE_TAG_RECHECK, f"{OTHER_TAG}\t{REF}\n")
        result = self.run_publish()
        self.assertNotEqual(result.returncode, 0, "publisher accepted an unexpected remote tag")
        self.assertIn("changed before publication", result.stderr)
        self.assertEqual(self.writes, [[list(TAG_WRITE), ""], [list(PUSH), ""]])

    def test_names_github_com_in_the_release_lookup_and_creation(self):
        result = self.run_publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        gh_calls = [tuple(argv) for argv, _ in self.calls if argv[0] == "gh"]
        self.assertEqual(gh_calls, [VIEW, CREATE])

    def test_checks_all_guards_before_publishing_the_first_release(self):
        result = self.run_publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([tuple(argv) for argv, _ in self.calls], [
            MASTER_FETCH, MASTER_HISTORY, PARENTS, CHANGELOG_READ, REMOTE_TAGS,
            LOCAL_TAG, VIEW, TAG_WRITE, READ_LOCAL_TAG_OID, TAG_TYPE, TAG_CONTENT,
            PUSH, REMOTE_TAG_RECHECK, CREATE,
        ])

    def test_refuses_existing_remote_tag_on_another_commit(self):
        self.set_remote_tag()
        self.reply(TAG_CONTENT, tag_object(merge=SIDE))
        self.assert_refused(self.run_publish(), f"origin tag {TAG} exists")

    def test_refuses_a_merge_off_master(self):
        self.reply(ANCESTOR, code=1)
        self.reply(MASTER_HISTORY, f"{MASTER_TIP}\n{END}\n")
        self.assert_refused(self.run_publish(), "not on origin/master")

    def test_refuses_a_topic_merge_reachable_through_a_second_parent(self):
        # The later integration merge has the candidate as its second parent.
        # END is the first parent of both merges, so the topic merge is
        # reachable from master with an otherwise valid endpoint and section.
        self.reply(ANCESTOR)
        self.reply(MASTER_HISTORY, f"{MASTER_TIP}\n{END}\n")
        self.assert_refused(self.run_publish(), "not on origin/master's first-parent history")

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
