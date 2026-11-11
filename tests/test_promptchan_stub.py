from bot.wizard import PARSERS
from parsers.promptchan import PromptchanParser


def test_promptchan_stub_is_excluded_and_explains_why_it_is_unavailable():
    parser = PromptchanParser()

    assert "promptchan" not in PARSERS
    assert parser.stub_reason == (
        "NSFW video feed requires sign-up and Safe Mode changes; public API only documents generation."
    )
