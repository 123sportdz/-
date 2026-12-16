"""سجل أصول بأخطاء بنيوية لا يفتح بوابة النشر العام.

قبل الإصلاح: معرّف أصل مكرر أو غير صالح يُسجَّل في ``errors`` العامة فقط،
بينما حالة كل أصل والحالة العامة تبقى ``allowed_within_declared_scope``
فيمر النشر العام رغم خطأ معلن في السجل نفسه.
"""
from reelkit import rights


def _asset(root, asset_id, media_type="video"):
    (root / f"{asset_id}.bin").write_bytes(b"evidence")
    return {
        "asset_id": asset_id,
        "source_reference": f"{asset_id}-source",
        "media_type": media_type,
        "rights_holder": "صاحب الحق",
        "permission_type": "own",
        "platforms_allowed": ["youtube", "telegram"],
        "review_status": "reviewed",
        "reviewed_by": "operator",
        "evidence_reference": f"{asset_id}-ref",
        "evidence_path": f"{asset_id}.bin",
    }


def _payload(assets):
    return {
        "rights_basis": "licensed",
        "source_reference": "https://example.test/source",
        "evidence_reference": "license-2026-01.pdf",
        "visual_rights_confirmed": True,
        "audio_rights_confirmed": True,
        "evidence_reviewed": True,
        "youtube_scope_confirmed": True,
        "rights_acknowledged": True,
        "assets": assets,
    }


def test_duplicate_asset_id_blocks_public_publish(tmp_path):
    root = tmp_path / "evidence"
    root.mkdir()
    assets = [_asset(root, "dup"), _asset(root, "dup", media_type="music")]
    result = rights.validate_youtube_publish(
        _payload(assets), privacy="public", evidence_root=root)
    assert result["ok"] is False
    assert result["asset_status"] != "allowed_within_declared_scope"


def test_invalid_asset_id_blocks_public_publish(tmp_path):
    root = tmp_path / "evidence"
    root.mkdir()
    bad = _asset(root, "clip")
    bad["asset_id"] = "bad id with spaces!"
    assets = [bad, _asset(root, "music", media_type="music")]
    result = rights.validate_youtube_publish(
        _payload(assets), privacy="public", evidence_root=root)
    assert result["ok"] is False
    assert result["asset_status"] != "allowed_within_declared_scope"


def test_valid_asset_pair_still_passes(tmp_path):
    root = tmp_path / "evidence"
    root.mkdir()
    assets = [_asset(root, "clip"), _asset(root, "music", media_type="music")]
    result = rights.validate_youtube_publish(
        _payload(assets), privacy="public", evidence_root=root)
    assert result["ok"] is True
