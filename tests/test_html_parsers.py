from parsers.generatedgallery import parse_cards as gg_cards
from parsers.stuffer import parse_cards as stuffer_cards
from parsers.promptchan import parse_cards as pc_cards
from parsers.realfakegirls import parse_cards as rfg_cards


def test_generatedgallery_cards():
    html = open("tests/fixtures/generatedgallery.html", encoding="utf-8").read()
    videos = gg_cards(html)
    assert videos and all(v.page_url for v in videos)


def test_stuffer_static_shell_has_no_cards():
    # Gallery renders client-side; static HTML carries no cards.
    html = open("tests/fixtures/stuffer.html", encoding="utf-8").read()
    assert stuffer_cards(html) == []


def test_stuffer_card_regex_when_rendered():
    html = '<a href="/I/abc123"><img src="https://x/p.jpg"></a>'
    videos = stuffer_cards(html)
    assert len(videos) == 1 and videos[0].page_url == "https://stuffer.ai/I/abc123"


def test_promptchan_static_shell_has_no_cards():
    html = open("tests/fixtures/promptchan.html", encoding="utf-8").read()
    assert pc_cards(html) == []


def test_realfakegirls_gated_page_has_no_media():
    html = open("tests/fixtures/realfakegirls.html", encoding="utf-8").read()
    assert rfg_cards(html) == []
