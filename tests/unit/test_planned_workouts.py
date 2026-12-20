"""plan_workout / get_planned_workouts / update_planned_workout handlers
(real IntervalsClient, intervals.icu stubbed with respx, synthetic data only)."""

import json

import httpx
import pytest
from httpx import Response

from tests.support import text_of
from train_with_gpt.intervals_client import IntervalsClient
from train_with_gpt.tools import (
    get_planned_workouts_handler,
    plan_workout_handler,
    update_planned_workout_handler,
)

EVENTS = "https://intervals.icu/api/v1/athlete/0/events"
EVENT_7 = f"{EVENTS}/7"
STEPS = [
    {"duration_seconds": 600, "watts_low": 120, "watts_high": 200, "ramp": True, "label": "Warmup"},
    {"repeat": 3, "steps": [{"duration_seconds": 300, "watts": 260, "cadence": 95},
                            {"duration_seconds": 180, "watts": 140}]},
]
STEPS_TEXT = "- Warmup 10m ramp 120-200w\n\n3x\n- 5m 260w 95rpm\n- 3m 140w"
PARSED_DOC = {"steps": [
    {"text": "Warmup", "duration": 600, "ramp": True, "power": {"start": 120, "end": 200, "units": "w"}},
    {"reps": 3, "steps": [
        {"duration": 300, "power": {"value": 260, "units": "w"}, "cadence": {"value": 95, "units": "rpm"}},
        {"duration": 180, "power": {"value": 140, "units": "w"}},
    ]},
]}


def saved_event(**overrides):
    event = {
        "id": 7, "category": "WORKOUT", "type": "Ride", "indoor": True, "name": "Threshold triples",
        "start_date_local": "2030-03-05T00:00:00", "description": STEPS_TEXT, "moving_time": 2040,
        "icu_training_load": 48, "icu_intensity": 82.0, "workout_doc": PARSED_DOC,
    }
    event.update(overrides)
    return event


GYM_NOTES = "• Back squat 4×6 @ 80 kg\n• RDL 3×8\n• Plank 3×45 s"


def gym_event(**overrides):
    event = {
        "id": 7, "category": "WORKOUT", "type": "WeightTraining", "name": "Strength A",
        "start_date_local": "2030-03-05T00:00:00", "description": GYM_NOTES, "moving_time": 3600,
        "icu_training_load": 35, "workout_doc": None,
    }
    event.update(overrides)
    return event


@pytest.fixture
def intervals(intervals_api_key):
    return IntervalsClient()


# --- plan_workout ------------------------------------------------------------------

async def test_plan_creates_an_indoor_ride_from_the_steps(intervals, http_mock):
    listed = http_mock.get(EVENTS).mock(return_value=Response(200, json=[]))
    created = http_mock.post(EVENTS).mock(return_value=Response(200, json=saved_event()))

    output = text_of(await plan_workout_handler(
        {"date": "2030-03-05", "name": "Threshold triples", "steps": STEPS, "notes": "Seated throughout."},
        intervals,
    ))

    assert dict(listed.calls.last.request.url.params) == {
        "oldest": "2030-03-05", "newest": "2030-03-05", "category": "WORKOUT", "resolve": "true"}
    request = created.calls.last.request
    assert request.url.params["upsertOnUid"] == "false"
    assert json.loads(request.content) == {
        "category": "WORKOUT", "type": "Ride", "indoor": True, "name": "Threshold triples",
        "start_date_local": "2030-03-05T00:00:00",
        "description": "Seated throughout.\n\n" + STEPS_TEXT,
    }
    assert "✅ Planned on intervals.icu" in output
    assert "📅 2030-03-05 | 🆔 7 | Threshold triples (Ride, indoor)" in output
    assert "⏱️ 34m | load 48 | IF 0.82" in output
    assert "- Warmup 10m ramp 120-200 W" in output
    assert "3x\n     - 5m 260 W 95 rpm" in output
    assert "⚠️" not in output


async def test_plan_a_run_with_distance_steps_and_pace(intervals, http_mock):
    http_mock.get(EVENTS).mock(return_value=Response(200, json=[]))
    created = http_mock.post(EVENTS).mock(return_value=Response(200, json=saved_event(
        type="Run", indoor=False, name="Track 800s", moving_time=3000, icu_intensity=None,
        workout_doc={"steps": [
            {"duration": 900, "_pace": {"start": 1000 / 360, "end": 1000 / 340}},
            {"reps": 6, "steps": [{"distance": 800, "_pace": {"start": 1000 / 250, "end": 1000 / 245}},
                                  {"distance": 400, "_pace": {"start": 1000 / 390, "end": 1000 / 360}}]},
        ]},
    )))

    output = text_of(await plan_workout_handler({
        "date": "2030-03-05", "name": "Track 800s", "sport": "Run",
        "steps": [
            {"duration_seconds": 900, "pace_fast_seconds_per_km": 340, "pace_slow_seconds_per_km": 360},
            {"repeat": 6, "steps": [
                {"distance_meters": 800, "pace_fast_seconds_per_km": 245, "pace_slow_seconds_per_km": 250},
                {"distance_meters": 400, "pace_fast_seconds_per_km": 360, "pace_slow_seconds_per_km": 390},
            ]},
        ],
    }, intervals))

    assert json.loads(created.calls.last.request.content) == {
        "category": "WORKOUT", "type": "Run", "indoor": False, "target": "PACE", "name": "Track 800s",
        "start_date_local": "2030-03-05T00:00:00",
        "description": "- 15m 5:40/km-6:00/km Pace\n\n6x\n- 800mtr 4:05/km-4:10/km Pace\n- 400mtr 6:00/km-6:30/km Pace",
    }
    assert "Track 800s (Run)" in output
    assert "- 15m 5:40-6:00/km" in output
    assert "6x\n     - 800 m 4:05-4:10/km" in output


async def test_plan_reads_the_new_workout_back_resolved(intervals, http_mock):
    """POST answers with the workout unresolved (no `_pace`), so it's read back with resolve=true,
    as get_planned_workouts does, to show pace as m:ss/km."""
    native = {"steps": [{"duration": 600, "pace": {"value": 300, "units": "secs/km"}}]}
    resolved = {"steps": [{"duration": 600, "pace": {"value": 300, "units": "secs/km"}, "_pace": {"value": 1000 / 300}}]}
    listed = http_mock.get(EVENTS).mock(side_effect=[
        Response(200, json=[]),
        Response(200, json=[saved_event(id=6, name="Other"), saved_event(type="Run", workout_doc=resolved)]),
    ])
    http_mock.post(EVENTS).mock(return_value=Response(200, json=saved_event(type="Run", workout_doc=native)))

    output = text_of(await plan_workout_handler({"date": "2030-03-05", "name": "x", "sport": "Run",
                                                 "steps": [{"duration_seconds": 600, "pace_seconds_per_km": 300}]},
                                                intervals))

    assert listed.call_count == 2
    assert dict(listed.calls.last.request.url.params)["resolve"] == "true"
    assert "- 10m 5:00/km" in output and "secs/km" not in output
    assert "Other" not in output


async def test_plan_falls_back_to_the_saved_workout_if_reading_back_fails(intervals, http_mock):
    http_mock.get(EVENTS).mock(side_effect=[Response(200, json=[]), Response(500)])
    http_mock.post(EVENTS).mock(return_value=Response(200, json=saved_event()))

    output = text_of(await plan_workout_handler(
        {"date": "2030-03-05", "name": "x", "steps": STEPS}, intervals))

    assert "✅ Planned on intervals.icu" in output and "🆔 7" in output


async def test_update_reads_the_workout_back_resolved_on_its_new_date(intervals, http_mock):
    resolved = {"steps": [{"distance": 5000, "_pace": {"value": 1000 / 330}}]}
    http_mock.get(EVENT_7).mock(return_value=Response(200, json=saved_event(type="Run")))
    http_mock.put(EVENT_7).mock(return_value=Response(200, json=saved_event(
        type="Run", start_date_local="2030-03-06T00:00:00", workout_doc={"steps": [{"distance": 5000}]})))
    listed = http_mock.get(EVENTS).mock(return_value=Response(200, json=[saved_event(
        type="Run", start_date_local="2030-03-06T00:00:00", workout_doc=resolved)]))

    output = text_of(await update_planned_workout_handler({"workout_id": 7, "date": "2030-03-06", "steps": [
        {"distance_meters": 5000, "pace_seconds_per_km": 330}]}, intervals))

    assert listed.calls.last.request.url.params["oldest"] == "2030-03-06"
    assert "- 5 km 5:30/km" in output


@pytest.mark.parametrize("sport, indoor", [("Run", True), ("Ride", False)])
async def test_plan_indoor_can_be_set_for_rides_and_runs(intervals, http_mock, sport, indoor):
    created = http_mock.post(EVENTS).mock(return_value=Response(200, json=saved_event()))
    step = {"duration_seconds": 1800, "pace_seconds_per_km": 330} if sport == "Run" else {
        "distance_meters": 40000, "watts": 200}

    await plan_workout_handler({"date": "2030-03-05", "name": "x", "sport": sport, "indoor": indoor,
                                "steps": [step], "add_another": True}, intervals)

    body = json.loads(created.calls.last.request.content)
    assert (body["type"], body["indoor"]) == (sport, indoor)


async def test_plan_a_gym_session_as_free_text(intervals, http_mock):
    listed = http_mock.get(EVENTS).mock(return_value=Response(200, json=[]))
    created = http_mock.post(EVENTS).mock(return_value=Response(200, json=gym_event()))

    output = text_of(await plan_workout_handler({
        "date": "2030-03-05", "name": "Strength A", "sport": "WeightTraining", "notes": GYM_NOTES,
        "planned_duration_minutes": 60, "planned_load": 35,
    }, intervals))

    assert listed.called
    assert json.loads(created.calls.last.request.content) == {
        "category": "WORKOUT", "type": "WeightTraining", "name": "Strength A",
        "start_date_local": "2030-03-05T00:00:00", "description": GYM_NOTES,
        "moving_time": 3600, "icu_training_load": 35,
    }
    assert "Strength A (WeightTraining)" in output
    assert "⏱️ 1h | load 35" in output
    assert "Notes:\n     • Back squat 4×6 @ 80 kg\n     • RDL 3×8\n     • Plank 3×45 s" in output
    assert "no structured steps" not in output and "⚠️" not in output


async def test_a_gym_session_counts_for_the_duplicate_day_check(intervals, http_mock):
    http_mock.get(EVENTS).mock(return_value=Response(200, json=[gym_event()]))
    created = http_mock.post(EVENTS)

    output = text_of(await plan_workout_handler(
        {"date": "2030-03-05", "name": "Spin", "steps": STEPS}, intervals))

    assert not created.called
    assert "already has 1 planned workout(s)" in output and "Strength A" in output


async def test_plan_does_not_create_a_second_workout_on_a_planned_day(intervals, http_mock):
    http_mock.get(EVENTS).mock(return_value=Response(200, json=[saved_event(name="Already there")]))
    created = http_mock.post(EVENTS)

    output = text_of(await plan_workout_handler(
        {"date": "2030-03-05", "name": "Another", "steps": STEPS}, intervals))

    assert not created.called
    assert "already has 1 planned workout(s), so nothing was created" in output
    assert "🆔 7 | Already there" in output
    assert "update_planned_workout" in output and "add_another=true" in output


async def test_plan_with_add_another_skips_the_check(intervals, http_mock):
    listed = http_mock.get(EVENTS)
    created = http_mock.post(EVENTS).mock(return_value=Response(200, json=saved_event(id=8)))

    output = text_of(await plan_workout_handler(
        {"date": "2030-03-05", "name": "Second", "steps": STEPS, "add_another": True}, intervals))

    assert listed.call_count == 1  # only the read-back after creating, no duplicate check
    assert created.called
    assert "🆔 8" in output


@pytest.mark.parametrize("arguments, message", [
    ({"date": "05/03/2030", "name": "x", "steps": STEPS}, "date must be a date as YYYY-MM-DD"),
    ({"name": "x", "steps": STEPS}, "date is required"),
    ({"date": "2030-03-05", "name": " ", "steps": STEPS}, "name is required"),
    ({"date": "2030-03-05", "name": "x", "steps": [{"duration_seconds": 60}]}, "give a power target"),
    ({"date": "2030-03-05", "name": "x", "steps": STEPS, "notes": "- 5m easy"}, "would be read as a workout step"),
    ({"date": "2030-03-05", "name": "x", "steps": STEPS, "add_another": "yes"}, "add_another must be true or false"),
    ({"date": "2030-03-05", "name": "x", "sport": "Swim", "steps": STEPS}, "sport must be one of Ride, Run, WeightTraining"),
    ({"date": "2030-03-05", "name": "x", "sport": "Run", "steps": STEPS}, "ramp, watts_high, watts_low are for rides; a run step"),
    ({"date": "2030-03-05", "name": "x", "sport": "Run"}, "steps must be a non-empty list"),
    ({"date": "2030-03-05", "name": "x", "steps": [{"duration_seconds": 60, "ftp_percent": 90}]},
     "looks like a relative target"),
    ({"date": "2030-03-05", "name": "x", "steps": STEPS, "indoor": "yes"}, "indoor must be true or false"),
    ({"date": "2030-03-05", "name": "x", "steps": STEPS, "planned_load": 50}, "only for WeightTraining"),
    ({"date": "2030-03-05", "name": "x", "sport": "WeightTraining"}, "notes are required for a WeightTraining session"),
    ({"date": "2030-03-05", "name": "x", "sport": "WeightTraining", "notes": "Squats", "steps": STEPS},
     "a WeightTraining session takes no steps"),
    ({"date": "2030-03-05", "name": "x", "sport": "WeightTraining", "notes": "Squats", "indoor": True},
     "indoor is only for Ride and Run"),
    ({"date": "2030-03-05", "name": "x", "sport": "WeightTraining", "notes": "- Squats"}, "would be read as a workout step"),
    ({"date": "2030-03-05", "name": "x", "sport": "WeightTraining", "notes": "Squats",
      "planned_duration_minutes": 481}, "planned_duration_minutes must be a whole number from 1 to 480"),
])
async def test_plan_refuses_invalid_input_without_calling_intervals(intervals, http_mock, arguments, message):
    listed, created = http_mock.get(EVENTS), http_mock.post(EVENTS)

    output = text_of(await plan_workout_handler(arguments, intervals))

    assert message in output and "Nothing was sent to intervals.icu" in output
    assert not listed.called and not created.called


async def test_plan_without_a_key_makes_no_request(http_mock):
    created = http_mock.post(EVENTS)
    output = text_of(await plan_workout_handler(
        {"date": "2030-03-05", "name": "x", "steps": STEPS, "add_another": True}, IntervalsClient()))
    assert "INTERVALS_API_KEY not configured" in output
    assert not created.called


async def test_plan_reports_a_rejected_request(intervals, http_mock):
    http_mock.get(EVENTS).mock(return_value=Response(200, json=[]))
    http_mock.post(EVENTS).mock(return_value=Response(422, json={"error": "Invalid workout"}))

    output = text_of(await plan_workout_handler(
        {"date": "2030-03-05", "name": "x", "steps": STEPS}, intervals))

    assert "❌ intervals.icu refused the request (HTTP 422)" in output
    assert "Invalid workout" in output


async def test_plan_timeout_says_it_may_have_been_created(intervals, http_mock):
    http_mock.get(EVENTS).mock(return_value=Response(200, json=[]))
    http_mock.post(EVENTS).mock(side_effect=httpx.ReadTimeout("timed out"))

    output = text_of(await plan_workout_handler(
        {"date": "2030-03-05", "name": "x", "steps": STEPS}, intervals))

    assert "may or may not have been created" in output
    assert "get_planned_workouts for 2030-03-05" in output


async def test_plan_warns_when_intervals_parsed_no_steps(intervals, http_mock):
    http_mock.get(EVENTS).mock(return_value=Response(200, json=[]))
    http_mock.post(EVENTS).mock(return_value=Response(200, json=saved_event(workout_doc={})))

    output = text_of(await plan_workout_handler(
        {"date": "2030-03-05", "name": "x", "steps": STEPS}, intervals))

    assert "(no structured steps)" in output
    assert "⚠️ intervals.icu didn't return any structured steps" in output
    assert "threshold pace" not in output


async def test_a_run_without_parsed_steps_also_mentions_threshold_pace(intervals, http_mock):
    http_mock.get(EVENTS).mock(return_value=Response(200, json=[]))
    http_mock.post(EVENTS).mock(return_value=Response(200, json=saved_event(type="Run", workout_doc={})))

    output = text_of(await plan_workout_handler({"date": "2030-03-05", "name": "x", "sport": "Run",
                                                 "steps": [{"duration_seconds": 1800, "pace_seconds_per_km": 330}]},
                                                intervals))

    assert "⚠️ intervals.icu didn't return any structured steps" in output
    assert "threshold pace in their intervals.icu Run settings" in output


# --- get_planned_workouts ----------------------------------------------------------

async def test_get_lists_a_range_sorted_by_date(intervals, http_mock):
    listed = http_mock.get(EVENTS).mock(return_value=Response(200, json=[
        saved_event(id=9, name="Later", start_date_local="2030-03-07T00:00:00"),
        saved_event(id=7, name="Earlier"),
    ]))

    output = text_of(await get_planned_workouts_handler(
        {"start_date": "2030-03-05", "end_date": "2030-03-07"}, intervals))

    assert dict(listed.calls.last.request.url.params) == {
        "oldest": "2030-03-05", "newest": "2030-03-07", "category": "WORKOUT", "resolve": "true"}
    assert "Planned workouts for 2030-03-05 to 2030-03-07 (2):" in output
    assert output.index("Earlier") < output.index("Later")


@pytest.mark.parametrize("parsed, shown", [
    ("- Warmup 10m 5:30/km Pace", None),
    ("3x\n- 5m 260w\n- 3m 140w", None),
    ("Stay relaxed.\nDrink early.", "Stay relaxed.\nDrink early."),
    ("Stay relaxed.\n- Warmup 10m 5:30/km Pace", "Stay relaxed.\n- Warmup 10m 5:30/km Pace"),
])
async def test_steps_returned_as_the_description_are_not_shown_as_notes(intervals, http_mock, parsed, shown):
    """Without notes, intervals.icu returns the steps above a repeat block as the description."""
    http_mock.get(EVENTS).mock(return_value=Response(200, json=[saved_event(
        workout_doc={**PARSED_DOC, "description": parsed})]))

    output = text_of(await get_planned_workouts_handler({"start_date": "2030-03-05"}, intervals))

    if shown is None:
        assert "Notes:" not in output
    else:
        assert f"Notes: {shown}" in output
    assert "Steps:" in output


async def test_get_defaults_to_a_single_day_and_says_when_empty(intervals, http_mock):
    listed = http_mock.get(EVENTS).mock(return_value=Response(200, json=[]))

    output = text_of(await get_planned_workouts_handler({"start_date": "2030-03-05", "end_date": None}, intervals))

    assert listed.calls.last.request.url.params["newest"] == "2030-03-05"
    assert output == "No planned workouts for 2030-03-05."


async def test_get_shows_notes_and_other_sports(intervals, http_mock):
    http_mock.get(EVENTS).mock(return_value=Response(200, json=[saved_event(
        type="Run", indoor=None, workout_doc={"description": "Easy aerobic", "steps": [
            {"duration": 1800, "hr": {"start": 70, "end": 80, "units": "%hr"}}]},
    )]))

    output = text_of(await get_planned_workouts_handler({"start_date": "2030-03-05"}, intervals))

    assert "Threshold triples (Run)" in output
    assert "Notes: Easy aerobic" in output
    assert "- 30m 70-80% HR" in output


@pytest.mark.parametrize("arguments, message", [
    ({}, "start_date is required"),
    ({"start_date": "2030-03-05", "end_date": "2030-03-01"}, "can't be before start_date"),
    ({"start_date": "2030-01-01", "end_date": "2030-02-01"}, "date range too large (32 days)"),
])
async def test_get_refuses_invalid_ranges(intervals, http_mock, arguments, message):
    listed = http_mock.get(EVENTS)
    output = text_of(await get_planned_workouts_handler(arguments, intervals))
    assert message in output
    assert not listed.called


# --- update_planned_workout --------------------------------------------------------

async def test_update_replaces_steps_and_notes_keeping_other_fields(intervals, http_mock):
    http_mock.get(EVENT_7).mock(return_value=Response(200, json=saved_event(start_date_local="2030-03-05T06:30:00")))
    updated = http_mock.put(EVENT_7).mock(return_value=Response(200, json=saved_event(name="Easier")))

    output = text_of(await update_planned_workout_handler({
        "workout_id": 7, "name": "Easier", "steps": [{"duration_seconds": 2700, "watts": 170}], "notes": "Tired legs.",
    }, intervals))

    assert json.loads(updated.calls.last.request.content) == {
        "category": "WORKOUT", "type": "Ride", "indoor": True, "name": "Easier",
        "start_date_local": "2030-03-05T06:30:00", "description": "Tired legs.\n\n- 45m 170w",
    }
    assert "✅ Updated on intervals.icu" in output and "Easier" in output


async def test_update_moves_the_date_and_keeps_the_time_and_steps(intervals, http_mock):
    http_mock.get(EVENT_7).mock(return_value=Response(200, json=saved_event(start_date_local="2030-03-05T06:30:00")))
    updated = http_mock.put(EVENT_7).mock(return_value=Response(200, json=saved_event()))

    await update_planned_workout_handler({"workout_id": "7", "date": "2030-03-06"}, intervals)

    body = json.loads(updated.calls.last.request.content)
    assert body["start_date_local"] == "2030-03-06T06:30:00"
    assert body["description"] == STEPS_TEXT
    assert body["name"] == "Threshold triples"


async def test_update_unknown_or_non_workout_id(intervals, http_mock):
    http_mock.get(EVENT_7).mock(return_value=Response(404))
    updated = http_mock.put(EVENT_7)
    output = text_of(await update_planned_workout_handler({"workout_id": 7, "name": "x"}, intervals))
    assert "No planned workout with id 7" in output
    assert not updated.called

    http_mock.get(EVENT_7).mock(return_value=Response(200, json=saved_event(category="NOTE")))
    output = text_of(await update_planned_workout_handler({"workout_id": 7, "name": "x"}, intervals))
    assert "No planned workout with id 7" in output
    assert not updated.called


@pytest.mark.parametrize("kind", ["Swim", "TrailRun", "Yoga", None])
async def test_update_refuses_new_steps_on_other_sports(intervals, http_mock, kind):
    http_mock.get(EVENT_7).mock(return_value=Response(200, json=saved_event(type=kind)))
    updated = http_mock.put(EVENT_7)

    output = text_of(await update_planned_workout_handler(
        {"workout_id": 7, "steps": [{"duration_seconds": 60, "watts": 100}]}, intervals))

    assert "steps can only be replaced on rides and runs" in output
    assert not updated.called


@pytest.mark.parametrize("current, arguments, message", [
    (saved_event(), {"steps": [{"duration_seconds": 60, "pace_seconds_per_km": 300}]},
     "pace_seconds_per_km is for runs; a ride step takes fixed watts"),
    (saved_event(type="Run"), {"steps": [{"duration_seconds": 60, "watts": 100}]},
     "watts is for rides; a run step takes a fixed pace"),
    (saved_event(), {"notes": "Tired legs."}, "on a ride or run, notes can only be changed together with steps"),
    (saved_event(type="Run"), {"planned_load": 40}, "only for WeightTraining"),
    (saved_event(type="WeightTraining"), {"steps": [{"duration_seconds": 60, "watts": 100}]},
     "a WeightTraining session has no steps"),
    (saved_event(type="WeightTraining"), {"notes": "  "}, "notes are required for a WeightTraining session"),
])
async def test_update_checks_changes_against_the_workouts_sport(intervals, http_mock, current, arguments, message):
    http_mock.get(EVENT_7).mock(return_value=Response(200, json=current))
    updated = http_mock.put(EVENT_7)

    output = text_of(await update_planned_workout_handler({"workout_id": 7, **arguments}, intervals))

    assert message in output and "Nothing was sent" in output
    assert not updated.called


async def test_update_replaces_a_runs_steps_with_pace_and_keeps_its_target(intervals, http_mock):
    http_mock.get(EVENT_7).mock(return_value=Response(200, json=saved_event(
        type="Run", indoor=False, target="HR", description="- 30m Z2 HR")))
    updated = http_mock.put(EVENT_7).mock(return_value=Response(200, json=saved_event(type="Run")))

    await update_planned_workout_handler({"workout_id": 7, "steps": [
        {"distance_meters": 8000, "pace_fast_seconds_per_km": 330, "pace_slow_seconds_per_km": 345}]}, intervals)

    assert json.loads(updated.calls.last.request.content) == {
        "category": "WORKOUT", "type": "Run", "indoor": False, "target": "HR", "name": "Threshold triples",
        "start_date_local": "2030-03-05T00:00:00", "description": "- 8km 5:30/km-5:45/km Pace",
    }


async def test_update_changes_a_gym_sessions_notes_duration_and_load_on_their_own(intervals, http_mock):
    http_mock.get(EVENT_7).mock(return_value=Response(200, json=gym_event()))
    updated = http_mock.put(EVENT_7).mock(return_value=Response(200, json=gym_event(moving_time=2700)))

    output = text_of(await update_planned_workout_handler(
        {"workout_id": 7, "notes": "• Deadlift 5×3", "planned_duration_minutes": 45}, intervals))

    assert json.loads(updated.calls.last.request.content) == {
        "category": "WORKOUT", "type": "WeightTraining", "name": "Strength A",
        "start_date_local": "2030-03-05T00:00:00", "description": "• Deadlift 5×3",
        "moving_time": 2700, "icu_training_load": 35,
    }
    assert "✅ Updated on intervals.icu" in output and "⚠️" not in output


async def test_moving_a_gym_session_keeps_its_notes_duration_and_load(intervals, http_mock):
    http_mock.get(EVENT_7).mock(return_value=Response(200, json=gym_event()))
    updated = http_mock.put(EVENT_7).mock(return_value=Response(200, json=gym_event()))

    await update_planned_workout_handler({"workout_id": 7, "date": "2030-03-06"}, intervals)

    body = json.loads(updated.calls.last.request.content)
    assert body["start_date_local"] == "2030-03-06T00:00:00"
    assert body["description"] == GYM_NOTES
    assert (body["moving_time"], body["icu_training_load"]) == (3600, 35)


@pytest.mark.parametrize("arguments, message", [
    ({"workout_id": 7}, "give at least one of date, name, steps, notes"),
    ({"workout_id": 7, "notes": "- 5m easy"}, "would be read as a workout step"),
    ({"workout_id": 7, "planned_duration_minutes": 0}, "planned_duration_minutes must be a whole number from 1 to 480"),
    ({"workout_id": "abc", "name": "x"}, "workout_id must be the planned workout's numeric id"),
    ({"workout_id": 7, "date": "tomorrow"}, "date must be a date as YYYY-MM-DD"),
])
async def test_update_refuses_invalid_input_without_calling_intervals(intervals, http_mock, arguments, message):
    fetched, updated = http_mock.get(EVENT_7), http_mock.put(EVENT_7)

    output = text_of(await update_planned_workout_handler(arguments, intervals))

    assert message in output
    assert not fetched.called and not updated.called


async def test_update_reports_a_rejected_request(intervals, http_mock):
    http_mock.get(EVENT_7).mock(return_value=Response(200, json=saved_event()))
    http_mock.put(EVENT_7).mock(return_value=Response(403, text="Forbidden"))

    output = text_of(await update_planned_workout_handler({"workout_id": 7, "name": "x"}, intervals))

    assert "❌ intervals.icu refused the request (HTTP 403): Forbidden" in output


# --- overlapping calls ---------------------------------------------------------------

def _slow_calendar(http_mock, stored: list[dict]):
    """A calendar whose every response takes a moment, so overlapping calls interleave."""
    import asyncio

    async def list_events(request):
        await asyncio.sleep(0.01)
        return Response(200, json=list(stored))

    async def create(request):
        await asyncio.sleep(0.01)
        stored.append(saved_event(id=len(stored) + 1, **json.loads(request.content)))
        return Response(200, json=stored[-1])

    async def get(request):
        await asyncio.sleep(0.01)
        return Response(200, json=dict(stored[0]))

    async def put(request):
        await asyncio.sleep(0.01)
        stored[0].update(json.loads(request.content))
        return Response(200, json=stored[0])

    http_mock.get(EVENTS).mock(side_effect=list_events)
    created = http_mock.post(EVENTS).mock(side_effect=create)
    http_mock.get(EVENT_7).mock(side_effect=get)
    http_mock.put(EVENT_7).mock(side_effect=put)
    return created


async def test_overlapping_plans_for_one_day_create_only_one_workout(intervals, http_mock):
    """E.g. a client sending the same tool call twice in parallel."""
    import asyncio

    stored: list[dict] = []
    created = _slow_calendar(http_mock, stored)
    arguments = {"date": "2030-03-05", "name": "Threshold triples", "steps": STEPS}

    outputs = await asyncio.gather(*(plan_workout_handler(arguments, intervals) for _ in range(2)))

    assert created.call_count == 1
    assert len(stored) == 1
    assert sorted("nothing was created" in text_of(o) for o in outputs) == [False, True]


async def test_overlapping_updates_to_one_workout_keep_both_changes(intervals, http_mock):
    import asyncio

    stored = [saved_event()]
    _slow_calendar(http_mock, stored)

    await asyncio.gather(
        update_planned_workout_handler({"workout_id": 7, "name": "Renamed"}, intervals),
        update_planned_workout_handler({"workout_id": 7, "steps": [{"duration_seconds": 1800, "watts": 150}]}, intervals),
    )

    assert stored[0]["name"] == "Renamed"
    assert stored[0]["description"] == "- 30m 150w"
