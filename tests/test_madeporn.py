from parsers.base import Video
from parsers.madeporn import (MadepornParser, apply_video_page_metadata,
                              build_params, count_catalog_tags, next_cursor,
                              parse_video_page_metadata)
from services.search_pipeline import filter_candidates


DETAIL_HTML = """
<a id="like-video" data-hash="BdiwPv30unY"><span>56</span></a>
<div class="properties properties-collapsed" id="properties-collapsible">
  <div class="property"><span>Age</span>
    <div class="property-value"><span>50</span></div>
  </div>
  <div class="property"><span>Base</span>
    <div class="property-value"><a href="/q/video/couple">couple</a></div>
  </div>
  <div class="property"><span>Style</span>
    <div class="property-value"><a href="/q/video/photo">Photo</a></div>
  </div>
  <div class="property"><span>Tags</span>
    <div class="property-value"><a href="/q/video/loli">loli</a></div>
  </div>
</div>
"""


def test_parse_item_video():
    item = {
        "ID": "OuTWPPydy9H",
        "Thumb": "https://cdn.made.porn/x/thumb.jpg",
        "VideoURLAVC": "https://cdn.made.porn/x/v.mp4",
        "Time": 1769729260,
        "Duration": 5.016,
        "Width": 720,
        "Height": 1280,
        "User": "sample-user",
        "SourceImageURL": "https://cdn.made.porn/x/source.jpg",
    }
    v = MadepornParser.parse_item(item)
    assert v.site == "madeporn"
    assert v.file_url.endswith(".mp4")
    assert v.page_url == "https://made.porn/v/OuTWPPydy9H"
    assert v.preview_url.endswith(".jpg")
    assert v.likes == 0
    assert v.date.startswith("2026-")
    assert v.width == 720
    assert v.height == 1280
    assert v.tags == []
    assert v.categories == []
    assert v.tag_metadata_available is None
    assert v.likes_metadata_available is None


def test_parse_item_minimal():
    v = MadepornParser.parse_item({"ID": "abc"})
    assert v.file_url == ""
    assert v.page_url == "https://made.porn/v/abc"
    assert v.title == "made.porn"


def test_capabilities():
    p = MadepornParser()
    assert p.capabilities["cursor"] == "server"
    assert p.capabilities["catalog"] is True
    assert p.capabilities["tags"] == "client"
    assert p.capabilities["and_or"] == "client"
    assert p.capabilities["exclusions"] == "client"
    assert p.capabilities["categories"] is False
    assert p.capabilities["min_likes"] == "client"


def test_build_params_maps_supported_and_approximate_orders():
    expected = {
        "new": "last",
        "top_day": "day",
        "top_week": "week",
        "top_month": "month",
        "hottest": "day",
        "most_liked": "all",
        "trending": "week",
    }
    for order, top in expected.items():
        assert build_params({"order": order}, "45", limit=30) == {
            "top": top,
            "limit": "30",
            "from": "45",
        }


def test_build_params_clamps_candidate_limit_and_defaults_to_new():
    assert build_params({}, "", limit=100) == {
        "top": "last",
        "limit": "30",
        "from": "0",
    }


def test_next_cursor_advances_by_raw_offset_and_stops_on_short_page():
    assert next_cursor("30", returned=30, requested=30) == "60"
    assert next_cursor("30", returned=29, requested=30) == ""


def test_detail_page_exposes_composite_facets_and_exact_likes():
    assert parse_video_page_metadata(DETAIL_HTML) == {
        "tags": ["Age: 50", "Base: couple", "Style: Photo", "Tags: loli"],
        "likes": 56,
    }


def test_multiple_facet_values_remain_separate_searchable_tags():
    html = """
    <div class="properties">
      <div class="property"><span>Tags</span>
        <div class="property-value"><a>big balls</a></div>
        <div class="property-value"><a>granny</a></div>
      </div>
      <div class="property"><span>Clothing</span>
        <div class="property-value"><a>suspender belt</a></div>
        <div class="property-value"><a>thong</a></div>
      </div>
    </div>
    """

    assert parse_video_page_metadata(html)["tags"] == [
        "Tags: big balls", "Tags: granny",
        "Clothing: suspender belt", "Clothing: thong",
    ]


def test_missing_detail_metadata_stays_unknown_not_an_empty_verified_result():
    assert parse_video_page_metadata("<html><body>No metadata here</body></html>") == {
        "tags": None,
        "likes": None,
    }


def test_explicit_zero_likes_and_empty_facets_are_known_values():
    html = (
        '<a id="like-video"><span>0</span></a>'
        '<div class="properties properties-collapsed"></div>'
    )

    assert parse_video_page_metadata(html) == {"tags": [], "likes": 0}


def test_applying_detail_metadata_marks_only_returned_fields_as_known():
    video = MadepornParser.parse_item({"ID": "BdiwPv30unY"})

    apply_video_page_metadata(video, DETAIL_HTML)

    assert video.tags == ["Age: 50", "Base: couple", "Style: Photo", "Tags: loli"]
    assert video.likes == 56
    assert video.tag_metadata_available is True
    assert video.likes_metadata_available is True


def test_catalog_tag_counts_use_unique_verified_facets_per_video():
    videos = [
        Video(site="madeporn", tags=["Tags: amateur", "Style: Photo", "Tags: amateur"],
              tag_metadata_available=True),
        Video(site="madeporn", tags=["Tags: amateur", "Style: Photo"],
              tag_metadata_available=True),
        Video(site="madeporn", tags=["Tags: ignored"], tag_metadata_available=False),
    ]

    assert count_catalog_tags(videos) == [
        ("Style: Photo", 2, 0),
        ("Tags: amateur", 2, 1),
    ]


def test_madeporn_tag_and_like_filters_use_hydrated_exact_values():
    video = MadepornParser.parse_item({"ID": "example"})
    html = """
    <a id="like-video"><span>56</span></a>
    <div class="properties">
      <div class="property"><span>Base</span>
        <div class="property-value"><a>couple</a></div>
      </div>
    </div>
    """
    apply_video_page_metadata(video, html)

    def search_at(min_likes):
        return filter_candidates([video], {
            "tags": ["Base: couple"], "categories": [], "excluded_tags": [],
            "excluded_categories": [], "min_likes": min_likes,
            "format": "any", "limit": 30,
        })

    assert search_at(55) == ([video], "")
    assert search_at(56) == ([video], "")
    assert search_at(57) == ([], "")
