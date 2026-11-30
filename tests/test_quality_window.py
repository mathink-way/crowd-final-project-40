import unittest

from quality_control.window import collect_events, decide_worker, enforce_window, evaluate_window, extract_events


class FakeAPI:
    def __init__(self):
        self.values = {("worker", "access"): 1}
        self.writes = []

    def get_skill(self, user_id, skill_id):
        value = self.values.get((user_id, skill_id))
        if value is None:
            return None
        return {"user_id": user_id, "skill_id": skill_id, "value": value}

    def put_skill(self, user_id, skill_id, value):
        self.values[(user_id, skill_id)] = value
        self.writes.append((user_id, skill_id, value))
        return {"user_id": user_id, "skill_id": skill_id, "value": value}


def event(kind, when, index, correct):
    return {
        "user_id": "worker",
        "assignment_id": f"{kind}-{when}",
        "photo_id": str(index),
        "kind": kind,
        "submitted": when,
        "task_index": index,
        "correct": correct,
    }


class WindowTests(unittest.TestCase):
    def test_fewer_than_five_scored_items_do_not_decide(self):
        decision = evaluate_window([True, True, False, True])
        self.assertEqual(decision, {"count": 4, "correct": 3, "pass": None})

    def test_four_out_of_five_passes(self):
        self.assertTrue(evaluate_window([True, True, True, True, False])["pass"])

    def test_six_out_of_eight_fails(self):
        self.assertFalse(evaluate_window([True, True, True, True, True, True, False, False])["pass"])

    def test_only_last_eight_scored_items_count(self):
        decision = evaluate_window([False, False, True, True, True, True, True, True, True, True])
        self.assertEqual((decision["correct"], decision["count"], decision["pass"]), (8, 8, True))

    def test_training_precedes_enforcement(self):
        events = [event("exam", "2026-01-02T00:00:00Z", index, False) for index in range(6)]
        self.assertIsNone(decide_worker(events)["pass"])

    def test_failed_window_revokes_access_skill(self):
        api = FakeAPI()
        events = [event("training", "2026-01-01T00:00:00Z", index, index < 4) for index in range(5)]
        events.append(event("honey", "2026-01-02T00:00:00Z", 0, False))
        result = enforce_window(api, events, "access")
        self.assertEqual(result["revoked"], 1)
        self.assertEqual(api.values[("worker", "access")], 0)

    def test_cross_source_order_uses_last_eight_after_training(self):
        events = [event("training", "2026-01-01T00:00:00Z", index, True) for index in range(5)]
        events += [event("exam", "2026-01-02T00:00:00Z", index, True) for index in range(6)]
        events += [event("honey", "2026-01-03T00:00:00Z", index, False) for index in range(2)]
        decision = decide_worker(list(reversed(events)))
        self.assertEqual((decision["correct"], decision["count"], decision["pass"]), (6, 8, False))

    def test_extracts_five_exam_events(self):
        references = {str(index): {"image": f"https://example.test/{index}", "status": "none", "boxes": []} for index in range(5)}
        assignment = {
            "id": "exam-1",
            "user_id": "worker",
            "pool_id": "exam-pool",
            "status": "ACCEPTED",
            "submitted": "2026-01-01T00:00:00Z",
            "tasks": [{"pool_id": "exam-pool", "input_values": {"photo_id": str(index), "image": f"https://example.test/{index}"}} for index in range(5)],
            "solutions": [{"output_values": {"status": "none", "boxes": []}} for _ in range(5)],
        }
        events = extract_events(assignment, references, "exam-pool", "exam")
        self.assertEqual(len(events), 5)
        self.assertTrue(all(item["correct"] for item in events))

    def test_collect_rejects_duplicate_assignment(self):
        source = {"pool_id": "pool", "kind": "honey", "references": {}, "assignments": []}
        self.assertEqual(collect_events([source]), [])


if __name__ == "__main__":
    unittest.main()
