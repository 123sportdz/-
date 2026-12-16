"""الأسرار لا تعيش كاملة في النسخ الاحتياطية ولا في سجل التدقيق.

قبل الإصلاح: ``default_redact`` يفحص مفاتيح المستوى الأعلى فقط (المتداخل
وفي القوائم يمر كاملاً، وقائمة JSON عليا لا تُخفى أصلاً)، ولقطة الأدلة
تفحص اسم الملف فقط بقائمة ضيقة (``refresh_token.txt`` و``credentials/``
يمرّان)، وسجل التدقيق يقصّ القيم فقط فيحفظ سراً قصيراً كاملاً ويسمح
للحقول بكتابة ``ts``/``event`` فوق بيانات الحدث.
"""
import json

import reelkit.audit as AUDIT
import reelkit.backup as B


def test_backup_redacts_nested_and_listed_secrets(tmp_path):
    src = tmp_path / "config.json"
    src.write_text(json.dumps({
        "youtube": {"refresh_token": "DUMMY_NESTED_SECRET", "channel": "@x"},
        "items": [{"api_key": "DUMMY_LIST_SECRET"}],
        "password": 12345678,
    }), encoding="utf-8")
    out = B.backup_file(src, backup_dir=tmp_path / "backups")
    raw = out.read_text(encoding="utf-8")
    assert "DUMMY_NESTED_SECRET" not in raw
    assert "DUMMY_LIST_SECRET" not in raw
    assert "12345678" not in raw
    assert json.loads(raw)["youtube"]["channel"] == "@x"


def test_backup_redacts_top_level_json_list(tmp_path):
    src = tmp_path / "jobs.json"
    src.write_text(json.dumps([{"token": "DUMMY_TOP_LIST"}]), encoding="utf-8")
    out = B.backup_file(src, backup_dir=tmp_path / "backups")
    assert "DUMMY_TOP_LIST" not in out.read_text(encoding="utf-8")


def test_evidence_snapshot_skips_secret_like_names_and_dirs(tmp_path):
    root = tmp_path / "evidence"
    (root / "credentials").mkdir(parents=True)
    (root / "license.pdf").write_bytes(b"contract")
    (root / "refresh_token.txt").write_bytes(b"DUMMY")
    (root / "password.txt").write_bytes(b"DUMMY")
    (root / "credentials" / "data.json").write_bytes(b"{}")
    out = B.snapshot_evidence(root, backup_dir=tmp_path / "bk", stamp="20260101-000000")
    snap = tmp_path / "bk" / "20260101-000000"
    assert out["files"] == 1
    assert (snap / "license.pdf").exists()
    assert not (snap / "refresh_token.txt").exists()
    assert not (snap / "password.txt").exists()
    assert not (snap / "credentials" / "data.json").exists()
    assert {"refresh_token.txt", "password.txt",
            "credentials/data.json"} <= set(out["skipped"])


def test_audit_redacts_secret_fields_and_protects_metadata(tmp_path):
    log = tmp_path / "audit.jsonl"
    entry = AUDIT.append_event(
        "publish_result", "job-1", path=str(log),
        token="DUMMY_SHORT", detail={"api_key": "DUMMY_NESTED"},
        event="forged", ts="1999-01-01")
    raw = log.read_text(encoding="utf-8")
    assert "DUMMY_SHORT" not in raw
    assert "DUMMY_NESTED" not in raw
    assert entry["event"] == "publish_result"
    assert entry["job_id"] == "job-1"
    assert entry["ts"] != "1999-01-01"
