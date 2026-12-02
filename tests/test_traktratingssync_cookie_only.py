"""Strict ASS Cookie-only v1 compatibility for both MoviePilot sources."""
import json

import pytest

from test_traktratingssync_ass_cookie import NOW, _bundle, _config, _cookie, _load_adapter


def _session(site, cookies):
    data = _bundle(site, cookies=cookies)
    data.pop("cookie_generated_at")
    data["format"] = "ass-cookie-session"
    return data


@pytest.mark.parametrize(
    "site,cookies,selected",
    [
        ("douban", [_cookie(), _cookie("bid", "synthetic-bid"), _cookie("ck", "not-forwarded")],
         {"dbcl2": '"123:test"', "bid": "synthetic-bid"}),
        ("netease", [_cookie("MUSIC_U", "synthetic-music", "netease"), _cookie("__csrf", "synthetic-csrf", "netease")],
         {"MUSIC_U": "synthetic-music", "__csrf": "synthetic-csrf"}),
    ],
)
def test_cookie_only_projects_pinned_site_cookies(monkeypatch, tmp_path, site, cookies, selected):
    mod = _load_adapter(monkeypatch)
    data = _session(site, cookies + [_cookie("analytics", "x" * 16384, site)])
    helper = mod.AssCookieHelper(_config(tmp_path), site)
    assert helper._project(json.dumps(data), NOW) == selected
    assert helper.observation_age_seconds == 0


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": 2}, {"schema_version": True}, {"pages": []},
        {"headers": {}}, {"capture_mode": "complete"}, {"cookie_generated_at": None},
        {"source_origins": ["https://www.douban.com", "https://www.douban.com"]},
        {"source_origins": ["https://movie.douban.com", "https://www.douban.com"]},
        {"account_id": "other"}, {"site_id": "netease"},
        {"cookies": []}, {"cookies": [_cookie(), _cookie()]},
        {"cookies": [_cookie(), _cookie("extra", "sentinel-secret") | {"domain": ".outside.invalid"}]},
        {"cookies": [_cookie(), _cookie("extra", "sentinel-secret\n")]},
        {"cookies": [_cookie() | {"hostOnly": True}]},
        {"cookies": [_cookie() | {"storeId": "1"}]},
        {"cookies": [_cookie() | {"partitionKey": "invalid"}]},
    ],
)
def test_cookie_only_rejects_unknown_fields_scope_mismatch_and_bad_cookies(monkeypatch, tmp_path, change):
    mod = _load_adapter(monkeypatch)
    helper = mod.AssCookieHelper(_config(tmp_path), "douban")
    with pytest.raises(mod.AssCookieError) as caught:
        helper._project(json.dumps(_session("douban", [_cookie()]) | change), NOW)
    assert "sentinel-secret" not in str(caught.value)
    assert helper.observation_age_seconds is None


def test_cookie_only_invalidation_has_no_fallback(monkeypatch, tmp_path):
    mod = _load_adapter(monkeypatch)
    helper = mod.AssCookieHelper(_config(tmp_path), "douban")
    invalid = _session("douban", []) | {"state": "invalid", "reason": "manual_invalidation"}
    with pytest.raises(mod.AssCookieError, match="^ass_cookie_invalidated$"):
        helper._project(json.dumps(invalid), NOW)
    assert helper.observation_age_seconds is None


def test_cookie_only_netease_scoped_csrf_requires_explicit_choice(monkeypatch, tmp_path):
    mod = _load_adapter(monkeypatch)
    data = _session("netease", [_cookie("MUSIC_U", "synthetic-music", "netease"),
        _cookie("__csrf", "scope-a", "netease"), _cookie("__csrf", "scope-b", "netease", host=True)])
    config = _config(tmp_path)
    with pytest.raises(mod.AssCookieError, match="^ass_cookie_ambiguous$"):
        mod.AssCookieHelper(config, "netease")._project(json.dumps(data), NOW)
    for scope, selected in [("domain", "scope-a"), ("host", "scope-b")]:
        helper = mod.AssCookieHelper(config | {"netease_ass_csrf_scope": scope}, "netease")
        assert helper._project(json.dumps(data), NOW)["__csrf"] == selected



@pytest.mark.parametrize("site", ["douban", "netease"])
def test_cookie_only_reader_checks_exact_new_target_without_writes(monkeypatch, tmp_path, site):
    from test_traktratingssync_ass_cookie import SECRET, _responses

    mod = _load_adapter(monkeypatch)
    monkeypatch.setattr(mod.time, "time", lambda: NOW)
    name = f"cookie.{site}.new"
    cookies = [_cookie()] if site == "douban" else [_cookie("MUSIC_U", "synthetic-music", site)]
    data = _session(site, cookies) | {"account_id": "new"}
    replies = _responses()
    for idx in (1, 2, 3):
        replies[idx]["name"] = name
    replies[2]["value"] = json.dumps(data)
    paths = []

    def get(_session, _token, path, _deadline):
        paths.append(path)
        return replies.pop(0)

    cfg = _config(tmp_path) | {f"{site}_ass_secret_name": name, f"{site}_ass_account_id": "new"}
    assert cfg[f"{site}_ass_secret_id"] == SECRET
    helper = mod.AssCookieHelper(cfg, site)
    monkeypatch.setattr(helper, "_get", get)
    assert helper.read_cookies() == ({"dbcl2": '"123:test"'} if site == "douban" else {"MUSIC_U": "synthetic-music"})
    assert paths == [
        "/api/v1/secrets/access-status", f"/api/v1/secrets/{name}/metadata",
        f"/api/v1/secrets/{name}/value", f"/api/v1/secrets/{name}/metadata",
    ]
