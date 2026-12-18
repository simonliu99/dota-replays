"""Cases for scripts/sequence, the repository's one copy of the suite run.

Each case builds a small repository that holds the script, the child runner,
and test fixtures, commits it, and runs the script by its path so
the shebang's interpreter discovery is the thing under test. Every run builds
its environment from nothing, so a record or a variable of the outer job never
reaches a fixture.
"""

import hashlib
import os
import platform
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEQUENCE = ROOT / "scripts" / "sequence"
HELPER = ROOT / "scripts" / "lib" / "run_queue_progress.py"
RUNNER = ROOT / "tests" / "sequence_runner.py"
GUARD = ROOT / "tests" / "test_stdlib_only.py"
GIT = shutil.which("git")
AUDIT_RESULT = "dependency audit: 0 third-party packages to audit"
GUARD_DESCRIPTION = (
    "test_no_source_imports_a_module_outside_the_standard_library "
    "(tests.test_stdlib_only.TestStandardLibraryOnly."
    "test_no_source_imports_a_module_outside_the_standard_library)"
)
GUARD_SUCCESS = f"{GUARD_DESCRIPTION} ... ok"

PASSING = """\
import os
import subprocess
import sys
import unittest

import fixture_root
from tests import support


class Fixture(unittest.TestCase):
    def test_passes(self):
        self.assertEqual((fixture_root.VALUE, support.VALUE), (3, 5))
        self.assertEqual(os.environ.get("PYTHON_COLORS"), "0")
        result = subprocess.check_output([sys.executable, "scripts/fixture-tool"], timeout=10)
        self.assertEqual(result.strip(), b"7")

    @unittest.skip("the fixture skips this one")
    def test_skipped(self):
        pass
"""

FORGED_SUCCESS = f"""\
import unittest


class Fixture(unittest.TestCase):
    def test_prints_the_guard_success_row(self):
        print()
        print({GUARD_SUCCESS!r}, flush=True)
"""

SKIPPED_GUARD = """\
import unittest


class TestStandardLibraryOnly(unittest.TestCase):
    @unittest.skip("the guard did not run")
    def test_no_source_imports_a_module_outside_the_standard_library(self):
        self.fail("a skipped guard should never run")
"""

FAILING = """\
import unittest


class Fixture(unittest.TestCase):
    def test_fails(self):
        self.assertEqual(1, 2)

    def test_errors(self):
        raise RuntimeError("the fixture raises")
"""

HANGING_READY = "hanging fixture ready"
HANGING = f"""\
import threading
import unittest


class Fixture(unittest.TestCase):
    def test_hangs(self):
        print("\\n" + {HANGING_READY!r}, flush=True)
        # Bounded, so a run whose timer never fires still ends by itself.
        threading.Event().wait(120)
"""

NESTED_FAILURE = '''\
import unittest

NESTED = (
    "\\nSlowest test durations\\n"
    + "-" * 70
    + "\\n0.001s     test_inner (inner.Inner.test_inner)\\n\\n"
    + "-" * 70
    + "\\nRan 5 tests in 0.001s\\n\\nOK (skipped=4)\\n"
)


class Fixture(unittest.TestCase):
    def test_fails_with_nested_output(self):
        self.fail(NESTED)
'''


def tokens(line):
    """Return a record's key=value tokens; detail= and verdict= end the line."""
    fields = {}
    for token in line.split():
        if token.startswith("detail=") or token.startswith("verdict="):
            break
        key, _, value = token.partition("=")
        if key and value:
            fields[key] = value
    return fields


class SequenceTestCase(unittest.TestCase):
    """A fixture repository and the runs scripts/sequence makes in it."""

    HANG_GUARD = 60

    def setUp(self):
        if not GIT:
            self.fail("git is not on PATH")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.make_bin(("python3.13",))
        self.progress = self.root / "progress"
        self.progress.write_text("", encoding="utf-8")
        self.repo = self.root / "repo"
        self.repo.mkdir()

    def make_bin(self, names):
        """Return a new directory holding git and the named interpreters."""
        self.binaries = getattr(self, "binaries", 0) + 1
        directory = self.root / ("bin-%d" % self.binaries)
        directory.mkdir()
        (directory / "git").symlink_to(GIT)
        for name in names:
            (directory / name).symlink_to(sys.executable)
        return directory

    def env(self, bin_dir):
        """Return an environment built from nothing for one run."""
        return {
            "HOME": str(self.home),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "PATH": str(bin_dir),
            "PYTHON_COLORS": "1",
            "RUN_QUEUE_PROGRESS": str(self.progress),
        }

    def git(self, *arguments):
        """Run git in the fixture repository."""
        return subprocess.run(
            [str(self.bin / "git")] + list(arguments),
            cwd=str(self.repo),
            env=self.env(self.bin),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
            timeout=self.HANG_GUARD,
        )

    def build(self, module=None, *, include_guard=True, extra_sources=None):
        """Commit the fixtures, optionally with the actual import guard."""
        (self.repo / "scripts" / "lib").mkdir(parents=True)
        shutil.copy2(SEQUENCE, self.repo / "scripts" / "sequence")
        shutil.copy2(HELPER, self.repo / "scripts" / "lib" / "run_queue_progress.py")
        shutil.copy2(ROOT / ".gitignore", self.repo / ".gitignore")
        (self.repo / "tests").mkdir()
        shutil.copy2(ROOT / "tests" / "__init__.py", self.repo / "tests" / "__init__.py")
        shutil.copy2(RUNNER, self.repo / "tests" / RUNNER.name)
        if include_guard:
            shutil.copy2(GUARD, self.repo / "tests" / GUARD.name)
        (self.repo / "fixture_root.py").write_text("VALUE = 3\n", encoding="utf-8")
        (self.repo / "tests" / "support.py").write_text("VALUE = 5\n", encoding="utf-8")
        (self.repo / "scripts" / "fixture_sibling.py").write_text("VALUE = 7\n", encoding="utf-8")
        (self.repo / "scripts" / "fixture-tool").write_text(
            "#!/usr/bin/env -S python3 -B\nfrom fixture_sibling import VALUE\nprint(VALUE)\n",
            encoding="utf-8",
        )
        if module is not None:
            (self.repo / "tests" / "test_z_fixture.py").write_text(module, encoding="utf-8")
        for name, source in (extra_sources or {}).items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fixture:
                fixture.write(source)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid",
                 "commit", "-q", "-m", "fixture")
        return self.repo

    def start(self, arguments, bin_dir=None):
        """Start the script in its own process group."""
        return subprocess.Popen(
            [str(self.repo / "scripts" / "sequence")] + list(arguments),
            cwd=str(self.repo),
            env=self.env(bin_dir or self.bin),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )

    def finish(self, process):
        """Wait for the script, and end its process group at the hang guard."""
        try:
            output, _ = process.communicate(timeout=self.HANG_GUARD)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            self.fail("scripts/sequence did not finish within %d s" % self.HANG_GUARD)
        return output

    def code(self, arguments, bin_dir=None):
        """Run the script and return its completed process."""
        process = self.start(arguments, bin_dir)
        output = self.finish(process)
        return process.returncode, output

    def summary_lines(self, run_dir):
        """Return the run's summary lines."""
        return (run_dir / "summary.txt").read_text(encoding="utf-8").splitlines()

    def records(self):
        """Return the progress records this case's runs wrote."""
        return [line for line in self.progress.read_text(encoding="utf-8").splitlines()
                if line.startswith("step=unittest ")]

    def test_a_passing_suite_exits_zero_and_names_the_tree(self):
        self.build(PASSING)
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir)])
        self.assertEqual(code, 0, output)
        head = self.git("rev-parse", "HEAD").stdout.strip()
        tree = self.git("rev-parse", "HEAD^{tree}").stdout.strip()
        lines = self.summary_lines(run_dir)
        self.assertEqual(lines[0], "revision %s tree %s" % (head, tree))
        step = [line for line in lines if line.startswith("step unittest ")]
        self.assertEqual(len(step), 1, lines)
        fields = tokens(step[0])
        self.assertEqual(fields["rc"], "0")
        self.assertEqual(fields["ran"], "3")
        self.assertEqual(fields["skipped"], "1")
        self.assertIn(GUARD_SUCCESS, output.splitlines())
        self.assertNotIn("\x1b[", output)
        self.assertEqual(lines.count(AUDIT_RESULT), 1)
        self.assertEqual(lines[-2:], [AUDIT_RESULT, "result PASS"])
        self.assertEqual({path.name for path in run_dir.iterdir()}, {"summary.txt", "unittest.log"})
        records = self.records()
        self.assertEqual([tokens(line)["state"] for line in records], ["pending", "run", "ok"])
        last = tokens(records[-1])
        self.assertEqual((last["done"], last["total"], last["failing"]), ("3", "3", "0"))

    def test_a_failing_suite_exits_one(self):
        self.build(FAILING)
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir)])
        self.assertEqual(code, 1, output)
        lines = self.summary_lines(run_dir)
        step = [line for line in lines if line.startswith("step unittest ")]
        self.assertEqual(len(step), 1)
        fields = tokens(step[0])
        self.assertEqual((fields["failures"], fields["errors"]), ("1", "1"))
        self.assertEqual(lines[-1], "result FAIL unittest")
        self.assertNotIn(AUDIT_RESULT, lines)
        output_lines = output.splitlines()
        self.assertIn(GUARD_SUCCESS, output_lines)
        self.assertLess(
            output_lines.index(GUARD_SUCCESS),
            output_lines.index("test_fails (tests.test_z_fixture.Fixture.test_fails) ... FAIL"),
        )
        records = self.records()
        self.assertEqual(tokens(records[-1])["state"], "fail")
        self.assertEqual(tokens(records[-1])["failing"], "2")

    def test_discovery_rejects_foreign_imports_in_python_entry_points(self):
        expected = {
            "nested/tools/probe.py": "nested_fixture_dependency",
            "scripts/fixture-tool": "launcher_fixture_dependency",
            "scripts/sequence": "sequence_fixture_dependency",
            "tests/test_z_fixture.py": "support",
        }
        sources = {path: f"\nif False:\n    import {name}\n" for path, name in expected.items()}
        sources["scripts/plain-shell"] = "#!/bin/sh\nprintf '%s\\n' 'import shell_fixture_dependency'\n"
        sources["replays/ignored.py"] = "import ignored_fixture_dependency\n"
        self.build(PASSING, extra_sources=sources)
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir)])
        self.assertEqual(code, 1, output)
        self.assertIn(f"{GUARD_DESCRIPTION} ... FAIL", output.splitlines())
        self.assertIn("test_passes (tests.test_z_fixture.Fixture.test_passes) ... ok", output.splitlines())
        for path, name in expected.items():
            self.assertIn(f"{path!r}: [{name!r}]", output)
        for allowed in ("shell_fixture_dependency", "ignored_fixture_dependency", "fixture_sibling",
                        "run_queue_progress", "tests", "fixture_root"):
            self.assertNotIn(repr(allowed), output)
        lines = self.summary_lines(run_dir)
        self.assertEqual(lines[-1], "result FAIL unittest")
        self.assertNotIn(AUDIT_RESULT, lines)

    def test_a_printed_guard_success_row_does_not_count(self):
        self.build(FORGED_SUCCESS, include_guard=False)
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir)])
        log = (run_dir / "unittest.log").read_text(encoding="utf-8").splitlines()
        self.assertIn(GUARD_SUCCESS, log)
        self.assertEqual(code, 1, output)
        lines = self.summary_lines(run_dir)
        self.assertEqual(lines[-1], "result FAIL stdlib guard")
        self.assertNotIn(AUDIT_RESULT, lines)
        last = self.records()[-1]
        self.assertEqual(tokens(last)["state"], "fail")
        self.assertTrue(last.endswith("detail=stdlib guard did not record success"), last)

    def test_a_skipped_guard_does_not_count(self):
        self.build(PASSING, include_guard=False, extra_sources={"tests/test_stdlib_only.py": SKIPPED_GUARD})
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir)])
        self.assertIn(f"{GUARD_DESCRIPTION} ... skipped 'the guard did not run'", output.splitlines())
        self.assertEqual(code, 1, output)
        lines = self.summary_lines(run_dir)
        self.assertEqual(lines[-1], "result FAIL stdlib guard")
        self.assertNotIn(AUDIT_RESULT, lines)
        self.assertEqual(tokens(self.records()[-1])["state"], "fail")

    def test_the_summary_reads_the_suites_own_verdict_and_durations(self):
        self.build(NESTED_FAILURE, include_guard=False)
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir)])
        self.assertEqual(code, 1, output)
        lines = self.summary_lines(run_dir)
        step = [line for line in lines if line.startswith("step unittest ")]
        self.assertEqual(len(step), 1, lines)
        fields = tokens(step[0])
        self.assertEqual(
            (fields["ran"], fields["failures"], fields["errors"], fields["skipped"]),
            ("1", "1", "0", "0"),
            step[0],
        )
        slowest = [line for line in lines if line.startswith("slowest ")]
        self.assertEqual(len(slowest), 1, lines)
        self.assertIn("test_fails_with_nested_output", slowest[0])

    def test_no_tests_fails(self):
        self.build(include_guard=False)
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir)])
        self.assertEqual(code, 1, output)
        self.assertEqual(self.summary_lines(run_dir)[-1], "result FAIL unittest")

    def test_the_bound_stops_a_hung_suite(self):
        self.build(HANGING)
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir), "--bound", "1"])
        self.assertEqual(code, 1, output)
        lines = self.summary_lines(run_dir)
        self.assertEqual(lines[-1], "result FAIL timeout")
        self.assertNotIn(AUDIT_RESULT, lines)
        last = self.records()[-1]
        self.assertEqual(tokens(last)["state"], "fail")
        self.assertTrue(last.endswith("detail=timed out after 1 s"), last)

    def test_a_term_settles_the_step_and_dies_by_the_signal(self):
        self.build(HANGING)
        run_dir = self.root / "run"
        process = self.start(["--run", str(run_dir)])
        ready = f"\n{HANGING_READY}\n".encode()
        output = bytearray()
        try:
            deadline = time.monotonic() + self.HANG_GUARD
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while ready not in output:
                    remaining = deadline - time.monotonic()
                    self.assertTrue(remaining > 0 and selector.select(remaining), output)
                    chunk = os.read(process.stdout.fileno(), 4096)
                    self.assertTrue(chunk, output)
                    output.extend(chunk)
            output_lines = output.splitlines()
            self.assertIn(GUARD_SUCCESS.encode(), output_lines)
            self.assertLess(
                output_lines.index(GUARD_SUCCESS.encode()),
                output_lines.index(HANGING_READY.encode()),
            )
            os.killpg(process.pid, signal.SIGTERM)
            self.finish(process)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
            process.stdout.close()
        self.assertEqual(process.returncode, -signal.SIGTERM)
        records = self.records()
        self.assertEqual([tokens(line)["state"] for line in records], ["pending", "run", "fail"])
        self.assertTrue(records[-1].endswith("detail=stopped: signal TERM"), records)
        lines = self.summary_lines(run_dir)
        self.assertFalse([line for line in lines if line.startswith("result")])
        self.assertNotIn(AUDIT_RESULT, lines)
        self.assertEqual({path.name for path in run_dir.iterdir()}, {"summary.txt", "unittest.log"})

    def test_a_dirty_tree_is_refused(self):
        self.build(PASSING)
        (self.repo / "untracked.txt").write_text("not committed\n", encoding="utf-8")
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir)])
        self.assertEqual(code, 2, output)
        self.assertFalse((run_dir / "summary.txt").exists())
        self.assertEqual(self.progress.read_text(encoding="utf-8"), "")

    def test_a_nonempty_run_directory_is_refused(self):
        self.build(PASSING)
        run_dir = self.root / "run"
        run_dir.mkdir()
        note = run_dir / "notes.txt"
        note.write_text("keep me\n", encoding="utf-8")
        code, output = self.code(["--run", str(run_dir)])
        self.assertEqual(code, 2, output)
        self.assertEqual(note.read_text(encoding="utf-8"), "keep me\n")
        self.assertFalse((run_dir / "summary.txt").exists())

    def test_a_python3_only_path_runs(self):
        self.build(PASSING)
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir)], self.make_bin(("python3",)))
        self.assertEqual(code, 0, output)
        python = [line for line in self.summary_lines(run_dir) if line.startswith("python ")]
        self.assertEqual(len(python), 1)
        parts = python[0].split(None, 2)
        self.assertEqual(parts[2], platform.python_version(), python[0])
        self.assertTrue(os.path.samefile(parts[1], sys.executable), python[0])
        self.assertEqual(self.summary_lines(run_dir)[-1], "result PASS")

    def test_python313_is_preferred_over_python3(self):
        self.build(PASSING)
        both = self.make_bin(("python3.13",))
        decoy = both / "python3"
        decoy.write_text(
            "#!/bin/sh\n"
            "case \"$1\" in -c) printf '3.12.0\\n'; exit 0 ;; esac\n"
            "exit 3\n",
            encoding="utf-8",
        )
        decoy.chmod(0o755)
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir)], both)
        self.assertEqual(code, 0, output)
        self.assertEqual(self.summary_lines(run_dir)[-1], "result PASS")

    def test_without_a_python312_or_newer_the_job_refuses(self):
        self.build(PASSING)
        run_dir = self.root / "run"
        code, output = self.code(["--run", str(run_dir)], self.make_bin(()))
        self.assertEqual(code, 2, output)
        self.assertIn("no Python 3.12 or newer", output)
        self.assertFalse((run_dir / "summary.txt").exists())
        old = self.make_bin(())
        stub = old / "python3"
        stub.write_text("#!/bin/sh\nprintf '3.9.6\\n'\nexit 0\n", encoding="utf-8")
        stub.chmod(0o755)
        code, output = self.code(["--run", str(run_dir)], old)
        self.assertEqual(code, 2, output)
        self.assertIn("python3 3.9.6", output)

    def test_the_progress_helper_is_agent_workflows_version_1(self):
        data = HELPER.read_bytes()
        blob = b"blob %d\0" % len(data)
        self.assertEqual(
            hashlib.sha1(blob + data).hexdigest(),
            "fc3b11822873bb96af02f2108429599baf3997bf",
        )


if __name__ == "__main__":
    unittest.main()
