def load_tests(loader, suite, pattern):
    return loader.loadTestsFromNames([
        "tests.test_publish.PublishTestCase.test_failures_golden_preserves_shared_and_expired_attempts",
        "tests.test_publish.PublishTestCase.test_month_goldens_show_match_retry_state_for_each_tracked_player",
    ])
