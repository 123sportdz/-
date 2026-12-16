"""schedule — جدولة النشر في أوقات الذروة (بتوقيت الجزائر UTC+1 افتراضياً).

يوتيوب يدعم `publishAt` مع خصوصية "خاص" → يصير الفيديو عامّاً تلقائياً في الوقت المحدد.
نافذة الذروة للرياضة في المغرب الكبير: 19:00 و 21:30 محلياً (وأقوى يوم الخميس/الجمعة).
"""
import math
from datetime import datetime, timedelta, timezone

PEAK_HOURS = (19.0, 21.5)        # ساعات محلية
TZ_OFFSET = 1                    # Africa/Algiers (UTC+1)


def _local_now(now, tz_offset=TZ_OFFSET):
    """الوقت المحلي **كمنطقة زمنية حقيقية** (مهم: نافذة الذروة بالساعات المحلية)."""
    tz = timezone(timedelta(hours=tz_offset))
    if now is None:
        return datetime.now(timezone.utc).astimezone(tz)
    if now.tzinfo is None:
        return now.replace(tzinfo=tz)
    return now.astimezone(tz)


def _hour_minutes(hours):
    """ساعات ذروة كدقائق من منتصف الليل: تقريب لأقرب دقيقة ولفّ حول اليوم.

    21.999 كانت ترفع ValueError (mm=60) و24.0/السالب كذلك؛ وNaN/نص كانا
    يرفعان أيضاً. القيم غير الصالحة تُتجاهل، والصالحة تُلفّ (24.0 ← 00:00)."""
    out = []
    for h in hours or ():
        try:
            value = float(h)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            out.append(int(round(value * 60)) % (24 * 60))
    return out


def next_slot(now=None, hours=PEAK_HOURS, tz_offset=TZ_OFFSET, min_lead_min=8,
              weekend_boost=True):
    """أقرب موعد نشر في نافذة الذروة (يعيد datetime بـUTC)."""
    tz = timezone(timedelta(hours=tz_offset))
    loc = _local_now(now, tz_offset)
    nxt = loc + timedelta(minutes=min_lead_min)
    minutes = _hour_minutes(hours)
    cands = []
    for d in range(0, 8):
        day = (nxt + timedelta(days=d)).date()
        for total in minutes:
            hh, mm = divmod(total, 60)
            cand = datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz)   # بالتوقيت المحلي
            boost = 0
            if weekend_boost and cand.weekday() in (3, 4):     # خميس/جمعة (0=الإثنين)
                boost = -45                                     # نقدّمها قليلاً
            cand = cand + timedelta(minutes=boost)
            if cand <= nxt:                                     # التحقق بعد التقديم: لا publishAt في الماضي
                continue
            cands.append(cand)
        if cands:
            break
    if not cands:
        return None
    best = sorted(cands)[0]
    return best.astimezone(timezone.utc)


def _as_utc(dt):
    """الساذج (بلا منطقة) يُقرأ UTC — كما في validate_publish_at — لا بتوقيت
    الجهاز: astimezone على ساذج يفترض توقيت الجهاز فينزاح الموعد بصمت."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso_utc(dt):
    """صيغة ISO8601 التي يفهمها يوتيوب (تنتهي بـZ)."""
    if dt is None:
        return None
    return _as_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def describe(dt, tz_offset=TZ_OFFSET):
    """نص عربي مقروء للموعد."""
    if dt is None:
        return "—"
    loc = _as_utc(dt) + timedelta(hours=tz_offset)
    days = ["الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
    return f"{days[loc.weekday()]} {loc.strftime('%H:%M')} (بتوقيت الجزائر)"


def validate_publish_at(value, now=None):
    """Validate a YouTube publishAt value before any publishing side effects."""
    if not isinstance(value, str):
        raise ValueError("صيغة موعد الجدولة غير صالحة — المطلوب ISO مثل 2026-10-04T19:00:00Z")
    try:
        when = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValueError("صيغة موعد الجدولة غير صالحة — المطلوب ISO مثل 2026-10-04T19:00:00Z") from exc
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    else:
        current = current.astimezone(timezone.utc)
    if when <= current - timedelta(minutes=5):
        raise ValueError("موعد الجدولة في الماضي — اختر وقتاً مستقبلياً بصيغة UTC (ينتهي بـ Z)")
    return when


def next_peak_iso(now=None, **kw):
    return iso_utc(next_slot(now, **kw))
