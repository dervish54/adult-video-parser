from stores.shown_results import ShownResultsStore


def test_shown_result_urls_are_persisted_and_isolated_per_user(tmp_path):
    store = ShownResultsStore(tmp_path)
    first_url = "https://example.test/video/1"
    second_url = "https://example.test/video/2"

    store.add(101, first_url)
    store.add(101, first_url)
    store.add(202, second_url)

    assert store.load(101) == {first_url}
    assert store.load(202) == {second_url}


def test_empty_result_url_is_not_added_to_history(tmp_path):
    store = ShownResultsStore(tmp_path)
    store.add(101, "")

    assert store.load(101) == set()
