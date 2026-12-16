"""شريحة 3 (أ): تضييق _path_allowed ومهلة إجمالية للتنزيل.

قبل الإصلاح: _path_allowed يسمح بجذر المشروع كاملاً (config.json والتوكنات
والمصدر كمدخل مهمة)، وautomation_folder=/ يوسّع لجذر القرص كاملاً،
والتنزيل بلا مهلة إجمالية فيحتجز خيطاً بتقطير بطيء حتى سقف 4GiB.
"""
import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import dashboard


@pytest.fixture()
def tree(monkeypatch, tmp_path):
    """جذر مشروع وهمي: incoming/watch/outputs + ملفات حساسة في الجذر."""
    root = tmp_path / "proj"
    for name in ("incoming", "watch", "outputs", "media_in"):
        (root / name).mkdir(parents=True)
    (root / "incoming" / "clip.mp4").write_bytes(b"v")
    (root / "watch" / "clip.mp4").write_bytes(b"v")
    (root / "outputs" / "reel_1.mp4").write_bytes(b"v")
    (root / "media_in" / "clip.mp4").write_bytes(b"v")
    (root / "config.json").write_text("{}")
    (root / "dashboard.py").write_text("# source")
    (root / ".env").write_text("SECRET=x")
    (root / "telegram_token.txt").write_text("tok")
    (root / "incoming" / "config.json").write_text("{}")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "clip.mp4").write_bytes(b"v")
    (outside / "client_secret.json").write_text("{}")
    monkeypatch.setattr(dashboard, "ROOT", root)
    monkeypatch.setattr(dashboard, "INCOMING", root / "incoming")
    monkeypatch.setattr(dashboard, "WATCH", root / "watch")
    monkeypatch.setattr(dashboard, "OUT", root / "outputs")
    monkeypatch.setattr(dashboard, "CONFIG_FILE", root / "config.json")
    monkeypatch.setattr(dashboard, "CFG", {"automation_folder": "watch"})
    monkeypatch.delenv("REEL_ALLOW_DIRS", raising=False)
    return root, outside


# ---------------------------------------------------------------- path allowed
def test_legit_media_dirs_allowed(tree):
    root, _ = tree
    assert dashboard._path_allowed(root / "incoming" / "clip.mp4")
    assert dashboard._path_allowed(root / "watch" / "clip.mp4")
    assert dashboard._path_allowed(root / "outputs" / "reel_1.mp4")


def test_project_root_config_blocked(tree):
    root, _ = tree
    assert not dashboard._path_allowed(root / "config.json")


def test_project_root_source_blocked(tree):
    root, _ = tree
    assert not dashboard._path_allowed(root / "dashboard.py")


def test_project_root_env_and_token_blocked(tree):
    root, _ = tree
    assert not dashboard._path_allowed(root / ".env")
    assert not dashboard._path_allowed(root / "telegram_token.txt")


def test_sensitive_name_inside_allowed_dir_blocked(tree):
    root, _ = tree
    assert not dashboard._path_allowed(root / "incoming" / "config.json")


def test_symlink_inside_allowed_dir_pointing_out_blocked(tree):
    root, outside = tree
    link = root / "incoming" / "link.mp4"
    try:
        os.symlink(outside / "clip.mp4", link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    assert not dashboard._path_allowed(link)


def test_traversal_out_of_allowed_dir_blocked(tree):
    root, _ = tree
    assert not dashboard._path_allowed(root / "incoming" / ".." / "config.json")
    assert not dashboard._path_allowed(root / "incoming" / ".." / "dashboard.py")


def test_automation_folder_filesystem_root_does_not_widen(tree, monkeypatch):
    root, outside = tree
    monkeypatch.setattr(dashboard, "CFG", {"automation_folder": "/"})
    assert not dashboard._path_allowed(outside / "clip.mp4")
    assert not dashboard._path_allowed(root / "config.json")


def test_automation_folder_project_root_does_not_widen(tree, monkeypatch):
    root, _ = tree
    (root / "loose.mp4").write_bytes(b"v")
    monkeypatch.setattr(dashboard, "CFG", {"automation_folder": str(root)})
    assert not dashboard._path_allowed(root / "loose.mp4")
    assert not dashboard._path_allowed(root / "config.json")


def test_automation_folder_custom_absolute_dir_allowed(tree, monkeypatch):
    _, outside = tree
    monkeypatch.setattr(dashboard, "CFG", {"automation_folder": str(outside)})
    assert dashboard._path_allowed(outside / "clip.mp4")
    # حتى داخل مجلد مسموح صراحة: ملفات الاعتماد تبقى محجوبة بالاسم
    assert not dashboard._path_allowed(outside / "client_secret.json")


def test_automation_folder_relative_subdir_allowed(tree, monkeypatch):
    root, _ = tree
    monkeypatch.setattr(dashboard, "CFG", {"automation_folder": "media_in"})
    assert dashboard._path_allowed(root / "media_in" / "clip.mp4")


def test_reel_allow_dirs_custom_allowed_but_root_rejected(tree, monkeypatch):
    _, outside = tree
    monkeypatch.setenv("REEL_ALLOW_DIRS", str(outside))
    assert dashboard._path_allowed(outside / "clip.mp4")
    monkeypatch.setenv("REEL_ALLOW_DIRS", "/")
    assert not dashboard._path_allowed(outside / "clip.mp4")


# ---------------------------------------------------------------- download deadline
class _FakeResp:
    def __init__(self, chunks, on_read=None):
        self._chunks = list(chunks)
        self._on_read = on_read

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self.read1(n)

    def read1(self, n=-1):
        if self._on_read:
            self._on_read()
        return self._chunks.pop(0) if self._chunks else b""

    def close(self):
        pass


def _download_env(monkeypatch, tmp_path):
    incoming = tmp_path / "incoming"
    incoming.mkdir(exist_ok=True)
    monkeypatch.setattr(dashboard, "INCOMING", incoming)
    monkeypatch.setattr(
        dashboard.subprocess, "run",
        lambda *a, **kw: SimpleNamespace(stdout="h264\n", returncode=0))
    return incoming


def test_download_timeout_constant_sane():
    assert 60 <= dashboard.DOWNLOAD_TIMEOUT_SECONDS <= 86400


def test_slow_drip_download_hits_total_deadline_and_cleans_part(
        monkeypatch, tmp_path):
    incoming = _download_env(monkeypatch, tmp_path)
    clock = [1000.0]
    monkeypatch.setattr(dashboard.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(dashboard, "DOWNLOAD_TIMEOUT_SECONDS", 25)
    # تقطير: كل قراءة تقدّم الساعة 10 ثوانٍ ولا تنتهي بسرعة
    resp = _FakeResp([b"x" * 1024] * 20,
                     on_read=lambda: clock.__setitem__(0, clock[0] + 10))
    monkeypatch.setattr(dashboard, "_pinned_open", lambda url, timeout=300: resp)
    with pytest.raises(HTTPException) as exc:
        dashboard._download_to_local("https://cdn.example/v.mp4")
    assert exc.value.status_code == 504
    assert list(incoming.iterdir()) == []  # لا .part ولا ملف جزئي متبقٍّ


def test_fast_download_still_completes_without_part(monkeypatch, tmp_path):
    incoming = _download_env(monkeypatch, tmp_path)
    resp = _FakeResp([b"x" * 60000, b""])
    monkeypatch.setattr(dashboard, "_pinned_open", lambda url, timeout=300: resp)
    path, _caption = dashboard._download_to_local("https://cdn.example/v.mp4")
    assert os.path.exists(path)
    assert [p.name for p in incoming.iterdir() if p.suffix == ".part"] == []


def test_automation_folder_root_rejected_at_set_time(tree, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(dashboard, "_DASH_TOKEN", "t3")
    monkeypatch.setattr(dashboard, "save_cfg", lambda: True)
    client = TestClient(dashboard.app, raise_server_exceptions=False)
    auth = {"Authorization": "Bearer t3"}
    for bad in ("/", str(tree[0])):
        resp = client.post("/api/automation", headers=auth,
                           json={"folder": bad, "enabled": False})
        assert resp.status_code == 400, bad
    resp = client.post("/api/automation", headers=auth,
                       json={"folder": "watch", "enabled": False})
    assert resp.status_code == 200
