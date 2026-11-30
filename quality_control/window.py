from datetime import datetime, timezone

from .scoring import grade_answer


MIN_SCORED = 5
MAX_SCORED = 8
VALID_KINDS = {"training", "exam", "honey"}


def evaluate_window(values, minimum=MIN_SCORED, maximum=MAX_SCORED, required_fraction=0.8):
    if not 0 < minimum <= maximum:
        raise ValueError("invalid window bounds")
    if not 0 < required_fraction <= 1:
        raise ValueError("invalid required fraction")
    scored = [value for value in values if value is not None][-maximum:]
    if not all(isinstance(value, bool) for value in scored):
        raise ValueError("score must be bool or None")
    correct = sum(scored)
    count = len(scored)
    return {
        "count": count,
        "correct": correct,
        "pass": None if count < minimum else correct / count >= required_fraction,
    }


def _event_key(event):
    submitted = datetime.fromisoformat(event["submitted"].replace("Z", "+00:00"))
    if submitted.tzinfo is None:
        submitted = submitted.replace(tzinfo=timezone.utc)
    return (
        submitted.timestamp(),
        0 if event["kind"] == "training" else 1,
        event["assignment_id"],
        event["task_index"],
    )


def decide_worker(events, **window_options):
    if not events or not any(event["kind"] == "training" for event in events):
        return {"count": 0, "correct": 0, "pass": None}
    if len({event["user_id"] for event in events}) != 1:
        raise ValueError("events contain multiple workers")
    identities = {(event["assignment_id"], event["photo_id"]) for event in events}
    if len(identities) != len(events):
        raise ValueError("duplicate scoring event")
    ordered = sorted(events, key=_event_key)
    first_training = next(index for index, event in enumerate(ordered) if event["kind"] == "training")
    return evaluate_window((event["correct"] for event in ordered[first_training:]), **window_options)


def enforce_window(api, events, skill_id, **window_options):
    workers = {}
    for event in events:
        workers.setdefault(event["user_id"], []).append(event)
    summary = {"workers": len(workers), "insufficient": 0, "passed": 0, "revoked": 0, "already_blocked": 0}
    for user_id, worker_events in workers.items():
        decision = decide_worker(worker_events, **window_options)
        if decision["pass"] is None:
            summary["insufficient"] += 1
            continue
        if decision["pass"]:
            summary["passed"] += 1
            continue
        current = api.get_skill(user_id, skill_id)
        if current is None or current.get("value") == 0:
            summary["already_blocked"] += 1
            continue
        observed = api.put_skill(user_id, skill_id, 0)
        if (
            str(observed.get("user_id")) != str(user_id)
            or str(observed.get("skill_id")) != str(skill_id)
            or observed.get("value") != 0
        ):
            raise RuntimeError("skill readback mismatch")
        summary["revoked"] += 1
    return summary


def collect_events(sources):
    events = []
    assignments_seen = set()
    for source in sources:
        pool_id = source["pool_id"]
        kind = source["kind"]
        references = source["references"]
        for assignment in source["assignments"]:
            identity = (pool_id, assignment.get("id"))
            if identity in assignments_seen:
                raise ValueError("duplicate assignment")
            assignments_seen.add(identity)
            events.extend(extract_events(assignment, references, pool_id, kind))
    return events


def extract_events(assignment, references, pool_id, kind):
    if kind not in VALID_KINDS:
        raise ValueError("unknown source kind")
    if (
        assignment.get("pool_id") != pool_id
        or assignment.get("status") != "ACCEPTED"
        or not assignment.get("id")
        or not assignment.get("user_id")
        or not assignment.get("submitted")
    ):
        raise ValueError("wrong assignment or missing submitted time")
    tasks = assignment.get("tasks")
    solutions = assignment.get("solutions")
    if not isinstance(tasks, list) or not isinstance(solutions, list) or len(tasks) != len(solutions):
        raise ValueError("invalid tasks or solutions")
    if kind == "training" and len(tasks) != 5:
        raise ValueError("expected five training tasks")
    if kind == "exam" and len(tasks) not in {5, 6}:
        raise ValueError("expected five or six exam tasks")
    if kind == "honey" and not 2 <= len(tasks) <= 4:
        raise ValueError("expected two to four honey tasks")

    events = []
    photo_ids = []
    for task_index, (task, solution) in enumerate(zip(tasks, solutions)):
        inputs = task.get("input_values", {})
        photo_id = str(inputs.get("photo_id", ""))
        photo_ids.append(photo_id)
        if task.get("pool_id") != pool_id or not photo_id:
            raise ValueError("wrong task pool or photo ID")
        if photo_id not in references:
            if kind != "honey":
                raise ValueError("unexpected task")
            continue
        reference = references[photo_id]
        if inputs.get("image") != reference["image"]:
            raise ValueError("wrong image")
        output = solution.get("output_values", {})
        if not isinstance(output, dict):
            raise ValueError("invalid solution")
        correct = None if output.get("status") == "broken" else grade_answer(
            reference,
            {"status": output.get("status"), "boxes": output.get("boxes", [])},
        )
        events.append(
            {
                "user_id": assignment["user_id"],
                "assignment_id": assignment["id"],
                "photo_id": photo_id,
                "kind": kind,
                "submitted": assignment["submitted"],
                "task_index": task_index,
                "correct": correct,
            }
        )
    if len(set(photo_ids)) != len(photo_ids):
        raise ValueError("duplicate photo ID")
    if kind == "honey" and len(events) != 1:
        raise ValueError("expected exactly one honey control")
    return events
