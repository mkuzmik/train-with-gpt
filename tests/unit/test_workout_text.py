"""Structured ride and run steps -> intervals.icu workout text, and parsed steps -> lines."""

import pytest

from train_with_gpt.workout_text import (
    RUN,
    WorkoutError,
    build_description,
    format_duration,
    format_workout_doc,
    render_steps,
)

SWEET_SPOT = [
    {"duration_seconds": 600, "watts_low": 120, "watts_high": 200, "ramp": True, "cadence": 90, "label": "Warmup"},
    {"repeat": 4, "steps": [
        {"duration_seconds": 480, "watts": 250, "cadence_low": 90, "cadence_high": 95},
        {"duration_seconds": 240, "watts": 150},
    ]},
    {"duration_seconds": 600, "watts_low": 180, "watts_high": 120, "ramp": True, "label": "Cooldown"},
]


@pytest.mark.parametrize("seconds, text", [
    (45, "45s"), (60, "1m"), (90, "1m30s"), (3600, "1h"), (5400, "1h30m"), (3750, "1h2m30s"),
])
def test_durations_use_workout_builder_units(seconds, text):
    assert format_duration(seconds) == text


def test_renders_steps_ramps_ranges_cadence_and_repeats():
    lines, total = render_steps(SWEET_SPOT)

    assert lines == [
        "- Warmup 10m ramp 120-200w 90rpm",
        "",
        "4x",
        "- 8m 250w 90-95rpm",
        "- 4m 150w",
        "",
        "- Cooldown 10m ramp 180-120w",
    ]
    assert total == 600 + 4 * (480 + 240) + 600


def test_repeat_blocks_are_separated_by_blank_lines_on_both_sides():
    block = {"repeat": 2, "steps": [{"duration_seconds": 30, "watts": 400}]}
    lines, _ = render_steps([block, block])
    assert lines == ["2x", "- 30s 400w", "", "2x", "- 30s 400w"]


def test_description_puts_notes_above_the_steps():
    text, _ = build_description([{"duration_seconds": 1200, "watts": 180}], "  Easy spin.\nStay seated.  ")
    assert text == "Easy spin.\nStay seated.\n\n- 20m 180w"


def test_empty_notes_are_left_out():
    assert build_description([{"duration_seconds": 60, "watts": 100}], "   ")[0] == "- 1m 100w"


@pytest.mark.parametrize("steps, message", [
    ([], "steps must be a non-empty list"),
    ("10m 200w", "steps must be a non-empty list"),
    ([{"watts": 200}], "steps[0]: give exactly one of duration_seconds or distance_meters"),
    ([{"duration_seconds": 60, "distance_meters": 400, "watts": 200}], "give exactly one of"),
    ([{"distance_meters": 0, "watts": 200}], "distance_meters must be a whole number from 1 to 100000"),
    ([{"distance_meters": 100_001, "watts": 200}], "distance_meters must be a whole number from 1 to 100000"),
    ([{"duration_seconds": 60, "pace_seconds_per_km": 300}], "pace_seconds_per_km is for runs; a ride step takes fixed watts"),
    ([{"duration_seconds": 60, "percent_ftp": 90}], "percent_ftp looks like a relative target; only absolute watts"),
    ([{"duration_seconds": 60, "power_zone": 2}], "looks like a relative target"),
    ([{"duration_seconds": 0, "watts": 200}], "duration_seconds must be a whole number from 1"),
    ([{"duration_seconds": 60.5, "watts": 200}], "duration_seconds must be a whole number"),
    ([{"duration_seconds": True, "watts": 200}], "duration_seconds must be a whole number"),
    ([{"duration_seconds": 60}], "give a power target"),
    ([{"duration_seconds": 60, "watts": 200, "watts_low": 100, "watts_high": 300}], "not both"),
    ([{"duration_seconds": 60, "watts_low": 200}], "give a power target"),
    ([{"duration_seconds": 60, "watts_low": 250, "watts_high": 200}], "watts_low must be below watts_high"),
    ([{"duration_seconds": 60, "watts": 200, "ramp": True}], "a ramp needs watts_low"),
    ([{"duration_seconds": 60, "watts_low": 200, "watts_high": 200, "ramp": True}], "different start and end"),
    ([{"duration_seconds": 60, "watts": 3000}], "watts must be a whole number from 1 to 2500"),
    ([{"duration_seconds": 60, "watts": 200, "cadence": 250}], "cadence must be a whole number from 30 to 200"),
    ([{"duration_seconds": 60, "watts": 200, "cadence_low": 90}], "needs both cadence_low and cadence_high"),
    ([{"duration_seconds": 60, "watts": 200, "cadence_low": 95, "cadence_high": 90}], "cadence_low must be below"),
    ([{"duration_seconds": 60, "watts": 200, "cadence": 90, "cadence_low": 80, "cadence_high": 90}], "not both"),
    ([{"duration_seconds": 60, "watts": 200, "label": "Z2 spin"}], "no digits"),
    ([{"duration_seconds": 60, "watts": 200, "label": "Hard 100%"}], "no digits"),
    ([{"duration_seconds": 60, "watts": 200, "power": "high"}], "unknown field(s) power"),
    ([{"repeat": 1, "steps": [{"duration_seconds": 60, "watts": 200}]}], "repeat must be a whole number from 2"),
    ([{"repeat": 3, "steps": []}], "steps[0].steps must be a non-empty list"),
    ([{"repeat": 3, "steps": [{"repeat": 2, "steps": [{"duration_seconds": 60, "watts": 200}]}]}],
     "repeats can't be nested"),
    ([{"repeat": 3, "steps": [{"duration_seconds": 60, "watts": 200}], "watts": 100}], "a repeat block has only"),
    ([{"duration_seconds": 6 * 3600, "watts": 150}, {"duration_seconds": 3 * 3600, "watts": 150}],
     "the maximum is 8h"),
])
def test_invalid_steps_are_refused_with_a_clear_message(steps, message):
    with pytest.raises(WorkoutError) as error:
        render_steps(steps)
    assert message in str(error.value)


@pytest.mark.parametrize("label", [
    "Press lap when ready", "PRESS LAP", "Ramp up", "Freeride", "Easy pace", "Low HR", "Hold rpm",
    "Last km", "Final mtr",
])
def test_labels_with_workout_builder_keywords_are_refused(label):
    """intervals.icu reads these anywhere in a step: 'press lap' makes the step wait for the
    lap button on Garmin, others change the target."""
    with pytest.raises(WorkoutError, match="reserved"):
        render_steps([{"duration_seconds": 600, "watts": 200, "label": label}])


@pytest.mark.parametrize("label", ["Warmup", "Main set", "Over-unders", "Lapland", "Shred", "Cooldown"])
def test_ordinary_labels_are_kept(label):
    assert render_steps([{"duration_seconds": 600, "watts": 200, "label": label}])[0] == [f"- {label} 10m 200w"]


@pytest.mark.parametrize("notes", ["Warm up well\n- 5m easy", "Do this 3x", "Main set 4X  "])
def test_notes_that_would_parse_as_steps_or_repeats_are_refused(notes):
    with pytest.raises(WorkoutError, match="would be read as a workout step or repeat"):
        build_description([{"duration_seconds": 60, "watts": 100}], notes)


def test_reads_back_parsed_steps_in_watts_with_cadence_and_repeats():
    # Shape from intervals.icu's workout_doc with resolve=true (`_power` in watts).
    doc = {"steps": [
        {"text": "Warmup", "duration": 600, "ramp": True, "warmup": True,
         "power": {"start": 40.0, "end": 66.7, "units": "%ftp"}, "_power": {"start": 120.0, "end": 200.0},
         "cadence": {"value": 90.0, "units": "rpm"}},
        {"reps": 4, "text": "4x", "steps": [
            {"duration": 480, "power": {"value": 250, "units": "w"}, "cadence": {"start": 90, "end": 95, "units": "rpm"}},
            {"duration": 240, "power": {"value": 50.0, "units": "%ftp"}},
        ]},
        {"duration": 1200, "freeride": True},
    ]}

    assert format_workout_doc(doc) == [
        "   - Warmup 10m ramp 120-200 W 90 rpm",
        "   4x",
        "     - 8m 250 W 90-95 rpm",
        "     - 4m 50% FTP",
        "   - 20m free ride",
    ]


def test_no_steps_reads_back_as_nothing():
    assert format_workout_doc(None) == []
    assert format_workout_doc({}) == []
    assert format_workout_doc({"steps": []}) == []


def test_fixed_watts_read_back_as_one_value_not_a_range():
    """With resolve=true, intervals.icu gives a fixed step's resolved target start == end == value."""
    doc = {"steps": [
        {"duration": 300, "power": {"value": 220, "units": "w"}, "_power": {"value": 220, "start": 220, "end": 220}},
        {"duration": 300, "power": {"start": 200, "end": 240, "units": "w"}, "_power": {"start": 200, "end": 240}},
        {"duration": 600, "ramp": True, "power": {"start": 120, "end": 200, "units": "w"},
         "_power": {"start": 120, "end": 200}},
    ]}

    assert format_workout_doc(doc) == [
        "   - 5m 220 W",
        "   - 5m 200-240 W",
        "   - 10m ramp 120-200 W",
    ]


# --- runs and distances ---------------------------------------------------------

@pytest.mark.parametrize("meters, text", [(800, "800mtr"), (1500, "1500mtr"), (5000, "5km"), (42000, "42km")])
def test_distances_use_workout_builder_units(meters, text):
    """'m' means minutes in the workout builder, so metres are written 'mtr'."""
    lines, total = render_steps([{"distance_meters": meters, "watts": 200}])
    assert lines == [f"- {text} 200w"]
    assert total == 0


def test_renders_a_run_with_pace_ranges_distances_and_repeats():
    steps = [
        {"duration_seconds": 900, "pace_fast_seconds_per_km": 340, "pace_slow_seconds_per_km": 360, "label": "Warmup"},
        {"repeat": 6, "steps": [
            {"distance_meters": 800, "pace_fast_seconds_per_km": 245, "pace_slow_seconds_per_km": 250},
            {"distance_meters": 400, "pace_fast_seconds_per_km": 360, "pace_slow_seconds_per_km": 390},
        ]},
        {"duration_seconds": 600, "pace_seconds_per_km": 360},
        {"distance_meters": 2000, "pace_seconds_per_km": 600},
    ]

    lines, total = render_steps(steps, RUN)

    assert lines == [
        "- Warmup 15m 5:40/km-6:00/km Pace",
        "",
        "6x",
        "- 800mtr 4:05/km-4:10/km Pace",
        "- 400mtr 6:00/km-6:30/km Pace",
        "",
        "- 10m 6:00/km Pace",
        "- 2km 10:00/km Pace",
    ]
    assert total == 900 + 600  # distance steps have no fixed duration


@pytest.mark.parametrize("step, message", [
    ({"duration_seconds": 60}, "give a pace target"),
    ({"duration_seconds": 60, "pace_fast_seconds_per_km": 250}, "give a pace target"),
    ({"duration_seconds": 60, "pace_seconds_per_km": 119}, "pace_seconds_per_km must be a whole number from 120 to 900"),
    ({"duration_seconds": 60, "pace_seconds_per_km": 901}, "from 120 to 900"),
    ({"duration_seconds": 60, "pace_seconds_per_km": 300, "pace_fast_seconds_per_km": 250,
      "pace_slow_seconds_per_km": 260}, "not both"),
    ({"duration_seconds": 60, "pace_fast_seconds_per_km": 260, "pace_slow_seconds_per_km": 250},
     "pace_fast_seconds_per_km must be below pace_slow_seconds_per_km"),
    ({"duration_seconds": 60, "watts": 250}, "watts is for rides; a run step takes a fixed pace"),
    ({"duration_seconds": 60, "pace_seconds_per_km": 300, "cadence": 180}, "cadence is for rides"),
    ({"duration_seconds": 60, "pace_seconds_per_km": 300, "ramp": True}, "ramp is for rides"),
    ({"duration_seconds": 60, "threshold_pace_percent": 95}, "looks like a relative target; only absolute pace"),
    ({"duration_seconds": 60, "hr_bpm": 150}, "looks like a relative target"),
    ({"distance_meters": 50_001, "pace_seconds_per_km": 300}, "distance_meters must be a whole number from 1 to 50000"),
    ({"duration_seconds": 60, "pace_seconds_per_km": 300, "label": "Easy pace"}, "reserved"),
])
def test_invalid_run_steps_are_refused(step, message):
    with pytest.raises(WorkoutError) as error:
        render_steps([step], RUN)
    assert message in str(error.value)


def test_reads_back_distances_and_resolved_pace_as_minutes_per_km():
    # Pace resolved to m/s with resolve=true (`_pace`), per the API spec.
    doc = {"steps": [
        {"distance": 5000, "pace": {"value": 300, "units": "secs/km"}, "_pace": {"value": 1000 / 300}},
        {"reps": 6, "steps": [
            {"distance": 800, "_pace": {"start": 1000 / 250, "end": 1000 / 245}},
            {"distance": 400.0, "_pace": {"start": 1000 / 390, "end": 1000 / 360}},
        ]},
        {"duration": 600, "_pace": {"value": 1000 / 360, "start": 1000 / 360, "end": 1000 / 360}},
        {"duration": 600, "_pace": {"start": 1000 / 600, "end": 1000 / 590}},
    ]}

    assert format_workout_doc(doc) == [
        "   - 5 km 5:00/km",
        "   6x",
        "     - 800 m 4:05-4:10/km",
        "     - 400 m 6:00-6:30/km",
        "   - 10m 6:00/km",
        "   - 10m 9:50-10:00/km",
    ]


def test_unresolved_relative_pace_reads_back_as_before():
    doc = {"steps": [{"duration": 600, "pace": {"start": 80, "end": 90, "units": "%pace"}}]}
    assert format_workout_doc(doc) == ["   - 10m 80-90% pace"]


def test_distance_steps_show_their_distance_not_the_estimated_duration():
    """intervals.icu adds an estimated duration to distance steps (and an estimated
    `_distance` to timed ones); the step's own length is what was planned."""
    doc = {"steps": [
        {"duration": 600, "_distance": 1818.1818, "pace": {"value": 330, "units": "secs/km"}},
        {"reps": 6, "duration": 1188, "distance": 4800.0, "steps": [
            {"duration": 198, "distance": 800.0, "pace": {"start": 245, "end": 250, "units": "secs/km"},
             "_pace": {"value": 4.040816, "start": 4.0, "end": 4.081633}},
        ]},
        {"duration": 600, "distance": 5000.0, "power": {"start": 200, "end": 220, "units": "w"}},
    ]}

    assert format_workout_doc(doc) == [
        "   - 10m 5:30/km",
        "   6x",
        "     - 800 m 4:05-4:10/km",
        "   - 5 km 200-220 W",
    ]


def test_fixed_targets_resolved_with_a_tolerance_band_read_back_as_the_fixed_value():
    """With resolve=true, intervals.icu puts a band of a few percent around a fixed
    target in `start`/`end`. Only a planned range or zone reads back as a range."""
    doc = {"steps": [
        {"duration": 600, "pace": {"value": 300, "units": "secs/km"},
         "_pace": {"value": 3.3333333, "start": 3.25, "end": 3.4166667}},
        {"duration": 600, "pace": {"value": 90, "units": "%pace"},
         "_pace": {"value": 1000 / 320, "start": 3.05, "end": 3.2}},
        {"duration": 600, "pace": {"value": 2, "units": "pace_zone"},
         "_pace": {"value": 1000 / 350, "start": 1000 / 360, "end": 1000 / 340}},
        {"duration": 600, "power": {"value": 150, "units": "w"},
         "_power": {"value": 150.0, "start": 146.0, "end": 154.0}},
        {"duration": 600, "power": {"value": 2, "units": "power_zone"},
         "_power": {"value": 150.0, "start": 130.0, "end": 170.0}},
    ]}

    assert format_workout_doc(doc) == [
        "   - 10m 5:00/km",
        "   - 10m 5:20/km",
        "   - 10m 5:40-6:00/km",
        "   - 10m 150 W",
        "   - 10m 130-170 W",
    ]
