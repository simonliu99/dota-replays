def load_tests(loader, suite, pattern):
    return loader.loadTestsFromNames([
        "tests.test_publish.PublishTestCase.test_check_and_publish_handle_an_escaped_surrogate_in_stored_failures",
    ])
