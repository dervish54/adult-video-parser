from parsers.realfakegirls import parse_post, RealfakegirlsParser


def test_parse_post():
    p = {"slug": "607406130", "caption": "Digicam, Photorealistic",
         "mediaUrl": "https://cdn.realfakegirls.com/public/posts/x.jpg",
         "upvoteCount": "19", "voteScore": "16",
         "publishedAt": "2026-09-26T19:00:00.000Z",
         "tags": ["photorealistic", "beauty"]}
    v = parse_post(p)
    assert v.site == "realfakegirls"
    assert v.page_url == "https://nsfw.realfakegirls.com/photorealistic?open=607406130#feed"
    assert v.preview_url.endswith("x.jpg")
    assert v.likes == 19
    assert "beauty" in v.tags


def test_capabilities_declared():
    assert RealfakegirlsParser.capabilities["cursor"] is True
    assert RealfakegirlsParser.capabilities["date"] is False
