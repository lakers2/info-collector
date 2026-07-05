from info_collector.pipeline import _is_twitter_payment_required


def test_is_twitter_payment_required_matches_x_402():
    assert _is_twitter_payment_required("x_timeline", "HTTPStatusError: 402 Payment Required")


def test_is_twitter_payment_required_ignores_non_x_sources():
    assert not _is_twitter_payment_required("rss", "HTTPStatusError: 402 Payment Required")


def test_is_twitter_payment_required_ignores_other_x_errors():
    assert not _is_twitter_payment_required("x_timeline", "HTTPStatusError: 429 Too Many Requests")
