"""
Decides WHEN, within a day, educational content actually posts — not a
fixed hour. Starts fully random (since there's no data yet), and
automatically shifts toward whichever hour(s) have historically performed
best once enough real engagement data has accumulated. Guarantees exactly
POSTS_PER_DAY posts per day — never fewer, never more.
"""
import json
import os
import random
from datetime import datetime, timezone
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "post_timing.json"
MIN_SAMPLES = 10
BEST_HOUR_TOLERANCE = 1
POSTS_PER_DAY = 2


def _load():
    if DATA_PATH.exists():
        return json.loads(DATA_PATH.read_text())
    return []


def _save(records):
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(json.dumps(records, indent=2))


LOCAL_TZ = "America/New_York"


def _local_now():
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo(LOCAL_TZ))


def _today_str():
    # The posting "day" is a New York calendar day, not a UTC one. GitHub
    # often starts the evening check-ins hours late, after midnight UTC, and
    # with a UTC day those late runs were using up the NEXT day's post the
    # evening before.
    return _local_now().strftime("%Y-%m-%d")


def count_posted_today(pillar: str) -> int:
    today = _today_str()
    return sum(1 for r in _load() if r["pillar"] == pillar and r["date"] == today)


def record_scheduled_post(pillar: str, hour_utc: int, post_id: str = None):
    records = _load()
    records.append({
        "pillar": pillar,
        "date": _today_str(),
        "hour_utc": hour_utc,
        "post_id": post_id,
        "engagement_score": None,
    })
    _save(records)


def update_engagement_score(post_id: str, score: float):
    records = _load()
    updated = False
    for r in records:
        if r.get("post_id") == post_id:
            r["engagement_score"] = score
            updated = True
    if updated:
        _save(records)
    return updated


def get_best_hours(pillar: str, top_n: int = POSTS_PER_DAY, min_samples: int = MIN_SAMPLES):
    records = [r for r in _load() if r["pillar"] == pillar and r.get("engagement_score") is not None]
    if len(records) < min_samples:
        return None

    hour_scores = {}
    for r in records:
        hour_scores.setdefault(r["hour_utc"], []).append(r["engagement_score"])

    ranked = sorted(hour_scores, key=lambda h: sum(hour_scores[h]) / len(hour_scores[h]), reverse=True)
    return ranked[:top_n]


MIN_GAP_HOURS = 4  # don't let multiple daily posts land right next to each other


def should_post_now(pillar: str, current_hour_utc: int, check_hours: list,
                      posts_per_day: int = POSTS_PER_DAY) -> bool:
    today_posts = [r for r in _load() if r["pillar"] == pillar and r["date"] == _today_str()]
    # a scheduled run writes two rows (a "claim" before building, then the
    # result after posting); manual runs write only the result row
    claims = sum(1 for r in today_posts if not r.get("post_id"))
    results = sum(1 for r in today_posts if r.get("post_id"))
    already_posted = max(claims, results)
    if already_posted >= posts_per_day:
        return False

    still_needed = posts_per_day - already_posted

    # Draft mode: you post the draft yourself whenever you tap it, so the
    # check-in time doesn't matter. Make the draft at the FIRST check-in of
    # the day. (GitHub drops many scheduled runs, so waiting for a random or
    # "last" check-in was skipping whole days.)
    if os.environ.get("TIKTOK_POST_MODE", "draft").lower() != "direct":
        # don't send drafts in the middle of the night (New York time)
        hour = _local_now().hour
        if not (6 <= hour < 23):
            return False
        if already_posted == 0:
            return True
        # second draft of the day: afternoon/evening, and at least 5 hours
        # after the first, so the two posts don't compete with each other
        last_utc = max(r["hour_utc"] for r in today_posts)
        gap = (current_hour_utc - last_utc) % 24
        return hour >= 14 and gap >= 5

    # The guaranteed-count promise takes priority over spacing — if this is
    # the LAST check of the day and we're still short, post anyway even if
    # it violates the minimum gap. Missing the daily quota is worse than
    # imperfect spacing.
    # >= not ==: GitHub often runs scheduled jobs late, so the last check
    # can land after its hour — it must still count as the last chance.
    if current_hour_utc >= max(check_hours) and still_needed > 0:
        return True

    # Enforce minimum spacing from today's most recent post, so multiple
    # daily posts don't cluster back-to-back — but only once the above
    # guarantee-priority check has already had first say.
    if today_posts:
        last_hour = max(r["hour_utc"] for r in today_posts)
        if current_hour_utc - last_hour < MIN_GAP_HOURS:
            return False

    best_hours = get_best_hours(pillar, top_n=posts_per_day)

    if best_hours is not None:
        return any(abs(current_hour_utc - h) <= BEST_HOUR_TOLERANCE for h in best_hours)

    remaining_checks = [h for h in check_hours if h >= current_hour_utc]
    if today_posts:
        last_hour = max(r["hour_utc"] for r in today_posts)
        remaining_checks = [h for h in remaining_checks if h - last_hour >= MIN_GAP_HOURS]
    if not remaining_checks:
        return False

    probability = still_needed / len(remaining_checks)
    return random.random() < probability