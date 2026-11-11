from parsers.stuffer import parse_cards as stuffer_cards


def test_stuffer_static_shell_has_no_cards():
    # Gallery renders client-side; static HTML carries no cards.
    html = open("tests/fixtures/stuffer.html", encoding="utf-8").read()
    assert stuffer_cards(html) == []


def test_stuffer_card_regex_when_rendered():
    html = '<a href="/I/abc123"><img src="https://x/p.jpg"></a>'
    videos = stuffer_cards(html)
    assert len(videos) == 1 and videos[0].page_url == "https://stuffer.ai/I/abc123"
