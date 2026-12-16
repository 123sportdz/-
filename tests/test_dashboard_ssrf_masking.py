"""حارس SSRF وإخفاء أسرار الإعدادات.

قبل الإصلاح: نطاق CGNAT ‏(100.64.0.0/10، Tailscale) يمر لأن الفحص يعدد
is_private/is_loopback... ولا يشترط is_global؛ وفشل حلّ DNS يمر بصمت
(fail-open) فيعيد الاتصال الحلّ وحده. و``masked`` يكشف أول 6 أحرف من كل
سر ويترك ``tg_proxy`` (قد يحمل user:password@) و``tg_phone`` كاملين.
"""
import socket

import pytest
from fastapi import HTTPException

import dashboard


def test_ssrf_blocks_cgnat_range():
    with pytest.raises(HTTPException) as exc:
        dashboard._safe_public_url("http://100.64.0.1:8080/x.mp4")
    assert exc.value.status_code == 400


def test_ssrf_fails_closed_on_dns_error(monkeypatch):
    def boom(host, port, *a, **kw):
        raise socket.gaierror("no such host")
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    with pytest.raises(HTTPException) as exc:
        dashboard._safe_public_url("http://example.invalid/x.mp4")
    assert exc.value.status_code == 400


def test_ssrf_blocks_when_any_answer_is_private(monkeypatch):
    answers = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0)),
    ]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: answers)
    with pytest.raises(HTTPException):
        dashboard._safe_public_url("http://rebind.example/x.mp4")


def test_ssrf_allows_public_literal():
    dashboard._safe_public_url("http://8.8.8.8/x.mp4")  # لا استثناء


def test_masked_hides_proxy_phone_and_key_prefix():
    out = dashboard.masked({
        "gemini_api_key": "DUMMYKEYVALUE123",
        "tg_proxy": "socks5://user:DUMMYPASS@host:1080",
        "tg_phone": "+213600000000",
        "brand_name": "Elhadath",
    })
    assert "DUMMYKEY" not in out["gemini_api_key"]
    assert "DUMMYPASS" not in out["tg_proxy"]
    assert "600000000" not in out["tg_phone"]
    assert out["brand_name"] == "Elhadath"
