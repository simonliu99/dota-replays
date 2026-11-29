def load_tests(loader, suite, pattern):
    return loader.loadTestsFromNames([
        "tests.test_publish.PublishTestCase.test_check_and_publish_distinguish_a_numeric_exhausted_flag",
    ])
