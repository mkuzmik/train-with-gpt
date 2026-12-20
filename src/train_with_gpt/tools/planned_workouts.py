"""Planned workouts on the intervals.icu calendar: rides (watts), runs (pace)
and free-text gym sessions (issues #57 and #63).

plan_workout, get_planned_workouts and update_planned_workout. Personal
installs use the configured key; hosted users their own connected key (the
intervals.icu connect page says it's also used for planning workouts).
"""

import asyncio
import sys
import weakref
from datetime import datetime
from typing import Any, Optional

import httpx
from mcp.types import TextContent, Tool, ToolAnnotations

from ..helpers import current_user_id
from ..workout_text import (
    MAX_CADENCE,
    MAX_NAME_LENGTH,
    MAX_NOTES_LENGTH,
    MAX_PACE,
    MAX_REPEAT,
    MAX_STEP_METERS,
    MAX_STEP_SECONDS,
    MAX_WATTS,
    MIN_CADENCE,
    MIN_PACE,
    MIN_REPEAT,
    RIDE,
    RUN,
    WorkoutError,
    build_description,
    check_name,
    check_notes,
    format_duration,
    format_workout_doc,
    has_steps,
    is_only_steps,
)

PLANNED_WORKOUT_TOOLS = ("plan_workout", "get_planned_workouts", "update_planned_workout")
INTERVALS_NOT_CONNECTED_MESSAGE = (
    "ℹ️ Planned workouts live on the intervals.icu calendar, and intervals.icu isn't connected for "
    "this athlete. To add it, sign in to this server again (e.g. disconnect and reconnect this "
    "connector in Claude's settings) and paste your intervals.icu API key on the page shown after "
    "the Strava login."
)
INTERVALS_NOT_OFFERED_MESSAGE = (
    "ℹ️ This server doesn't offer connecting intervals.icu, so workouts can't be planned on an "
    "intervals.icu calendar here."
)
MAX_RANGE_DAYS = 31
GYM = "WeightTraining"
SPORTS = (RIDE, RUN, GYM)
# Which steps an existing workout's sport takes when they're replaced.
STEP_SPORTS = {"Ride": RIDE, "VirtualRide": RIDE, "Run": RUN, "VirtualRun": RUN}
# `indoor` marks a turbo (Ride) or treadmill (Run) session. Ride and Run keep
# the athlete's own FTP, threshold pace and zones for load.
DEFAULT_INDOOR = {RIDE: True, RUN: False}
MAX_PLANNED_MINUTES = 8 * 60
MAX_PLANNED_LOAD = 1000

_INT = "integer"
_STEP_PROPERTIES = {
    "duration_seconds": {"type": _INT, "minimum": 1, "maximum": MAX_STEP_SECONDS,
                         "description": "Step length in seconds (e.g. 600 for 10 minutes). Or use distance_meters."},
    "distance_meters": {"type": _INT, "minimum": 1, "maximum": MAX_STEP_METERS[RIDE],
                        "description": (f"Step length in metres (e.g. 800, or 5000 for 5 km); up to "
                                        f"{MAX_STEP_METERS[RIDE] // 1000} km on a ride, "
                                        f"{MAX_STEP_METERS[RUN] // 1000} km on a run. Or use duration_seconds.")},
    "watts": {"type": _INT, "minimum": 1, "maximum": MAX_WATTS,
              "description": "Ride: fixed power target in watts. Or use watts_low + watts_high."},
    "watts_low": {"type": _INT, "minimum": 1, "maximum": MAX_WATTS,
                  "description": "Lower end of a power range, or a ramp's starting watts."},
    "watts_high": {"type": _INT, "minimum": 1, "maximum": MAX_WATTS,
                   "description": "Upper end of a power range, or a ramp's ending watts."},
    "ramp": {"type": "boolean",
             "description": "true: power changes steadily from watts_low to watts_high (can go down for a cool-down)."},
    "cadence": {"type": _INT, "minimum": MIN_CADENCE, "maximum": MAX_CADENCE,
                "description": "Ride: optional cadence target in rpm. Or use cadence_low + cadence_high."},
    "cadence_low": {"type": _INT, "minimum": MIN_CADENCE, "maximum": MAX_CADENCE,
                    "description": "Optional lower end of a cadence range in rpm."},
    "cadence_high": {"type": _INT, "minimum": MIN_CADENCE, "maximum": MAX_CADENCE,
                     "description": "Optional upper end of a cadence range in rpm."},
    "pace_seconds_per_km": {"type": _INT, "minimum": MIN_PACE, "maximum": MAX_PACE,
                            "description": ("Run: fixed pace in seconds per km (e.g. 300 for 5:00/km). Or use "
                                            "pace_fast_seconds_per_km + pace_slow_seconds_per_km.")},
    "pace_fast_seconds_per_km": {"type": _INT, "minimum": MIN_PACE, "maximum": MAX_PACE,
                                 "description": "Run: faster end of a pace range, in seconds per km (e.g. 245 for 4:05/km)."},
    "pace_slow_seconds_per_km": {"type": _INT, "minimum": MIN_PACE, "maximum": MAX_PACE,
                                 "description": "Run: slower end of a pace range, in seconds per km (e.g. 250 for 4:10/km)."},
    "label": {"type": "string",
              "description": ("Optional short cue shown on the step, e.g. 'Warmup'. Letters only, no digits, and "
                              "no workout words intervals.icu acts on: press lap, ramp, freeride, pace, HR, "
                              "LTHR, MMP, rpm, km, mtr.")},
}
_STEP_SCHEMA = {
    "type": "object",
    "properties": _STEP_PROPERTIES,
}
_REPEAT_SCHEMA = {
    "type": "object",
    "properties": {
        "repeat": {"type": _INT, "minimum": MIN_REPEAT, "maximum": MAX_REPEAT,
                   "description": "How many times to repeat the steps."},
        "steps": {"type": "array", "items": _STEP_SCHEMA, "minItems": 1,
                  "description": "Steps of one repetition (no nested repeats)."},
    },
    "required": ["repeat", "steps"],
}
STEPS_SCHEMA = {
    "type": "array",
    "minItems": 1,
    "items": {"anyOf": [_STEP_SCHEMA, _REPEAT_SCHEMA]},
    "description": (
        "The workout in order. Each item is a step or a repeat block {repeat: N, steps: [...]} (no "
        "nested repeats). A step has exactly one of duration_seconds or distance_meters, an optional "
        "label, and a fixed target: on a ride watts | watts_low+watts_high [+ ramp], with optional "
        "cadence | cadence_low+cadence_high; on a run pace_seconds_per_km | "
        "pace_fast_seconds_per_km+pace_slow_seconds_per_km."
    ),
}
_NOTES_SCHEMA = {
    "type": ["string", "null"],
    "description": (
        f"Text up to {MAX_NOTES_LENGTH} characters. On a ride or run: optional, shown above the steps, "
        "e.g. the purpose of the session. On WeightTraining: required, the whole session as free text. "
        "Lines must not start with '-' or end with a repeat count like '3x' (intervals.icu would read "
        "them as steps); use '•' bullets or a numbered list."
    ),
}
_PLANNED_DURATION_SCHEMA = {
    "type": [_INT, "null"], "minimum": 1, "maximum": MAX_PLANNED_MINUTES,
    "description": "WeightTraining only: optional planned duration in minutes.",
}
_PLANNED_LOAD_SCHEMA = {
    "type": [_INT, "null"], "minimum": 0, "maximum": MAX_PLANNED_LOAD,
    "description": "WeightTraining only: optional planned training load.",
}


# plan_workout checks the day, then creates; update_planned_workout reads the
# workout, then writes all its fields back. Overlapping calls for one athlete
# (e.g. parallel tool calls) must not interleave, or a day gets two workouts or
# one edit undoes another. The server is a single process, so one asyncio lock
# per athlete is enough. Locks are kept per event loop, since an asyncio.Lock
# can't be shared between loops.
_write_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]]" = (
    weakref.WeakKeyDictionary()
)


def _write_lock() -> asyncio.Lock:
    locks = _write_locks.setdefault(asyncio.get_running_loop(), {})
    return locks.setdefault(current_user_id() or "", asyncio.Lock())


def _text(message: str) -> list[TextContent]:
    return [TextContent(type="text", text=message)]


def plan_workout_tool() -> Tool:
    return Tool(
        name="plan_workout",
        description=(
            "Put a workout on the athlete's intervals.icu calendar for a date. sport Ride (default, an "
            "indoor turbo session unless indoor=false): steps with a duration or distance and target "
            "watts (fixed, range or ramp), optional cadence. sport Run (outdoor unless indoor=true for a "
            "treadmill): steps with a duration or distance and a target pace (fixed or range). Repeat "
            "blocks for both. sport WeightTraining: a gym session as free text in notes, no steps, with "
            "optional planned_duration_minutes and planned_load. Targets must be absolute: work them out "
            "from the athlete's FTP or threshold pace and pass fixed watts or pace; relative targets "
            "(% FTP, % pace, HR, zones) aren't accepted. Only call it for a workout the athlete has "
            "agreed to. For rides and runs intervals.icu works out the duration and training load. If "
            "the date already has a planned workout of any sport, nothing is created and the existing "
            "one is shown: change it with update_planned_workout, or pass add_another=true to plan "
            "another workout that day."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "Local date YYYY-MM-DD."},
                "name": {"type": "string", "description": f"Workout title (one line, up to {MAX_NAME_LENGTH} characters)."},
                "sport": {"type": ["string", "null"], "enum": [*SPORTS, None],
                          "description": "Ride (default), Run or WeightTraining (gym)."},
                "indoor": {"type": ["boolean", "null"],
                           "description": ("Ride or Run: true for a turbo trainer or treadmill. Defaults to "
                                           "true for Ride, false for Run.")},
                "steps": {**STEPS_SCHEMA, "type": ["array", "null"],
                          "description": "Required for Ride and Run, not accepted for WeightTraining. "
                                         + STEPS_SCHEMA["description"]},
                "notes": _NOTES_SCHEMA,
                "planned_duration_minutes": _PLANNED_DURATION_SCHEMA,
                "planned_load": _PLANNED_LOAD_SCHEMA,
                "add_another": {
                    "type": ["boolean", "null"],
                    "description": "true: create it even if the date already has a planned workout. Default false.",
                },
            },
            "required": ["date", "name"],
        },
        annotations=ToolAnnotations(
            title="Plan a workout", readOnlyHint=False, destructiveHint=False,
            idempotentHint=False, openWorldHint=True,
        ),
    )


def get_planned_workouts_tool() -> Tool:
    return Tool(
        name="get_planned_workouts",
        description=(
            "Read the planned workouts on the athlete's intervals.icu calendar for a date or a date "
            f"range (up to {MAX_RANGE_DAYS} days): id, name, sport, duration, training load, notes and "
            "each step with its duration or distance and its target (watts and cadence, or pace as "
            "m:ss/km). Use it before planning a day and to check a workout after planning or changing it."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "start_date": {"type": "string", "description": "Local date YYYY-MM-DD. Required."},
                "end_date": {"type": ["string", "null"],
                             "description": "Local date YYYY-MM-DD, inclusive. Defaults to start_date."},
            },
            "required": ["start_date"],
        },
        annotations=ToolAnnotations(
            title="Get planned workouts", readOnlyHint=True, openWorldHint=True,
        ),
    )


def update_planned_workout_tool() -> Tool:
    return Tool(
        name="update_planned_workout",
        description=(
            "Change a planned workout on the athlete's intervals.icu calendar by its id (from "
            "get_planned_workouts or plan_workout): move it to another date, rename it, or replace its "
            "steps. Only for workouts the athlete has agreed to change. Steps can be replaced on rides "
            "(watts) and runs (pace), using the workout's own sport, which can't be changed; giving steps "
            "replaces the whole structure and the notes above it, so pass notes again to keep them. On a "
            "WeightTraining (gym) session, notes, planned_duration_minutes and planned_load can be "
            "changed on their own. Targets must be absolute, as for plan_workout."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "workout_id": {"type": _INT, "description": "The planned workout's id."},
                "date": {"type": ["string", "null"], "description": "New local date YYYY-MM-DD."},
                "name": {"type": ["string", "null"], "description": "New title."},
                "steps": {**STEPS_SCHEMA, "type": ["array", "null"],
                          "description": "New steps, replacing the old ones. " + STEPS_SCHEMA["description"]},
                "notes": {**_NOTES_SCHEMA, "description": ("New notes; on a ride or run only together with "
                                                           "steps. " + _NOTES_SCHEMA["description"])},
                "planned_duration_minutes": _PLANNED_DURATION_SCHEMA,
                "planned_load": _PLANNED_LOAD_SCHEMA,
            },
            "required": ["workout_id"],
        },
        annotations=ToolAnnotations(
            title="Update a planned workout", readOnlyHint=False, destructiveHint=True,
            idempotentHint=True, openWorldHint=True,
        ),
    )


# --- shared ---------------------------------------------------------------------

def _parse_date(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise WorkoutError(f"{field} is required, as YYYY-MM-DD")
    try:
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise WorkoutError(f"{field} must be a date as YYYY-MM-DD, got {value!r}") from None


def _event_date(event: dict) -> str:
    return str(event.get("start_date_local") or "")[:10]


def format_event(event: dict) -> str:
    """One planned workout as the tools show it."""
    sport = event.get("type") or "?"
    if event.get("indoor"):
        sport += ", indoor"
    lines = [f"📅 {_event_date(event)} | 🆔 {event.get('id')} | {event.get('name') or '(no name)'} ({sport})"]

    stats = []
    if event.get("moving_time"):
        stats.append(f"⏱️ {format_duration(event['moving_time'])}")
    if event.get("icu_training_load") is not None:
        stats.append(f"load {event['icu_training_load']}")
    if event.get("icu_intensity") is not None:
        stats.append(f"IF {event['icu_intensity'] / 100:.2f}")  # reported as % of FTP
    if stats:
        lines.append("   " + " | ".join(stats))

    doc = event.get("workout_doc")
    notes = doc.get("description") if isinstance(doc, dict) else None
    if event.get("type") == GYM:
        # The notes are the whole session: show them in full.
        notes = str(event.get("description") or notes or "").strip()
        if notes:
            lines.append("   Notes:")
            lines += ["     " + line for line in notes.splitlines()]
        return "\n".join(lines)
    if notes and not is_only_steps(str(notes)):
        notes = str(notes).strip()
        lines.append("   Notes: " + (notes if len(notes) <= 300 else notes[:300] + "…"))
    steps = format_workout_doc(doc)
    if steps:
        lines.append("   Steps:")
        lines += steps
    else:
        lines.append("   (no structured steps)")
    return "\n".join(lines)


def _http_error(e: httpx.HTTPStatusError) -> str:
    detail = (e.response.text or "").strip().replace("\n", " ")
    if len(detail) > 300:
        detail = detail[:300] + "…"
    return f"❌ intervals.icu refused the request (HTTP {e.response.status_code})" + (f": {detail}" if detail else "")


def _unparsed_warning(event: dict) -> str:
    if has_steps(event) or event.get("type") == GYM:
        return ""
    warning = ("\n\n⚠️ intervals.icu didn't return any structured steps for this workout, so it may not have "
               "understood them. Check it with get_planned_workouts.")
    if STEP_SPORTS.get(event.get("type")) == RUN:
        # Forum reports (not the API spec): absolute-pace steps don't show or sync
        # while the athlete has no threshold pace in their Run settings.
        warning += (" Pace steps may also not show until the athlete sets a threshold pace in their "
                    "intervals.icu Run settings.")
    return warning


async def _read_back(intervals, saved: dict) -> dict:
    """The saved workout as get_planned_workouts shows it. POST and PUT answer
    unresolved (no watts or m/s for targets), so read its day again with
    resolve=true; keep the saved copy if that fails or doesn't find it."""
    try:
        for event in await intervals.list_events(_event_date(saved), _event_date(saved)):
            if event.get("id") == saved.get("id"):
                return event
    except Exception as e:
        print(f"Reading back a planned workout failed: {type(e).__name__}", file=sys.stderr)
    return saved


def _optional_int(value: Any, low: int, high: int, field: str) -> Optional[int]:
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise WorkoutError(f"{field} must be a whole number from {low} to {high}, got {value!r}")
    return value


def _gym_notes(notes: Any) -> str:
    notes = check_notes(notes)
    if not notes:
        raise WorkoutError("notes are required for a WeightTraining session: describe the session as free text")
    return notes


def _new_workout(arguments: dict, date: str, name: str) -> dict:
    """The event plan_workout creates, checked per sport."""
    sport = arguments.get("sport") or RIDE
    if sport not in SPORTS:
        raise WorkoutError(f"sport must be one of {', '.join(SPORTS)}, got {sport!r}")
    steps, notes, indoor = arguments.get("steps"), arguments.get("notes"), arguments.get("indoor")
    minutes = _optional_int(arguments.get("planned_duration_minutes"), 1, MAX_PLANNED_MINUTES,
                            "planned_duration_minutes")
    load = _optional_int(arguments.get("planned_load"), 0, MAX_PLANNED_LOAD, "planned_load")
    event = {"category": "WORKOUT", "type": sport, "name": name, "start_date_local": f"{date}T00:00:00"}

    if sport == GYM:
        if steps is not None:
            raise WorkoutError("a WeightTraining session takes no steps; describe the session in notes")
        if indoor is not None:
            raise WorkoutError("indoor is only for Ride and Run")
        event["description"] = _gym_notes(notes)
        if minutes is not None:
            event["moving_time"] = minutes * 60
        if load is not None:
            event["icu_training_load"] = load
        return event

    if minutes is not None or load is not None:
        raise WorkoutError("planned_duration_minutes and planned_load are only for WeightTraining; "
                           "for rides and runs intervals.icu works them out from the steps")
    if indoor is None:
        indoor = DEFAULT_INDOOR[sport]
    if not isinstance(indoor, bool):
        raise WorkoutError("indoor must be true or false")
    event["indoor"] = indoor
    event["description"] = build_description(steps, notes, sport)[0]
    if sport == RUN:
        event["target"] = "PACE"  # devices follow the pace, not HR or power
    return event


def _error(e: Exception, action: str) -> list[TextContent]:
    if isinstance(e, WorkoutError):
        return _text(f"❌ {e}. Nothing was sent to intervals.icu.")
    if isinstance(e, httpx.HTTPStatusError):
        return _text(_http_error(e))
    print(f"Error while {action}: {type(e).__name__}", file=sys.stderr)
    return _text(f"❌ Error while {action}: {e}")


# --- handlers -------------------------------------------------------------------

async def get_planned_workouts_handler(arguments: dict, intervals) -> list[TextContent]:
    try:
        start = _parse_date(arguments.get("start_date"), "start_date")
        end_arg = arguments.get("end_date")
        end = start if end_arg is None else _parse_date(end_arg, "end_date")
        if end < start:
            raise WorkoutError(f"end_date ({end}) can't be before start_date ({start})")
        days = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days + 1
        if days > MAX_RANGE_DAYS:
            raise WorkoutError(f"date range too large ({days} days); the maximum is {MAX_RANGE_DAYS}")

        events = await intervals.list_events(start, end)
        period = start if start == end else f"{start} to {end}"
        if not events:
            return _text(f"No planned workouts for {period}.")
        events = sorted(events, key=lambda e: (str(e.get("start_date_local") or ""), e.get("id") or 0))
        lines = [f"Planned workouts for {period} ({len(events)}):", ""]
        lines += [format_event(e) + "\n" for e in events]
        return _text("\n".join(lines).rstrip())
    except Exception as e:
        return _error(e, "reading planned workouts")


async def plan_workout_handler(arguments: dict, intervals) -> list[TextContent]:
    try:
        date = _parse_date(arguments.get("date"), "date")
        name = check_name(arguments.get("name"))
        event = _new_workout(arguments, date, name)
        add_another = arguments.get("add_another") or False
        if not isinstance(add_another, bool):
            raise WorkoutError("add_another must be true or false")

        async with _write_lock():
            if not add_another:
                existing = await intervals.list_events(date, date)
                if existing:
                    shown = "\n\n".join(format_event(e) for e in existing)
                    return _text(
                        f"⚠️ {date} already has {len(existing)} planned workout(s), so nothing was created:\n\n"
                        f"{shown}\n\nTo change one, use update_planned_workout with its id. To plan another "
                        "workout on the same day, call plan_workout again with add_another=true."
                    )

            try:
                saved = await intervals.create_event(event)
            except httpx.TimeoutException:
                return _text(
                    "⚠️ intervals.icu didn't answer in time, so the workout may or may not have been created. "
                    f"Check with get_planned_workouts for {date} before trying again."
                )
            saved = await _read_back(intervals, saved)
        return _text(f"✅ Planned on intervals.icu:\n\n{format_event(saved)}{_unparsed_warning(saved)}")
    except Exception as e:
        return _error(e, "planning the workout")


def _parse_id(value: Any) -> int:
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise WorkoutError("workout_id must be the planned workout's numeric id")
    return value


async def update_planned_workout_handler(arguments: dict, intervals) -> list[TextContent]:
    try:
        workout_id = _parse_id(arguments.get("workout_id"))
        date = arguments.get("date")
        date = None if date is None else _parse_date(date, "date")
        name = arguments.get("name")
        name = None if name is None else check_name(name)
        steps, notes = arguments.get("steps"), arguments.get("notes")
        check_notes(notes)
        minutes = _optional_int(arguments.get("planned_duration_minutes"), 1, MAX_PLANNED_MINUTES,
                                "planned_duration_minutes")
        load = _optional_int(arguments.get("planned_load"), 0, MAX_PLANNED_LOAD, "planned_load")
        if all(v is None for v in (date, name, steps, notes, minutes, load)):
            raise WorkoutError("give at least one of date, name, steps, notes, planned_duration_minutes "
                               "or planned_load to change")

        async with _write_lock():
            current = await intervals.get_event(workout_id)
            if current is None or current.get("category") != "WORKOUT":
                return _text(f"❌ No planned workout with id {workout_id}. Find it with get_planned_workouts.")
            kind = current.get("type")
            is_gym = kind == GYM
            description = None
            # Checked against the workout's own sport, so nothing is sent if they don't fit.
            if steps is not None:
                if is_gym:
                    raise WorkoutError("a WeightTraining session has no steps; change its notes instead")
                if kind not in STEP_SPORTS:
                    return _text(
                        f"❌ Workout {workout_id} is a {kind or 'unknown'} workout; steps can only be replaced "
                        "on rides and runs. Nothing was changed."
                    )
                description = build_description(steps, notes, STEP_SPORTS[kind])[0]
            elif notes is not None:
                if not is_gym:
                    raise WorkoutError("on a ride or run, notes can only be changed together with steps "
                                       "(giving steps replaces both)")
                description = _gym_notes(notes)
            if (minutes is not None or load is not None) and not is_gym:
                raise WorkoutError("planned_duration_minutes and planned_load are only for WeightTraining; "
                                   "for rides and runs intervals.icu works them out from the steps")

            start = str(current.get("start_date_local") or "")
            if date is not None:
                # Keep a planned time of day, if it had one.
                start = date + (start[10:] if len(start) > 10 else "T00:00:00")
            # Send every field this tool manages, so the result is the same whether
            # intervals.icu treats PUT as a partial or a full update of them.
            update = {
                "category": "WORKOUT",
                "type": current.get("type"),
                "name": name if name is not None else current.get("name"),
                "start_date_local": start,
                "description": description if description is not None else current.get("description"),
            }
            if current.get("indoor") is not None:
                update["indoor"] = current["indoor"]
            if current.get("target") is not None:
                update["target"] = current["target"]  # never changed here
            if is_gym:
                # Not worked out from steps, so send them back as well, changed or not.
                planned_time = minutes * 60 if minutes is not None else current.get("moving_time")
                planned_load = load if load is not None else current.get("icu_training_load")
                if planned_time is not None:
                    update["moving_time"] = planned_time
                if planned_load is not None:
                    update["icu_training_load"] = planned_load

            saved = await intervals.update_event(workout_id, update)
            if saved is None:
                return _text(f"❌ No planned workout with id {workout_id}. Find it with get_planned_workouts.")
            saved = await _read_back(intervals, saved)
        warning = _unparsed_warning(saved) if steps is not None else ""
        return _text(f"✅ Updated on intervals.icu:\n\n{format_event(saved)}{warning}")
    except Exception as e:
        return _error(e, "updating the planned workout")
