import unittest

from quality_control.scoring import grade_answer, grade_exam, iou


class ScoringTests(unittest.TestCase):
    def test_iou_for_identical_boxes_is_one(self):
        box = {"left": 0.1, "top": 0.2, "width": 0.3, "height": 0.4}
        self.assertAlmostEqual(iou(box, box), 1.0)

    def test_one_to_one_matching_accepts_reordered_boxes(self):
        boxes = [
            {"left": 0.1, "top": 0.1, "width": 0.2, "height": 0.2},
            {"left": 0.6, "top": 0.1, "width": 0.2, "height": 0.2},
        ]
        reference = {"status": "present", "boxes": boxes}
        answer = {"status": "present", "boxes": list(reversed(boxes))}
        self.assertTrue(grade_answer(reference, answer))

    def test_extra_box_fails(self):
        box = {"left": 0.1, "top": 0.1, "width": 0.2, "height": 0.2}
        self.assertFalse(grade_answer({"status": "present", "boxes": [box]}, {"status": "present", "boxes": [box, box]}))

    def test_empty_status_requires_empty_boxes(self):
        self.assertTrue(grade_answer({"status": "none", "boxes": []}, {"status": "none", "boxes": []}))
        self.assertFalse(grade_answer({"status": "none", "boxes": []}, {"status": "broken", "boxes": []}))

    def test_exam_rejects_duplicate_photo_ids(self):
        references = {"1": {"status": "none", "boxes": []}}
        answers = [{"photo_id": "1", "status": "none", "boxes": []}] * 2
        with self.assertRaises(ValueError):
            grade_exam(references, answers, count=2, minimum=1)


if __name__ == "__main__":
    unittest.main()
