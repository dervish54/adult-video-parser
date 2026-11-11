import bot.wizard as w


def test_is_allowed_approved_user(monkeypatch):
    monkeypatch.setattr(w, "ALLOWED_USER_IDS", [271856766])
    assert w.is_allowed(271856766) is True


def test_is_allowed_stranger_denied(monkeypatch):
    monkeypatch.setattr(w, "ALLOWED_USER_IDS", [271856766])
    assert w.is_allowed(1) is False


def test_is_allowed_empty_list_denies_all(monkeypatch):
    monkeypatch.setattr(w, "ALLOWED_USER_IDS", [])
    assert w.is_allowed(271856766) is False
