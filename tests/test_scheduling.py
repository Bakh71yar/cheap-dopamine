import pytest
from pydantic import ValidationError

from app.models import Block, Profile, Schedule
from app.scheduler import ScheduleError, accepted, inspect_schedule, local_schedule


def profile(**changes):
    return Profile.model_validate({
        "availability": [{"start": 540, "end": 780}],
        "commitments": [{"title": "Lecture", "start": 650, "end": 690}],
        "goals": [{"title": "Practice", "minutes": 60}, {"title": "Read", "minutes": 45}],
        **changes,
    })


@pytest.mark.parametrize("changes", [
    {"availability": [{"start": 540, "end": 600}, {"start": 590, "end": 900}]},
    {"commitments": [{"title": "Meeting", "start": 400, "end": 480}]},
    {"commitments": [{"title": "A", "start": 600, "end": 660}, {"title": "B", "start": 640, "end": 680}]},
    {"goals": [{"title": "Run", "minutes": "60"}]},
    {"availability": [{"start": 600, "end": 600}]},
    {"goals": []},
])
def test_bad_profiles(changes):
    with pytest.raises(ValidationError):
        profile(**changes)


def test_solver_preserves_required_activities_and_is_deterministic():
    request = profile()
    one = local_schedule(request)
    assert one == local_schedule(request)
    assert inspect_schedule(request, one) == []
    assert len(one.blocks) == 3


def test_required_packing_does_not_spend_only_large_gap_on_a_small_goal():
    request = profile(
        availability=[{"start": 480, "end": 580}, {"start": 600, "end": 660}],
        commitments=[],
        goals=[{"title": "Short", "minutes": 60}, {"title": "Long", "minutes": 95}],
    )
    result = local_schedule(request)
    assert [(b.ref, b.start) for b in result.blocks] == [("g2", 480), ("g1", 600)]


def test_preference_can_start_inside_a_gap():
    request = profile(
        availability=[{"start": 690, "end": 780}], commitments=[],
        goals=[{"title": "Study", "minutes": 30, "period": "afternoon"}],
    )
    assert local_schedule(request).blocks[0].start == 720


def test_no_false_success_when_required_goal_cannot_fit_contiguously():
    request = profile(goals=[{"title": "Study", "minutes": 125}])
    with pytest.raises(ScheduleError, match="required_goals_do_not_fit"):
        local_schedule(request)


def test_optional_activity_can_be_omitted():
    request = profile(goals=[{"title": "Study", "minutes": 90},
                             {"title": "Extra", "minutes": 120, "required": False}])
    result = accepted(request, local_schedule(request), "local")
    assert result.omitted == ["g2"]


def test_reports_multiple_violations_without_upstream_call():
    request = profile()
    schedule = Schedule(blocks=[
        Block(ref="g1", start=610, end=650), Block(ref="g1", start=530, end=640),
        Block(ref="g8", start=600, end=620),
    ])
    assert set(inspect_schedule(request, schedule)) == {
        "duplicate_activity", "out_of_order", "overlap", "outside_availability",
        "unknown_activity", "missing_required_goal", "changed_commitment", "wrong_duration",
    }


def test_back_to_back_is_valid():
    request = profile()
    assert inspect_schedule(request, Schedule(blocks=[
        Block(ref="g1", start=545, end=605), Block(ref="g2", start=605, end=650),
        Block(ref="c1", start=650, end=690),
    ])) == []
