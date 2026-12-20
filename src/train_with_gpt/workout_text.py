"""Planned ride and run workouts: structured steps <-> intervals.icu's workout text.

intervals.icu only accepts a workout's structure as text in the event's
`description` (its workout-builder syntax; posting `workout_doc` directly isn't
supported). It parses that text into `workout_doc`, which is what comes back
when the event is read. So the tools take structured steps, check them, and
render the text here; reading back goes through `format_workout_doc`.

Syntax used (intervals.icu "Workout Builder Syntax Quick Guide"):
    - Warmup 10m ramp 120-200w 90rpm      one step per "-" line
    4x                                    repeat block, blank line before and after
    - 8m 250w 90-95rpm
    - 800mtr 4:05/km-4:10/km Pace         distance in mtr/km; absolute pace
Nested repeats are not supported by intervals.icu. Targets are always absolute
(watts for rides, pace for runs), worked out by the coach from the athlete's
thresholds, so what's agreed is what lands on the calendar.
"""

import re
from typing import Any, Optional

MAX_STEP_SECONDS = 6 * 3600
MAX_TOTAL_SECONDS = 8 * 3600
MAX_WATTS = 2500
MIN_CADENCE, MAX_CADENCE = 30, 200
MIN_REPEAT, MAX_REPEAT = 2, 50
MAX_STEPS = 60
MAX_LABEL_LENGTH = 40
MAX_NAME_LENGTH = 100
MAX_NOTES_LENGTH = 2000
MIN_PACE, MAX_PACE = 120, 900  # seconds per km: 2:00/km to 15:00/km
MAX_STEP_METERS = {"Ride": 100_000, "Run": 50_000}

# Letters, spaces and light punctuation only: digits, % or ^ in a cue could be
# read by intervals.icu as a duration, target or timed prompt.
_LABEL_RE = re.compile(r"^[^\W\d_](?:[^\W\d_]|[ '&/(),.!?-])*$")
# Workout-builder keywords intervals.icu reads anywhere in a step, so a label
# containing one would change the step: "press lap" makes it last until the lap
# button is pressed (Garmin), the others change or switch off the target, and
# a distance unit could be read with the step's distance.
_RESERVED_LABEL_RE = re.compile(
    r"\b(press\s+lap|ramp|free\s*ride|pace|hr|lthr|mmp|rpm|km|mtr)\b", re.IGNORECASE
)
# A notes line that intervals.icu would read as a step or a repeat header.
_STEP_LINE_RE = re.compile(r"^\s*-")
_REPEAT_LINE_RE = re.compile(r"\d+\s*x\s*$", re.IGNORECASE)

RIDE, RUN = "Ride", "Run"
_COMMON_FIELDS = ("duration_seconds", "distance_meters", "label")
_TARGET_FIELDS = {
    RIDE: ("watts", "watts_low", "watts_high", "ramp", "cadence", "cadence_low", "cadence_high"),
    RUN: ("pace_seconds_per_km", "pace_fast_seconds_per_km", "pace_slow_seconds_per_km"),
}
STEP_FIELDS = (*_COMMON_FIELDS, *_TARGET_FIELDS[RIDE], *_TARGET_FIELDS[RUN])
# Field names that look like a relative target (% FTP, % pace, HR, zones, MMP).
_RELATIVE_FIELD_RE = re.compile(r"percent|pct|ftp|zone|hr|lthr|mmp|threshold|%", re.IGNORECASE)


class WorkoutError(ValueError):
    """Invalid workout input; the message says what to fix."""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _int_in(value: Any, low: int, high: int, where: str, what: str) -> int:
    if not _is_int(value) or not low <= value <= high:
        raise WorkoutError(f"{where}: {what} must be a whole number from {low} to {high}, got {value!r}")
    return value


def format_duration(seconds: int) -> str:
    """Seconds in workout-builder form: 3600 -> 1h, 90 -> 1m30s, 5400 -> 1h30m."""
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{hours}h" if hours else "", f"{minutes}m" if minutes else "", f"{secs}s" if secs else ""]
    return "".join(parts) or "0s"


def format_distance(meters: int) -> str:
    """Metres in workout-builder form: 5000 -> 5km, 800 -> 800mtr ('m' means minutes)."""
    return f"{meters // 1000}km" if meters % 1000 == 0 else f"{meters}mtr"


def format_pace(seconds_per_km: float) -> str:
    """Seconds per km as m:ss/km: 245 -> 4:05/km."""
    total = int(round(seconds_per_km))
    return f"{total // 60}:{total % 60:02d}/km"


def _check_fields(step: dict, sport: str, where: str) -> None:
    unknown = set(step) - set(_COMMON_FIELDS) - set(_TARGET_FIELDS[sport])
    if not unknown:
        return
    other = RUN if sport == RIDE else RIDE
    wrong_sport = sorted(unknown & set(_TARGET_FIELDS[other]))
    if wrong_sport:
        wanted = "fixed watts" if sport == RIDE else "a fixed pace (pace_seconds_per_km)"
        raise WorkoutError(
            f"{where}: {', '.join(wrong_sport)} {'is' if len(wrong_sport) == 1 else 'are'} for "
            f"{other.lower()}s; a {sport.lower()} step takes {wanted}"
        )
    relative = sorted(f for f in unknown if _RELATIVE_FIELD_RE.search(f))
    if relative:
        wanted = "watts" if sport == RIDE else "pace"
        raise WorkoutError(
            f"{where}: {', '.join(relative)} looks like a relative target; only absolute {wanted} is accepted. "
            f"Work the {wanted} out from the athlete's thresholds and pass the fixed numbers"
        )
    raise WorkoutError(f"{where}: unknown field(s) {', '.join(sorted(unknown))}")


def _ride_target(step: dict, where: str) -> str:
    watts, low, high = step.get("watts"), step.get("watts_low"), step.get("watts_high")
    ramp = step.get("ramp") or False
    if not isinstance(ramp, bool):
        raise WorkoutError(f"{where}: ramp must be true or false")
    if watts is not None and (low is not None or high is not None):
        raise WorkoutError(f"{where}: give either watts, or watts_low and watts_high, not both")
    if watts is not None:
        if ramp:
            raise WorkoutError(f"{where}: a ramp needs watts_low (start) and watts_high (end)")
        return f"{_int_in(watts, 1, MAX_WATTS, where, 'watts')}w"
    if low is not None and high is not None:
        low = _int_in(low, 1, MAX_WATTS, where, "watts_low")
        high = _int_in(high, 1, MAX_WATTS, where, "watts_high")
        if ramp:
            if low == high:
                raise WorkoutError(f"{where}: a ramp needs different start and end watts")
            return f"ramp {low}-{high}w"  # may go down, e.g. a cool-down ramp
        if low >= high:
            raise WorkoutError(f"{where}: watts_low must be below watts_high")
        return f"{low}-{high}w"
    raise WorkoutError(f"{where}: give a power target: watts, or watts_low and watts_high")


def _run_target(step: dict, where: str) -> str:
    pace = step.get("pace_seconds_per_km")
    fast, slow = step.get("pace_fast_seconds_per_km"), step.get("pace_slow_seconds_per_km")
    if pace is not None and (fast is not None or slow is not None):
        raise WorkoutError(
            f"{where}: give either pace_seconds_per_km, or pace_fast_seconds_per_km and "
            "pace_slow_seconds_per_km, not both"
        )
    if pace is not None:
        pace = _int_in(pace, MIN_PACE, MAX_PACE, where, "pace_seconds_per_km")
        return f"{format_pace(pace)} Pace"
    if fast is not None and slow is not None:
        fast = _int_in(fast, MIN_PACE, MAX_PACE, where, "pace_fast_seconds_per_km")
        slow = _int_in(slow, MIN_PACE, MAX_PACE, where, "pace_slow_seconds_per_km")
        if fast >= slow:
            raise WorkoutError(
                f"{where}: pace_fast_seconds_per_km must be below pace_slow_seconds_per_km "
                "(fewer seconds per km is faster)"
            )
        # The unit on both ends, as in the syntax guide's `3:00/100m-4:00/100m Pace`.
        return f"{format_pace(fast)}-{format_pace(slow)} Pace"
    raise WorkoutError(
        f"{where}: give a pace target: pace_seconds_per_km, or pace_fast_seconds_per_km and "
        "pace_slow_seconds_per_km"
    )


def _cadence(step: dict, where: str) -> Optional[str]:
    cadence, c_low, c_high = step.get("cadence"), step.get("cadence_low"), step.get("cadence_high")
    if cadence is not None and (c_low is not None or c_high is not None):
        raise WorkoutError(f"{where}: give either cadence, or cadence_low and cadence_high, not both")
    if cadence is not None:
        return f"{_int_in(cadence, MIN_CADENCE, MAX_CADENCE, where, 'cadence')}rpm"
    if c_low is not None or c_high is not None:
        if c_low is None or c_high is None:
            raise WorkoutError(f"{where}: a cadence range needs both cadence_low and cadence_high")
        c_low = _int_in(c_low, MIN_CADENCE, MAX_CADENCE, where, "cadence_low")
        c_high = _int_in(c_high, MIN_CADENCE, MAX_CADENCE, where, "cadence_high")
        if c_low >= c_high:
            raise WorkoutError(f"{where}: cadence_low must be below cadence_high")
        return f"{c_low}-{c_high}rpm"
    return None


def _label(step: dict, where: str) -> Optional[str]:
    label = step.get("label")
    if label is None:
        return None
    if not isinstance(label, str) or not label.strip():
        raise WorkoutError(f"{where}: label must be non-empty text")
    label = label.strip()
    if len(label) > MAX_LABEL_LENGTH or not _LABEL_RE.match(label):
        raise WorkoutError(
            f"{where}: label must be up to {MAX_LABEL_LENGTH} letters, spaces and simple punctuation, "
            "with no digits, % or ^ (intervals.icu would read those as part of the step)"
        )
    reserved = _RESERVED_LABEL_RE.search(label)
    if reserved:
        raise WorkoutError(
            f"{where}: label contains {reserved.group(0)!r}, a reserved workout word that intervals.icu "
            "would act on (e.g. 'press lap' waits for the lap button); choose other words"
        )
    return label


def _length(step: dict, sport: str, where: str) -> tuple[str, int]:
    """The step's duration or distance as workout text, and its seconds (0 for a distance)."""
    seconds, meters = step.get("duration_seconds"), step.get("distance_meters")
    if (seconds is None) == (meters is None):
        raise WorkoutError(f"{where}: give exactly one of duration_seconds or distance_meters")
    if seconds is not None:
        seconds = _int_in(seconds, 1, MAX_STEP_SECONDS, where, "duration_seconds")
        return format_duration(seconds), seconds
    meters = _int_in(meters, 1, MAX_STEP_METERS[sport], where, "distance_meters")
    return format_distance(meters), 0


def _step_line(step: Any, sport: str, where: str) -> tuple[str, int]:
    """One validated step as a workout-builder line, and its timed seconds."""
    if not isinstance(step, dict):
        raise WorkoutError(f"{where}: each step must be an object")
    _check_fields(step, sport, where)
    length, seconds = _length(step, sport, where)
    target = _ride_target(step, where) if sport == RIDE else _run_target(step, where)
    parts = [p for p in (_label(step, where), length, target) if p]
    if sport == RIDE:
        cadence = _cadence(step, where)
        if cadence:
            parts.append(cadence)
    return "- " + " ".join(parts), seconds


def _check_count(items: Any, where: str) -> list:
    if not isinstance(items, list) or not items:
        raise WorkoutError(f"{where} must be a non-empty list")
    if len(items) > MAX_STEPS:
        raise WorkoutError(f"{where} has {len(items)} items; the maximum is {MAX_STEPS}")
    return items


def render_steps(steps: Any, sport: str = RIDE) -> tuple[list[str], int]:
    """Validated steps as workout-builder lines (with blank lines around repeat
    blocks, as intervals.icu requires), and the total of the timed steps in
    seconds. `sport` is RIDE (watts, cadence) or RUN (pace)."""
    if sport not in _TARGET_FIELDS:
        raise ValueError(f"unsupported sport {sport!r}")
    lines: list[str] = []
    total = 0
    for i, item in enumerate(_check_count(steps, "steps")):
        where = f"steps[{i}]"
        if isinstance(item, dict) and ("repeat" in item or "steps" in item):
            extra = set(item) - {"repeat", "steps"}
            if extra:
                raise WorkoutError(f"{where}: a repeat block has only 'repeat' and 'steps', not {', '.join(sorted(extra))}")
            times = _int_in(item.get("repeat"), MIN_REPEAT, MAX_REPEAT, where, "repeat")
            block, block_seconds = [], 0
            for j, inner in enumerate(_check_count(item.get("steps"), f"{where}.steps")):
                inner_where = f"{where}.steps[{j}]"
                if isinstance(inner, dict) and ("repeat" in inner or "steps" in inner):
                    raise WorkoutError(f"{inner_where}: repeats can't be nested (intervals.icu doesn't support it)")
                line, seconds = _step_line(inner, sport, inner_where)
                block.append(line)
                block_seconds += seconds
            if lines and lines[-1] != "":
                lines.append("")
            lines += [f"{times}x", *block, ""]
            total += times * block_seconds
        else:
            line, seconds = _step_line(item, sport, where)
            lines.append(line)
            total += seconds
    while lines and lines[-1] == "":
        lines.pop()
    if total > MAX_TOTAL_SECONDS:
        raise WorkoutError(
            f"the timed steps last {format_duration(total)}; the maximum is {format_duration(MAX_TOTAL_SECONDS)}"
        )
    return lines, total


def check_name(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        raise WorkoutError("name is required")
    name = name.strip()
    if len(name) > MAX_NAME_LENGTH or "\n" in name or "\r" in name:
        raise WorkoutError(f"name must be one line of up to {MAX_NAME_LENGTH} characters")
    return name


def check_notes(notes: Any) -> Optional[str]:
    """Free text shown above the steps; None if empty. Lines intervals.icu would
    parse as steps or repeats are refused rather than silently changing the workout."""
    if notes is None:
        return None
    if not isinstance(notes, str):
        raise WorkoutError("notes must be text")
    notes = notes.strip()
    if not notes:
        return None
    if len(notes) > MAX_NOTES_LENGTH:
        raise WorkoutError(f"notes are too long ({len(notes)} characters); the maximum is {MAX_NOTES_LENGTH}")
    for line in notes.splitlines():
        if _STEP_LINE_RE.match(line) or _REPEAT_LINE_RE.search(line):
            raise WorkoutError(
                f"notes line {line.strip()!r} would be read as a workout step or repeat; "
                "don't start note lines with '-' or end them with a repeat count like '3x'"
            )
    return notes


def build_description(steps: Any, notes: Any = None, sport: str = RIDE) -> tuple[str, int]:
    """The event description intervals.icu parses: notes, a blank line, the steps."""
    lines, total = render_steps(steps, sport)
    notes = check_notes(notes)
    text = "\n".join(lines)
    return (f"{notes}\n\n{text}" if notes else text), total


# --- reading back --------------------------------------------------------------

def _number(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def _span(target: dict, ramp: bool = False) -> Optional[str]:
    start, end = target.get("start"), target.get("end")
    # A resolved fixed target (resolve=true) comes back as start == end == value.
    if start is not None and end is not None and (ramp or start != end):
        return f"{_number(start)}-{_number(end)}"
    if start is not None and start == end:
        return _number(start)
    if target.get("value") is not None:
        return _number(target["value"])
    return None


_UNIT_LABELS = {"%ftp": "% FTP", "w": " W", "watts": " W", "rpm": " rpm", "%hr": "% HR",
                "%lthr": "% LTHR", "%pace": "% pace", "power_zone": "", "hr_zone": " HR"}


def _target(target: Any, default_unit: str = "", ramp: bool = False) -> Optional[str]:
    if not isinstance(target, dict):
        return None
    span = _span(target, ramp)
    if span is None:
        return None
    units = str(target.get("units") or default_unit)
    if units == "power_zone":
        return f"Z{span}"
    return span + _UNIT_LABELS.get(units.lower(), f" {units}" if units else "")


def _distance_text(meters: Any) -> str:
    """A parsed step's distance: 800 -> '800 m', 5000 -> '5 km'."""
    if isinstance(meters, (int, float)) and not isinstance(meters, bool) and meters > 0 and meters % 1000 == 0:
        return f"{_number(meters / 1000)} km"
    return f"{_number(meters)} m"


def _resolved(step: dict, kind: str) -> Any:
    """A step's target resolved by intervals.icu (resolve=true). Around a fixed
    target it returns a band of a few percent as start/end; drop that band, so
    only a planned range, ramp or zone reads back as a range."""
    planned, resolved = step.get(kind), step.get(f"_{kind}")
    if not isinstance(planned, dict) or not isinstance(resolved, dict):
        return resolved
    is_fixed = (planned.get("value") is not None and planned.get("start") is None
                and "zone" not in str(planned.get("units") or ""))
    if is_fixed and resolved.get("value") is not None:
        return {"value": resolved["value"]}
    return resolved


def _native_pace(target: Any) -> Optional[str]:
    """A pace stored in seconds per km as m:ss/km, when it isn't resolved."""
    if not isinstance(target, dict) or target.get("units") != "secs/km":
        return None
    paces = [target.get(k) for k in ("start", "end")]
    if None in paces:
        paces = [target.get("value")]
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in paces):
        return None
    return _resolved_pace({"start": 1000 / paces[0], "end": 1000 / paces[-1]})


def _resolved_pace(target: Any) -> Optional[str]:
    """A pace resolved to m/s (resolve=true) as m:ss/km, faster end first."""
    if not isinstance(target, dict):
        return None
    speeds = [target.get(k) for k in ("start", "end")]
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in speeds):
        speeds = [target.get("value")]
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in speeds):
        return None
    paces = sorted({round(1000 / v) for v in speeds})
    if len(paces) == 1:
        return format_pace(paces[0])
    return f"{format_pace(paces[0]).removesuffix('/km')}-{format_pace(paces[1])}"


def _step_text(step: dict) -> str:
    parts = []
    if step.get("text"):
        parts.append(str(step["text"]).strip())
    # A distance step also has a duration, estimated by intervals.icu.
    if step.get("distance"):
        parts.append(_distance_text(step["distance"]))
    elif step.get("duration") is not None:
        parts.append(format_duration(step["duration"]))
    if step.get("freeride"):
        parts.append("free ride")
    else:
        # `_power` is present with resolve=true: the target converted to watts.
        ramp = bool(step.get("ramp"))
        power = _target(_resolved(step, "power"), "w", ramp) or _target(step.get("power"), ramp=ramp)
        if power:
            parts.append(("ramp " if ramp else "") + power)
        hr = _target(step.get("hr"))
        if hr:
            parts.append(hr)
        # `_pace` is present with resolve=true: the target converted to m/s.
        pace = (_resolved_pace(_resolved(step, "pace")) or _native_pace(step.get("pace"))
                or _target(step.get("pace")))
        if pace:
            parts.append(pace)
    cadence = _target(step.get("cadence"), "rpm")
    if cadence:
        parts.append(cadence)
    return " ".join(parts) or "(empty step)"


def format_workout_doc(doc: Any, indent: str = "   ") -> list[str]:
    """The parsed steps intervals.icu returned, one line each, repeats indented."""
    steps = doc.get("steps") if isinstance(doc, dict) else None
    if not steps:
        return []
    lines = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        if step.get("reps") and step.get("steps"):
            lines.append(f"{indent}{step['reps']}x")
            lines += [f"{indent}  - {_step_text(s)}" for s in step["steps"] if isinstance(s, dict)]
        else:
            lines.append(f"{indent}- {_step_text(step)}")
    return lines


def is_only_steps(text: str) -> bool:
    """True if every line is a step or a repeat header. Without notes, intervals.icu
    returns the steps above a repeat block as the workout's description."""
    lines = [line for line in text.splitlines() if line.strip()]
    return bool(lines) and all(
        _STEP_LINE_RE.match(line) or re.fullmatch(r"\s*\d+\s*x\s*", line, re.IGNORECASE) for line in lines)


def has_steps(event: dict) -> bool:
    doc = event.get("workout_doc")
    return bool(isinstance(doc, dict) and doc.get("steps"))
