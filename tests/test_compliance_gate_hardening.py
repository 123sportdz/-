"""تصليب بوابة الامتثال: لا تفتح خطأً ولا تُغلق خطأً.

ثلاثة عيوب مثبتة قبل الإصلاح:
1. ``active_strikes`` يقرأ أحدث 5000 سطر فقط — 3 إنذارات نشطة تختفي خلف
   5001 مطالبة أحدث فيفتح ``publish_gate``.
2. ``record_strike`` يفحص التكرار ويضيف بلا قفل مشترك — ضغطات متزامنة
   تصنع 3 إنذارات من إنذار واحد (terminated بدل منع 7 أيام).
3. قفل الإنذار الثاني (14 يوماً) ينتهي مبكراً حين يخرج الإنذار الأول من
   نافذة 90 يوماً فيُعاد الحساب كإنذار واحد (7 أيام من الأحدث).
"""
import json
import threading
from datetime import datetime, timedelta, timezone

from reelkit import compliance as C

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def _write_log(path, entries):
    path.write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries),
        encoding="utf-8")


def _strike(ts, video="v"):
    return {"kind": "strike", "ts": C._iso(ts), "job_id": "j", "video_id": video,
            "reason": "copyright"}


def test_gate_stays_closed_when_strikes_buried_under_newer_claims(tmp_path):
    log = tmp_path / "compliance_log.jsonl"
    entries = [_strike(NOW - timedelta(days=d), video=f"v{d}") for d in (3, 2, 1)]
    entries += [{"kind": "claim", "ts": C._iso(NOW), "job_id": "j",
                 "video_id": f"c{i}", "reason": "claim"} for i in range(5001)]
    _write_log(log, entries)
    gate = C.publish_gate(now=NOW, path=str(log))
    assert gate["ok"] is False
    assert gate["restriction"]["level"] == "terminated"
    assert gate["restriction"]["strikes"] == 3


def test_record_strike_concurrent_duplicates_count_once(tmp_path):
    log = str(tmp_path / "compliance_log.jsonl")
    barrier = threading.Barrier(20)

    def hit():
        barrier.wait(timeout=10)
        C.record_strike("j1", "v1", reason="copyright", path=log)

    threads = [threading.Thread(target=hit) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    strikes = [e for e in C.read(path=log, limit=100) if e.get("kind") == "strike"]
    assert len(strikes) == 1
    assert C.restriction(path=log)["level"] == "upload"


def test_second_strike_freeze_survives_first_strike_ageing_out():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    entries = [_strike(base, "v1"), _strike(base + timedelta(days=80), "v2")]
    # اليوم 91: الأول خرج من نافذة 90 يوماً، لكن قفل الثاني (14 يوماً من
    # اليوم 80) يمتد لليوم 94 — لا يفتح قبلها.
    lock = C.restriction(entries, now=base + timedelta(days=91))
    assert lock["level"] == "upload"
    assert lock["blocked_until"] == C._iso(base + timedelta(days=94))
    # وبعد انتهاء القفل فعلاً يفتح.
    after = C.restriction(entries, now=base + timedelta(days=95))
    assert after["level"] == "none"


def test_single_strike_freeze_is_seven_days():
    entries = [_strike(NOW, "v1")]
    lock = C.restriction(entries, now=NOW + timedelta(days=6))
    assert lock["level"] == "upload"
    assert lock["blocked_until"] == C._iso(NOW + timedelta(days=7))
    assert C.restriction(entries, now=NOW + timedelta(days=8))["level"] == "none"
