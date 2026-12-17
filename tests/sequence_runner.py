import sys
import unittest
from pathlib import Path

GUARD_MODULE = "tests.test_stdlib_only"
GUARD_CLASS = "TestStandardLibraryOnly"
GUARD_CASE = (
    f"{GUARD_MODULE}.{GUARD_CLASS}.test_no_source_imports_a_module_outside_the_standard_library"
)


def main(result_path: Path, arguments: list[str]) -> None:
    class GuardResult(unittest.TextTestResult):
        def addSuccess(self, test):
            super().addSuccess(test)
            guard_class = getattr(sys.modules.get(GUARD_MODULE), GUARD_CLASS, None)
            if type(test) is guard_class and test.id() == GUARD_CASE:
                result_path.write_bytes(b"ok\n")

    class GuardRunner(unittest.TextTestRunner):
        resultclass = GuardResult

    unittest.main(module=None, argv=arguments, testRunner=GuardRunner)


if __name__ == "__main__":
    main(Path(sys.argv[1]), [sys.argv[0], *sys.argv[2:]])
