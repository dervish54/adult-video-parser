from parsers.base import Video
from services.merger import round_robin


def _v(site, i):
    return Video(site=site, file_url=f"https://x/{site}/{i}.mp4", page_url=f"https://x/{site}/{i}", title=f"{site}{i}")


def test_round_robin_interleaves():
    out, _ = round_robin({"a": [_v("a", 1), _v("a", 2)], "b": [_v("b", 1)]}, page_size=3)
    assert [v.site for v in out] == ["a", "b", "a"]


def test_round_robin_dedupes_across_sites():
    v1 = _v("a", 1)
    v2 = Video(site="b", file_url=v1.file_url, page_url="other", title="dup")
    out, _ = round_robin({"a": [v1], "b": [v2]}, page_size=5)
    assert len(out) == 1
