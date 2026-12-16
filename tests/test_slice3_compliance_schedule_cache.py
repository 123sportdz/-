"""Slice 3 part B: cross-process strike race, schedule edges, cache guards."""
import multiprocessing as mp
import os
import time
from datetime import datetime, timezone

import pytest

from reelkit import cache, compliance, schedule


# --------------------------------------------------------------- compliance
def _strike_worker(path, video_id, barrier):
    barrier.wait(timeout=30)
    compliance.record_strike("job", video_id, reason="copyright", path=path)


def _run_strikes(path, video_ids):
    ctx = mp.get_context("spawn")
    barrier = ctx.Barrier(len(video_ids))
    procs = [ctx.Process(target=_strike_worker, args=(path, v, barrier))
             for v in video_ids]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
    assert all(p.exitcode == 0 for p in procs), [p.exitcode for p in procs]


def _prefill(path, n=2000):
    # A fat ledger widens the read-modify-write window so the race is real.
    with open(path, "w", encoding="utf-8") as fh:
        for i in range(n):
            fh.write('{"ts": "2026-01-01T00:00:00+00:00", "kind": "claim",'
                     f' "job_id": "j{i}", "video_id": "v{i}", "reason": "x"}}\n')


def _strike_count(path):
    return sum(1 for e in compliance.read(path=path, limit=None)
               if e.get("kind") == "strike")


def test_same_strike_from_many_processes_recorded_once(tmp_path):
    path = str(tmp_path / "compliance_log.jsonl")
    _prefill(path)
    _run_strikes(path, ["vid1"] * 12)
    assert _strike_count(path) == 1


def test_distinct_strikes_from_many_processes_none_lost(tmp_path):
    path = str(tmp_path / "compliance_log.jsonl")
    _prefill(path)
    _run_strikes(path, [f"vid{i}" for i in range(12)])
    assert _strike_count(path) == 12


# ----------------------------------------------------------------- schedule
MON_10UTC = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)  # 11:00 Algiers


def test_next_slot_hour_rounding_to_60_minutes_does_not_raise():
    slot = schedule.next_slot(now=MON_10UTC, hours=(21.999,))
    assert slot == datetime(2026, 12, 14, 21, 0, tzinfo=timezone.utc)  # 22:00 local


def test_next_slot_wraps_out_of_range_hours():
    assert schedule.next_slot(now=MON_10UTC, hours=(24.0,)) == \
        datetime(2026, 12, 14, 23, 0, tzinfo=timezone.utc)   # 00:00 local next day
    assert schedule.next_slot(now=MON_10UTC, hours=(-1.0,)) == \
        datetime(2026, 12, 14, 22, 0, tzinfo=timezone.utc)   # 23:00 local


def test_next_slot_ignores_non_finite_and_non_numeric_hours():
    slot = schedule.next_slot(now=MON_10UTC,
                              hours=(float("nan"), float("inf"), "x", None, 19.0))
    assert slot == datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)  # 19:00 local
    assert schedule.next_slot(now=MON_10UTC, hours=(float("nan"),)) is None


@pytest.fixture
def foreign_device_tz(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("tzset unavailable on this platform")
    monkeypatch.setenv("TZ", "EST5")  # device tz = UTC-5, not Algiers/UTC
    time.tzset()
    yield
    monkeypatch.delenv("TZ", raising=False)
    time.tzset()


def test_iso_utc_treats_naive_as_utc_not_device_tz(foreign_device_tz):
    assert schedule.iso_utc(datetime(2026, 12, 14, 21, 0)) == "2026-12-14T21:00:00Z"


def test_describe_treats_naive_as_utc_not_device_tz(foreign_device_tz):
    # 21:00 UTC = 22:00 in Algiers, Monday 2026-12-14.
    assert schedule.describe(datetime(2026, 12, 14, 21, 0)) == \
        "الإثنين 22:00 (بتوقيت الجزائر)"


# -------------------------------------------------------------------- cache
DEFAULT_CAP = 2048 * 1024 * 1024


@pytest.mark.parametrize("value", ["-100", "0", "-0.5", "nan", "inf", "garbage", ""])
def test_max_bytes_invalid_env_falls_back_to_default(monkeypatch, value):
    monkeypatch.setenv("REEL_CACHE_MAX_MB", value)
    assert cache.max_bytes() == DEFAULT_CAP


def test_max_bytes_valid_env(monkeypatch):
    monkeypatch.setenv("REEL_CACHE_MAX_MB", "1")
    assert cache.max_bytes() == 1024 * 1024


def _cache_file(tmp_path, name, size, mtime):
    p = tmp_path / "detect" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)
    os.utime(p, (mtime, mtime))
    return p


def test_evict_negative_cap_deletes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("REEL_CACHE_DIR", str(tmp_path))
    keep = _cache_file(tmp_path, "a.npy", 100, 1000)
    assert cache.evict(cap=-1, force=True) == (0, 0)
    assert keep.exists()


def test_evict_lru_oldest_first_down_to_80_percent(tmp_path, monkeypatch):
    monkeypatch.setenv("REEL_CACHE_DIR", str(tmp_path))
    old = _cache_file(tmp_path, "old.npy", 100, 1000)
    mid = _cache_file(tmp_path, "mid.npy", 100, 2000)
    new = _cache_file(tmp_path, "new.npy", 100, 3000)
    tmp = _cache_file(tmp_path, "wip.123.tmp", 100, 500)  # in-flight write
    ndel, freed = cache.evict(cap=200, force=True)  # 300 counted (.tmp excluded) > 200, target 160
    assert (ndel, freed) == (2, 200)
    assert not old.exists() and not mid.exists()
    assert new.exists() and tmp.exists()


def test_evict_under_cap_deletes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("REEL_CACHE_DIR", str(tmp_path))
    keep = _cache_file(tmp_path, "a.npy", 100, 1000)
    assert cache.evict(cap=1000, force=True) == (0, 0)
    assert keep.exists()


def test_save_load_roundtrip_and_key_sensitivity(tmp_path, monkeypatch):
    monkeypatch.setenv("REEL_CACHE_DIR", str(tmp_path))
    import numpy as np
    sig = {"path": "/x.mp4", "size": 1, "mtime": 2}
    key = cache.make_key("detect", sig, {"conf": 0.5})
    assert key != cache.make_key("detect", sig, {"conf": 0.6})
    assert cache.load("detect", key) is None
    assert cache.save("detect", key, np.arange(3)) is True
    assert list(cache.load("detect", key)) == [0, 1, 2]
    assert cache.size_bytes() > 0
