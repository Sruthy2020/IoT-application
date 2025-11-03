"""
NLP like parsing helpers for booking intents.

We extract:
  • room code
  • start/end times (with robust relative/AM-PM handling)
  • attendees and duration

We aim to be deterministic when we can, and gracefully fall back to
`dateparser`/`dateutil`.
"""
# [ENHANCEMENT: NLP Booking Assistant] Natural language -> structured booking extraction.
# We parse inputs like “Book room A101 tomorrow 10 to 12”, validate, then call Master via gateway.
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

try:
    import dateparser  # type: ignore
    from dateparser.search import search_dates  # type: ignore
except Exception:
    dateparser = None
    search_dates = None
    from dateutil import parser as _du_parser  # type: ignore

from . import gateway

# --- Regexes (unchanged core logic, clearer names/docstrings below) ---
ROOM_RE = re.compile(r"\b(?:RM[- ]?\d+|room\s*\d+|[A-Z]{1,3}\d{1,4})\b", re.IGNORECASE)
DURATION_RE = re.compile(r"(?:(?:for|for about|for around)\s*)?(\d+)\s*(hours?|hrs?|minutes?|mins?)\b", re.IGNORECASE)
ATTENDEES_RE = re.compile(r"\bfor\s+(\d+)\b", re.IGNORECASE)
TIME_TO_RE = re.compile(r"\b(?:to|until|-|–)\b\s*(.+)$", re.IGNORECASE)
TIME_RANGE_RE = re.compile(r"(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s*[-–]\s*(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)", re.IGNORECASE)
TIME_ONLY_RE = re.compile(r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b", re.IGNORECASE)
FROM_TIME_RE = re.compile(r"\bfrom\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b", re.IGNORECASE)

IN_MINUTES_RE = re.compile(r"\bin\s+(\d+)\s*(minutes?|mins?)\b", re.IGNORECASE)
IN_DAYS_RE = re.compile(
    r"\b(?:in|after)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\s+days?\b",
    re.IGNORECASE,
)
DAY_AFTER_TOMORROW_RE = re.compile(r"\bday after tomorrow\b", re.IGNORECASE)

_NUM_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20
}

_WEEKDAY_TO_INT = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

def _extract_weekday_anchor(text_lower: str, base: datetime) -> Optional[datetime]:
    """
    If a weekday word (e.g., 'friday', 'next monday') appears,
    return a datetime anchored to that upcoming weekday.
    """
    for name, idx in _WEEKDAY_TO_INT.items():
        if name in text_lower:
            days_ahead = (idx - base.weekday()) % 7
            # if today is the same day but already past the time, push to next week
            if "next" in text_lower or days_ahead == 0:
                days_ahead += 7 if "next" in text_lower or base.weekday() == idx else 0
            return (base + timedelta(days=days_ahead)).replace(hour=0, minute=0, second=0, microsecond=0)
    return None

# --- Parsing helpers ---
def _parse_room(text: str) -> Optional[str]:
    """find a room code if one exists in the text."""
    m = ROOM_RE.search(text or "")
    return m.group(0).strip() if m else None




def _parse_duration_minutes(text: str) -> Optional[int]:
    """extract a duration in minutes (supports hours or minutes tokens)."""
    m = DURATION_RE.search(text or "")
    if not m:
        return None
    n = int(m.group(1))
    unit = m.group(2).lower()
    return n * 60 if unit.startswith(("hour", "hr")) else n




def _parse_attendees(text: str) -> Optional[int]:
    """parse a simple 'for N' style attendee count."""
    m = ATTENDEES_RE.search(text or "")
    return int(m.group(1)) if m else None




def _time_components_from_string(s: str) -> Optional[Tuple[int, int, Optional[str]]]:
    """parse '5', '5:30', '5:30pm', '05.30 am' → (hour, minute, am/pm|None)."""
    s = (s or "").strip().lower().replace(".", ":")
    m = re.match(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", s)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    ampm = m.group(3)
    return hour, minute, ampm




def _build_datetime_for_date_from_time_str(time_str: str, date_obj: datetime) -> Optional[datetime]:
    """deterministically build a datetime from a time string anchored to date_obj."""
    comps = _time_components_from_string(time_str)
    if not comps:
        if dateparser:
            return dateparser.parse(time_str, settings={"RELATIVE_BASE": date_obj, "PREFER_DATES_FROM": "future"})
        else:
            return _du_parser.parse(time_str, default=date_obj)
    hour, minute, ampm = comps
    if ampm == "pm" and hour < 12:
        hour = (hour % 12) + 12
    if ampm == "am" and hour == 12:
        hour = 0
    hour = hour % 24
    return date_obj.replace(hour=hour, minute=minute, second=0, microsecond=0)





def _parse_time_with_base(time_str: str, base: datetime) -> Optional[datetime]:
    """parse a time with a given base; falls back safely."""
    if dateparser:
        try:
            return dateparser.parse(time_str, settings={"RELATIVE_BASE": base, "PREFER_DATES_FROM": "future"})
        except Exception:
            pass
    try:
        return _du_parser.parse(time_str, default=base)
    except Exception:
        return None




def _extract_days_offset(text_lower: str) -> Optional[int]:
    """detect 'in N days' or 'day after tomorrow' and return an int offset."""
    if DAY_AFTER_TOMORROW_RE.search(text_lower):
        return 2
    m = IN_DAYS_RE.search(text_lower)
    if not m:
        return None
    token = m.group(1).lower()
    if token.isdigit():
        return int(token)
    return _NUM_WORDS.get(token)




def _parse_datetime(text: str, base: Optional[datetime] = None) -> Tuple[Optional[datetime], Optional[datetime]]:
    """
    We robustly parse start/end:
      • explicit ranges '1:30 - 2:30'
      • 'from X to/until Y'
      • 'in N minutes' / 'in N days'
      • AM/PM propagation across sides
    """
    text = text or ""
    if not text:
        return None, None

    now = datetime.now()
    base = base or now
    start = end = None
    text_lower = text.lower()

    days_offset = _extract_days_offset(text_lower)

    
    # --- anchor base for relative day keywords or explicit weekdays ---
    weekday_anchor = _extract_weekday_anchor(text_lower, now)
    if days_offset is not None:
        anchor_date = (now + timedelta(days=days_offset)).replace(hour=0, minute=0, second=0, microsecond=0)
    elif weekday_anchor:
        anchor_date = weekday_anchor
    elif "tomorrow" in text_lower:
        anchor_date = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    elif "today" in text_lower:
        anchor_date = now.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        anchor_date = base.replace(second=0, microsecond=0)


    # --- 1) explicit time range like "9 - 9:30 pm" or "1:30-2:30" ---
    m_range = TIME_RANGE_RE.search(text)
    if m_range:
        left_raw, right_raw = m_range.groups()
        left = left_raw.replace(".", ":").strip()
        right = right_raw.replace(".", ":").strip()

        left_c = _time_components_from_string(left)
        right_c = _time_components_from_string(right)
        if left_c and right_c:
            if not left_c[2] and right_c[2]:
                left = f"{left} {right_c[2]}"
            elif left_c[2] and not right_c[2]:
                right = f"{right} {left_c[2]}"

        start = _build_datetime_for_date_from_time_str(left, anchor_date)
        end = _build_datetime_for_date_from_time_str(right, anchor_date)

    if not start:
        m_from = FROM_TIME_RE.search(text)
        if m_from:
            left_raw = m_from.group(1)
            left = left_raw.replace(".", ":").strip()
            tail_m = TIME_TO_RE.search(text)
            if tail_m:
                tail_raw = tail_m.group(1).strip()
                tail_raw = re.split(r"\b(today|tomorrow|in\s+\d+\s+days?)\b", tail_raw, 1, re.IGNORECASE)[0].strip()
                tail = tail_raw.replace(".", ":").strip()

                # propagate am/pm from tail to left or vice versa
                left_comps = _time_components_from_string(left)
                tail_comps = _time_components_from_string(tail)
                if left_comps and tail_comps:
                    if not left_comps[2] and tail_comps[2]:
                        left = f"{left} {tail_comps[2]}"
                    elif left_comps[2] and not tail_comps[2]:
                        tail = f"{tail} {left_comps[2]}"

                if days_offset is not None or "tomorrow" in text_lower or "today" in text_lower:
                    start = _build_datetime_for_date_from_time_str(left, anchor_date)
                    end = _build_datetime_for_date_from_time_str(tail, anchor_date)
                else:
                    start = _parse_time_with_base(left, anchor_date)
                    end = _parse_time_with_base(tail, start or anchor_date)
            else:
                start = _build_datetime_for_date_from_time_str(left, anchor_date)

    if not start:
        m_in = IN_MINUTES_RE.search(text)
        if m_in:
            minutes = int(m_in.group(1))
            start = now + timedelta(minutes=minutes)
            end = start + timedelta(minutes=60)

    if not start and search_dates:
        try:
            res = search_dates(text, settings={"PREFER_DATES_FROM": "future"}, languages=None, add_detected_language=True)
            if res:
                dt = res[0][1]
                if isinstance(dt, datetime):
                    start = dt
        except Exception:
            pass

    if start and not end:
        m_tail = TIME_TO_RE.search(text)
        if m_tail:
            end = _build_datetime_for_date_from_time_str(m_tail.group(1).strip(), anchor_date)
        else:
            dur = _parse_duration_minutes(text) or 60
            end = start + timedelta(minutes=dur)

    if start and end and end <= start:
        end = end + timedelta(days=1)

    return start, end




# [ENHANCEMENT: NLP Booking Assistant] Core parser: extracts room/date/time tokens from free text.
def parse_booking_text(text: str) -> Dict:
    """parse free-form booking text into a structured dict for UI/flow."""
    text = (text or "").strip()

    # --- NEW: normalize polite prefixes ---
    polite_prefixes = [
        r"^(i\s+want\s+to\s+)",
        r"^(can\s+you\s+please\s+)",
        r"^(can\s+you\s+)",
        r"^(could\s+you\s+please\s+)",
        r"^(could\s+you\s+)",
        r"^(please\s+)",
        r"^(may\s+i\s+)",
        r"^(i'?d\s+like\s+to\s+)",
        r"^(i\s+would\s+like\s+to\s+)",
        r"^(i\s+need\s+to\s+)",
        r"^(book\s+me\s+a\s+)",
    ]
    for p in polite_prefixes:
        text = re.sub(p, "", text, flags=re.IGNORECASE).strip()

    room = _parse_room(text)
    attendees = _parse_attendees(text)
    start_dt, end_dt = _parse_datetime(text)

    duration = None
    if start_dt and end_dt:
        duration = int((end_dt - start_dt).total_seconds() // 60)
    else:
        duration = _parse_duration_minutes(text) or 60

    return {
        "raw": text,
        "room": room,
        "start": start_dt.isoformat() if start_dt else None,
        "end": end_dt.isoformat() if end_dt else None,
        "duration_minutes": duration,
        "attendees": attendees,
    }

# [ENHANCEMENT: NLP Booking Assistant] Validation against known rooms + times before submitting.
def validate_parsed(parsed: Dict) -> Tuple[bool, List[str]]:
    """validate required slots for booking flow."""
    missing: List[str] = []
    if not parsed.get("start"):
        missing.append("start")
    if not parsed.get("end") and not parsed.get("duration_minutes"):
        missing.append("end/duration")
    return (len(missing) == 0, missing)





def create_booking_from_text(agent_user_id: int, parsed: Dict) -> Dict:
    """
    Search rooms, resolve the requested room (if any), and book the first
    available candidate when needed.

    Returns:
        dict with {"ok": bool, ...}
    """
    ok, missing = validate_parsed(parsed)
    if not ok:
        return {"ok": False, "error": "missing_slots", "missing": missing, "parsed": parsed}

    start_iso = parsed.get("start")
    end_iso = parsed.get("end")
    room_code = parsed.get("room")
    attendees = parsed.get("attendees")  # kept for future routing/filtering

    try:
        candidates = gateway.search_rooms(start_ts=start_iso, end_ts=end_iso)
    except Exception as e:
        return {"ok": False, "error": "search_rooms_failed", "detail": str(e), "parsed": parsed}

    available_rooms = [r for r in candidates if r.get("available")]
    if not available_rooms:
        return {"ok": False, "error": "no_rooms", "parsed": parsed}

    room_id = None
    if room_code:
        rc_norm = room_code.strip().lower()
        for r in available_rooms:
            ccode = (r.get("code") or "").strip().lower()
            if ccode == rc_norm or ccode.endswith(rc_norm) or rc_norm in ccode:
                room_id = r.get("room_id") or r.get("id") or r.get("roomId")
                break
        if not room_id:
            return {"ok": False, "error": "requested_room_not_available", "parsed": parsed, "candidates": available_rooms}

    if not room_id:
        first = available_rooms[0]
        room_id = first.get("room_id") or first.get("id") or first.get("roomId")

    if not room_id:
        return {"ok": False, "error": "could_not_resolve_room_id", "parsed": parsed, "candidates": available_rooms}

    try:
        ok2, msg, booking = gateway.book_room(user_id=agent_user_id, room_id=room_id, start_ts=start_iso, end_ts=end_iso)
        if not ok2:
            return {"ok": False, "error": "booking_failed", "reason": msg}
        return {"ok": True, "booking": booking}
    except Exception as e:
        return {"ok": False, "error": "exception", "detail": str(e), "parsed": parsed}
