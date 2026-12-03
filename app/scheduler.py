from functools import lru_cache

from .models import PERIODS, Block, PlanResult, Profile, Schedule, contains, overlapping


class ScheduleError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def inspect_schedule(profile: Profile, schedule: Schedule) -> list[str]:
    """Report violations with stable codes, independent of any provider."""
    issues = []
    by_ref = {block.ref: block for block in schedule.blocks}
    if len(by_ref) != len(schedule.blocks):
        issues.append("duplicate_activity")
    if any(a.start > b.start for a, b in zip(schedule.blocks, schedule.blocks[1:])):
        issues.append("out_of_order")
    if overlapping(schedule.blocks):
        issues.append("overlap")
    if any(not any(contains(w, b) for w in profile.availability) for b in schedule.blocks):
        issues.append("outside_availability")
    goals = {f"g{i}": g for i, g in enumerate(profile.goals, 1)}
    commitments = {f"c{i}": c for i, c in enumerate(profile.commitments, 1)}
    if set(by_ref) - goals.keys() - commitments.keys():
        issues.append("unknown_activity")
    if any(goal.required and ref not in by_ref for ref, goal in goals.items()):
        issues.append("missing_required_goal")
    if any(ref not in by_ref or (by_ref[ref].start, by_ref[ref].end) != (c.start, c.end)
           for ref, c in commitments.items()):
        issues.append("changed_commitment")
    if any(ref in by_ref and by_ref[ref].end - by_ref[ref].start != goal.minutes
           for ref, goal in goals.items()):
        issues.append("wrong_duration")
    return issues


def accepted(profile: Profile, schedule: Schedule, source, warnings=None) -> PlanResult:
    refs = {block.ref for block in schedule.blocks}
    issues = inspect_schedule(profile, schedule)
    if issues:
        raise ScheduleError(",".join(issues))
    preferred = []
    for block in schedule.blocks:
        if block.ref.startswith("g"):
            period = profile.goals[int(block.ref[1:]) - 1].period
            if period != "any":
                start, end = PERIODS[period]
                if not start <= block.start < block.end <= end:
                    preferred.append(block.ref)
    notes = list(warnings or [])
    if preferred:
        notes.append("preferred_period_unmet")
    return PlanResult(schedule=schedule, source=source,
                      omitted=[f"g{i}" for i in range(1, len(profile.goals) + 1) if f"g{i}" not in refs],
                      warnings=notes)


def free_gaps(profile: Profile) -> tuple[tuple[int, int], ...]:
    gaps = []
    commitments = sorted(profile.commitments, key=lambda c: c.start)
    for window in sorted(profile.availability, key=lambda w: w.start):
        cursor = window.start
        for c in commitments:
            if contains(window, c):
                if cursor < c.start:
                    gaps.append((cursor, c.start))
                cursor = c.end
        if cursor < window.end:
            gaps.append((cursor, window.end))
    return tuple(gaps)


def local_schedule(profile: Profile, revision: int = 0) -> Schedule:
    """Pack required goals into free gaps, then add optional goals in input order."""
    gaps = free_gaps(profile)
    required = sorted((i for i, g in enumerate(profile.goals) if g.required),
                      key=lambda i: -profile.goals[i].minutes)

    @lru_cache(maxsize=None)
    def feasible(index: int, capacities: tuple[int, ...]) -> bool:
        if index == len(required):
            return True
        minutes = profile.goals[required[index]].minutes
        for capacity in set(capacities):
            if capacity >= minutes:
                remaining = list(capacities)
                remaining[remaining.index(capacity)] -= minutes
                if feasible(index + 1, tuple(sorted(remaining, reverse=True))):
                    return True
        return False

    def options(goal, slots):
        choices = []
        for j, (start, end) in enumerate(slots):
            if end - start < goal.minutes:
                continue
            low, high = PERIODS.get(goal.period, (0, 1440))
            preferred = max(low, start)
            if preferred + goal.minutes <= min(high, end):
                choices.append((False, (j - revision) % len(slots), j, preferred))
            if preferred != start or preferred + goal.minutes > min(high, end):
                choices.append((True, (j - revision) % len(slots), j, start))
        return [(j, start) for _, _, j, start in sorted(choices)]

    def split(slots, j, start, end):
        begin, finish = slots[j]
        remainder = [(a, b) for a, b in ((begin, start), (end, finish)) if a < b]
        return slots[:j] + remainder + slots[j + 1:]

    slots = list(gaps)
    capacities = tuple(sorted((end - start for start, end in slots), reverse=True))
    if not feasible(0, capacities):
        raise ScheduleError("required_goals_do_not_fit")
    blocks = [Block(ref=f"c{i}", start=c.start, end=c.end) for i, c in enumerate(profile.commitments, 1)]
    for index, i in enumerate(required):
        goal = profile.goals[i]
        for j, start in options(goal, slots):
            end = start + goal.minutes
            remaining = split(slots, j, start, end)
            if feasible(index + 1, tuple(sorted((b - a for a, b in remaining), reverse=True))):
                slots = remaining
                blocks.append(Block(ref=f"g{i + 1}", start=start, end=end))
                break
    for i, goal in enumerate(profile.goals):
        if not goal.required:
            choices = options(goal, slots)
            if choices:
                j, start = choices[0]
                end = start + goal.minutes
                slots = split(slots, j, start, end)
                blocks.append(Block(ref=f"g{i + 1}", start=start, end=end))
    return Schedule(blocks=sorted(blocks, key=lambda block: block.start))
