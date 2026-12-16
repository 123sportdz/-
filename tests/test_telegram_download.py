"""تنزيل فيديو تيليجرام: مخططات آمنة فقط وسقف حجم صارم.

قبل الإصلاح كان ``ChannelFeed.download`` يقبل ``file://`` (ينسخ ملفاً محلياً
إلى وجهة التنزيل) ويتدفق بلا أي سقف حجم — رابط/صفحة خبيثة أو خادم معطوب
يملأ القرص. لوحة التحكم تسقف تنزيلها عند ``REEL_MAX_UPLOAD_BYTES``؛
هذا المسار (المستعمل من autopilot) كان الاستثناء الوحيد.
"""
import pytest

from reelkit.publish import telegram
from reelkit.publish.telegram import ChannelFeed


class _FakeResponse:
    def __init__(self, body, headers=None):
        self._body = body
        self._pos = 0
        self.headers = headers or {}
        self.read_calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        self.read_calls += 1
        if self._pos >= len(self._body):
            return b""
        end = len(self._body) if n is None or n < 0 else min(len(self._body), self._pos + n)
        chunk = self._body[self._pos:end]
        self._pos = end
        return chunk


def _install_fake(monkeypatch, responses):
    """responses: dict url -> _FakeResponse؛ أي رابط آخر يفشل كشبكة."""
    def fake_urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url not in responses:
            raise OSError(f"unexpected url {url}")
        return responses[url]
    monkeypatch.setattr(telegram.urllib.request, "urlopen", fake_urlopen)


def test_download_rejects_file_scheme(tmp_path):
    src = tmp_path / "secret.txt"
    src.write_bytes(b"x" * 30000)
    dest = tmp_path / "out.mp4"
    with pytest.raises(Exception):
        ChannelFeed("chan").download(f"file://{src}", str(dest))
    assert not dest.exists()
    assert not (tmp_path / "out.mp4.part").exists()


@pytest.mark.parametrize("url", ["ftp://example.com/v.mp4", "data:video/mp4;base64,AAAA",
                                 "//example.com/v.mp4", "https:///v.mp4", ""])
def test_download_rejects_non_http_schemes(tmp_path, url):
    dest = tmp_path / "out.mp4"
    with pytest.raises(Exception):
        ChannelFeed("chan").download(url, str(dest))
    assert not dest.exists()


def test_download_aborts_oversized_stream_without_content_length(tmp_path, monkeypatch):
    body = b"y" * 300_000
    _install_fake(monkeypatch, {"https://cdn.example/v.mp4": _FakeResponse(body)})
    dest = tmp_path / "out.mp4"
    with pytest.raises(RuntimeError, match="تجاوز|الحد|كبير"):
        ChannelFeed("chan").download("https://cdn.example/v.mp4", str(dest), max_bytes=100_000)
    assert not dest.exists()
    assert not (tmp_path / "out.mp4.part").exists()


def test_download_rejects_declared_oversize_before_reading_body(tmp_path, monkeypatch):
    resp = _FakeResponse(b"y" * 300_000, headers={"Content-Length": "300000"})
    _install_fake(monkeypatch, {"https://cdn.example/v.mp4": resp})
    dest = tmp_path / "out.mp4"
    with pytest.raises(RuntimeError, match="تجاوز|الحد|كبير"):
        ChannelFeed("chan").download("https://cdn.example/v.mp4", str(dest), max_bytes=100_000)
    assert resp.read_calls == 0
    assert not dest.exists()


def test_download_within_cap_succeeds_atomically(tmp_path, monkeypatch):
    body = b"z" * 50_000
    _install_fake(monkeypatch, {
        "https://cdn.example/v.mp4": _FakeResponse(body, headers={"Content-Length": str(len(body))}),
    })
    dest = tmp_path / "out.mp4"
    seen = []
    out = ChannelFeed("chan").download(
        "https://cdn.example/v.mp4", str(dest), progress=seen.append, max_bytes=100_000)
    assert out == str(dest)
    assert dest.read_bytes() == body
    assert not (tmp_path / "out.mp4.part").exists()
    assert seen and seen[-1] == pytest.approx(1.0)


def test_download_falls_back_to_next_url_after_bad_scheme(tmp_path, monkeypatch):
    body = b"z" * 50_000
    _install_fake(monkeypatch, {
        "https://cdn.example/v.mp4": _FakeResponse(body, headers={"Content-Length": str(len(body))}),
    })
    dest = tmp_path / "out.mp4"
    out = ChannelFeed("chan").download(
        ["file:///etc/passwd", "https://cdn.example/v.mp4"], str(dest), max_bytes=100_000)
    assert out == str(dest)
    assert dest.read_bytes() == body


def test_download_still_rejects_truncated_body(tmp_path, monkeypatch):
    _install_fake(monkeypatch, {
        "https://cdn.example/v.mp4": _FakeResponse(b"z" * 50_000,
                                                   headers={"Content-Length": "90000"}),
    })
    dest = tmp_path / "out.mp4"
    with pytest.raises(RuntimeError, match="ناقص"):
        ChannelFeed("chan").download("https://cdn.example/v.mp4", str(dest), max_bytes=100_000)
    assert not dest.exists()
