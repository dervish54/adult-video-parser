def test_session_roundtrip(tmp_path, monkeypatch):
    import stores.sessions as s
    monkeypatch.setattr(s, "SESSION_DIR", tmp_path)
    s.save_session(123, {"step": "tags", "tags": ["bbw"]})
    assert s.load_session(123) == {"step": "tags", "tags": ["bbw"]}


def test_load_missing_session_returns_empty(tmp_path, monkeypatch):
    import stores.sessions as s
    monkeypatch.setattr(s, "SESSION_DIR", tmp_path)
    assert s.load_session(999) == {}


def test_catalog_roundtrip(tmp_path, monkeypatch):
    import stores.catalog_store as c
    monkeypatch.setattr(c, "CATALOG_PATH", tmp_path / "catalog.json")
    c.save_catalog({"tags": ["bbw"], "updated": "2026-09-24"})
    assert c.load_catalog()["tags"] == ["bbw"]


def test_corrupt_catalog_returns_empty(tmp_path, monkeypatch):
    import stores.catalog_store as c
    p = tmp_path / "catalog.json"
    p.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(c, "CATALOG_PATH", p)
    assert c.load_catalog() == {}
