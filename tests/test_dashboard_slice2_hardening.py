"""شريحة 2: تثبيت IP ضد SSRF TOCTOU، حدّ جسم الطلب وحصة incoming، CSRF.

قبل الإصلاح: الفحص يحلّ DNS ثم urlopen يعيد الحلّ (rebinding)، ولا حدّ
لجسم JSON قبل المعالج، ولا حصة لقرص incoming، ومصادقة الكوكي بلا فحص
Origin فيستطيع سياق same-site آخر تنفيذ POST بالكوكي.
"""
import socket
import ssl
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import dashboard
from reelkit import writer as WRITER

TOKEN = "slice2-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(dashboard, "_DASH_TOKEN", TOKEN)
    monkeypatch.setattr(dashboard, "save_cfg", lambda: True)
    return TestClient(dashboard.app, raise_server_exceptions=False)


def _answers(ip):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    sockaddr = (ip, 0, 0, 0) if family == socket.AF_INET6 else (ip, 0)
    return [(family, socket.SOCK_STREAM, 6, "", sockaddr)]


# ---------------------------------------------------------------- SSRF pinning
def test_pinned_connect_resolves_once_and_connects_to_validated_ip(monkeypatch):
    calls = {"dns": 0, "connect": []}

    def fake_dns(host, port, *a, **kw):
        calls["dns"] += 1
        # إعادة ربط: الحلّ الثاني كان سيعيد عنواناً داخلياً لو حدث
        return _answers("8.8.8.8" if calls["dns"] == 1 else "127.0.0.1")

    sentinel = object()

    def fake_connect(address, timeout=None):
        calls["connect"].append(address)
        return sentinel

    monkeypatch.setattr(socket, "getaddrinfo", fake_dns)
    monkeypatch.setattr(socket, "create_connection", fake_connect)
    sock, host_header, target = dashboard._pinned_connect(
        "http://videos.example:8080/a/b.mp4?x=1", timeout=5)
    assert sock is sentinel
    assert calls["dns"] == 1
    assert calls["connect"] == [("8.8.8.8", 8080)]
    assert host_header == "videos.example:8080"
    assert target == "/a/b.mp4?x=1"


def test_pinned_connect_https_keeps_sni_and_cert_hostname(monkeypatch):
    seen = {}
    raw = object()
    wrapped = object()

    class FakeContext:
        def wrap_socket(self, sock, server_hostname=None):
            seen["sock"] = sock
            seen["server_hostname"] = server_hostname
            return wrapped

    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: _answers("8.8.4.4"))
    monkeypatch.setattr(socket, "create_connection", lambda addr, timeout=None: raw)
    monkeypatch.setattr(ssl, "create_default_context", lambda: FakeContext())
    sock, host_header, target = dashboard._pinned_connect(
        "https://cdn.example/v.mp4", timeout=5)
    assert sock is wrapped
    assert seen == {"sock": raw, "server_hostname": "cdn.example"}
    assert host_header == "cdn.example"
    assert target == "/v.mp4"


def test_pinned_connect_rejects_private_answer_before_connecting(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: _answers("169.254.169.254"))

    def forbidden(address, timeout=None):  # pragma: no cover - يجب ألا يُستدعى
        raise AssertionError("connected to a private address")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    with pytest.raises(Exception):
        dashboard._pinned_connect("http://metadata.example/latest", timeout=5)


# ---------------------------------------------------------------- body limits
def test_oversized_json_body_rejected_413_before_handler(client, monkeypatch):
    monkeypatch.setattr(dashboard, "MAX_JSON_BYTES", 64)
    resp = client.post("/api/settings", headers=AUTH,
                       json={"brand_name": "x" * 500})
    assert resp.status_code == 413


def test_chunked_json_body_without_content_length_rejected_413(client, monkeypatch):
    monkeypatch.setattr(dashboard, "MAX_JSON_BYTES", 64)

    def gen():
        yield b'{"brand_name": "'
        yield b"x" * 500
        yield b'"}'

    resp = client.post("/api/settings",
                       headers={**AUTH, "Content-Type": "application/json"},
                       content=gen())
    assert resp.status_code == 413


def test_normal_json_body_still_works(client, monkeypatch):
    monkeypatch.setattr(dashboard, "MAX_JSON_BYTES", 4096)
    resp = client.post("/api/settings", headers=AUTH, json={})
    assert resp.status_code == 200


def test_oversized_multipart_declared_rejected_413(client, monkeypatch):
    monkeypatch.setattr(dashboard, "MAX_UPLOAD_BYTES", 1024)
    resp = client.post("/api/upload", headers=AUTH,
                       files={"file": ("v.mp4", b"x" * 8192, "video/mp4")})
    assert resp.status_code == 413


def test_incoming_quota_blocks_upload_when_full(client, monkeypatch, tmp_path):
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    (incoming / "old.mp4").write_bytes(b"x" * 4096)
    monkeypatch.setattr(dashboard, "INCOMING", incoming)
    monkeypatch.setattr(dashboard, "INCOMING_MAX_BYTES", 4096)
    resp = client.post("/api/upload", headers=AUTH,
                       files={"file": ("v.mp4", b"y" * 16, "video/mp4")})
    assert resp.status_code == 507
    assert sorted(p.name for p in incoming.iterdir()) == ["old.mp4"]


def test_env_int_falls_back_on_garbage(monkeypatch):
    monkeypatch.setenv("REEL_TEST_NUM", "not-a-number")
    assert dashboard._env_int("REEL_TEST_NUM", 123, minimum=1) == 123
    monkeypatch.setenv("REEL_TEST_NUM", "-5")
    assert dashboard._env_int("REEL_TEST_NUM", 123, minimum=1) == 123
    monkeypatch.setenv("REEL_TEST_NUM", "42")
    assert dashboard._env_int("REEL_TEST_NUM", 123, minimum=1) == 42


# ---------------------------------------------------------------- CSRF
def test_cookie_post_cross_origin_blocked(client):
    client.cookies.set("reel_token", TOKEN)
    resp = client.post("/api/settings", json={},
                       headers={"Origin": "http://localhost:9999"})
    assert resp.status_code == 403


def test_cookie_post_same_origin_allowed(client):
    client.cookies.set("reel_token", TOKEN)
    resp = client.post("/api/settings", json={},
                       headers={"Origin": "http://testserver"})
    assert resp.status_code == 200


def test_cookie_post_without_origin_allowed_for_non_browser_clients(client):
    # قرار صريح: غياب Origin+Referer = عميل غير متصفح (curl/سكربت) يحمل
    # الكوكي يدوياً؛ المتصفحات ترسل Origin في POST فتُفحص أعلاه.
    client.cookies.set("reel_token", TOKEN)
    resp = client.post("/api/settings", json={})
    assert resp.status_code == 200


def test_bearer_post_cross_origin_allowed(client):
    # Bearer ليس ambient: موقع آخر لا يستطيع إرفاقه تلقائياً.
    resp = client.post("/api/settings", json={},
                       headers={**AUTH, "Origin": "http://localhost:9999"})
    assert resp.status_code == 200


def test_cookie_post_cross_origin_referer_blocked(client):
    client.cookies.set("reel_token", TOKEN)
    resp = client.post("/api/settings", json={},
                       headers={"Referer": "http://localhost:9999/page"})
    assert resp.status_code == 403


# ---------------------------------------------------------------- adjacent
def test_writer_draft_store_cap_checked_without_reading_whole_file(monkeypatch, tmp_path):
    store = tmp_path / "drafts.json"
    store.write_bytes(b"x" * 2048)
    monkeypatch.setattr(WRITER, "DRAFTS_FILE", store)
    monkeypatch.setattr(WRITER, "MAX_STORE_BYTES", 1024)

    def forbidden(self, *a, **kw):  # pragma: no cover - يجب ألا يُستدعى
        raise AssertionError("read_bytes() loads the whole store before the cap")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    with pytest.raises(WRITER.DraftStoreError):
        WRITER._read_drafts_locked()


def test_gitignore_covers_env_files():
    lines = {line.strip() for line in
             (Path(dashboard.__file__).parent / ".gitignore").read_text(
                 encoding="utf-8").splitlines()}
    assert ".env" in lines
    assert ".env.*" in lines
