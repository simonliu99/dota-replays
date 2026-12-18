import os
import sys
import unittest

GUARD_MODULE = "tests.test_stdlib_only"
GUARD_CLASS = "TestStandardLibraryOnly"
GUARD_CASE = (
    f"{GUARD_MODULE}.{GUARD_CLASS}.test_no_source_imports_a_module_outside_the_standard_library"
)


def main(result_fd: int, arguments: list[str]) -> None:
    os.set_inheritable(result_fd, False)

    class GuardResult(unittest.TextTestResult):
        def addSuccess(self, test):
            super().addSuccess(test)
            guard_class = getattr(sys.modules.get(GUARD_MODULE), GUARD_CLASS, None)
            if type(test) is guard_class and test.id() == GUARD_CASE:
                os.write(result_fd, b"ok\n")

    class GuardRunner(unittest.TextTestRunner):
        resultclass = GuardResult

    unittest.main(module=None, argv=arguments, testRunner=GuardRunner)


if __name__ == "__main__":
    main(int(sys.argv[1]), [sys.argv[0], *sys.argv[2:]])
