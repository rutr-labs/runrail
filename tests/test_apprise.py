"""Apprise as an alert target: which services, what is shown, and secrets.

Apprise can post to a hundred services, and some of them act on this machine
(desktop notifications, syslog) rather than send anything. RunRail sends only
to the services Settings allows, checks that on save and again on delivery,
and never shows or records the token an Apprise URL carries."""

import sys

import pytest

from runrail import notify, runtime_settings
from runrail.schemas import shown_address

FAKE_TOKEN = "not-a-real-token-0000"


@pytest.fixture
def without_apprise(monkeypatch):
    """As if the apprise extra were not installed."""
    monkeypatch.setitem(sys.modules, "apprise", None)


def test_the_default_list_is_the_same_in_both_places():
    assert list(runtime_settings._APPRISE_DEFAULT) == list(notify.APPRISE_DEFAULT_SERVICES)


@pytest.mark.parametrize("url", ["file:///etc/hosts", "windows://", "syslog://", "macosx://", "ftp://example.com/x"])
def test_a_service_that_is_not_allowed_is_refused_everywhere(client, without_apprise, url):
    assert client.post("/api/workflows", json={"name": "w", "notify_webhook_url": url}).status_code == 422
    assert client.post("/api/services", json={"name": "s", "command": "true",
                                              "notify_webhook_url": url}).status_code == 422
    refused = client.put("/api/settings", json={"notify_webhook_url": url})
    assert refused.status_code == 422 and "Settings" in refused.json()["detail"]


def test_an_allowed_service_saves_without_the_extra_and_delivery_asks_for_it(client, without_apprise):
    url = f"discord://1234/{FAKE_TOKEN}"
    assert client.post("/api/workflows", json={"name": "w", "notify_webhook_url": url}).status_code == 201
    assert "pip install 'runrail[apprise]'" in notify.deliver(url, "hello")


def test_a_stored_service_that_is_not_allowed_is_not_sent(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "_deliver_apprise", lambda url, text: sent.append(url))
    error = notify.deliver("windows://", "hello")
    assert error.startswith("Not sent:") and "windows://" in error and sent == []


def test_settings_choose_the_services(client, without_apprise):
    saved = client.put("/api/settings", json={"apprise_services": "Discord, tgram://  ntfy"})
    assert saved.status_code == 200
    assert runtime_settings.current("apprise_services") == ["discord", "tgram", "ntfy"]
    assert client.post("/api/workflows", json={"name": "w", "notify_webhook_url": "slack://a/b/c"}).status_code == 422
    assert client.put("/api/settings", json={"apprise_services": ["*"]}).status_code == 200
    assert client.post("/api/workflows", json={"name": "w", "notify_webhook_url": "syslog://"}).status_code == 201
    assert client.put("/api/settings", json={"apprise_services": "not a name!"}).status_code == 422


def test_the_environment_pins_the_list(client, monkeypatch):
    from runrail.config import get_settings
    monkeypatch.setenv("RUNRAIL_APPRISE_SERVICES", "ntfy,gotify")
    get_settings.cache_clear()
    runtime_settings.invalidate()
    assert runtime_settings.current("apprise_services") == ["ntfy", "gotify"]
    assert client.put("/api/settings", json={"apprise_services": ["discord"]}).status_code == 409


def test_a_narrower_token_and_the_change_log_see_the_service_not_the_token(client, without_apprise):
    from runrail import changelog
    url = f"tgram://123456:{FAKE_TOKEN}/987"
    created = client.post("/api/workflows", json={"name": "w", "notify_webhook_url": url})
    assert created.status_code == 201
    assert changelog.address(url) == "tgram://…"
    log = client.get("/api/change-log").text
    assert FAKE_TOKEN not in log and "tgram://…" in log
    # shown_address only cuts below full access; the owner sees what they saved.
    from runrail import access
    principal = access.current_principal.set(access.Principal("Viewer", access.READ))
    try:
        assert shown_address(url) == "tgram://…"
    finally:
        access.current_principal.reset(principal)


def test_an_error_does_not_repeat_the_token(monkeypatch):
    url = f"discord://1234/{FAKE_TOKEN}"
    monkeypatch.setattr(notify, "_deliver_apprise",
                        lambda u, text: f"Could not post to {u}: 401 for 1234/{FAKE_TOKEN}")
    error = notify.deliver(url, "hello")
    assert FAKE_TOKEN not in error and "discord://" in error


def test_an_apprise_url_can_be_kept_in_a_secret(client, monkeypatch, without_apprise):
    url = f"discord://1234/{FAKE_TOKEN}"
    assert client.post("/api/variables", json={"name": "DISCORD_HOOK", "value": url, "secret": True}).status_code == 201
    created = client.post("/api/workflows", json={"name": "w", "notify_webhook_url": "{{ secrets.DISCORD_HOOK }}"})
    assert created.status_code == 201
    sent = []
    monkeypatch.setattr(notify, "_deliver_apprise", lambda u, text: sent.append(u))
    tested = client.post(f"/api/workflows/{created.json()['id']}/notify-test").json()
    assert tested["ok"] is True and sent == [url]
    assert tested["url_host"] is None  # nothing of a secret address is shown


def test_with_apprise_installed_a_real_url_is_checked_by_apprise(client):
    apprise = pytest.importorskip("apprise")
    assert apprise.Apprise().add(f"discord://1234/{FAKE_TOKEN}")
    assert client.post("/api/workflows", json={"name": "w",
                                               "notify_webhook_url": f"discord://1234/{FAKE_TOKEN}"}).status_code == 201
    assert client.post("/api/workflows", json={"name": "x", "notify_webhook_url": "discord://"}).status_code == 422

