import math


_BOX_KEYS = ("left", "top", "width", "height")


def valid_box(box):
    try:
        left, top, width, height = (box[key] for key in _BOX_KEYS)
    except (KeyError, TypeError):
        return False
    values = (left, top, width, height)
    return (
        all(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) for value in values)
        and 0 <= left < 1
        and 0 <= top < 1
        and width > 0
        and height > 0
        and left + width <= 1 + 1e-10
        and top + height <= 1 + 1e-10
    )


def iou(first, second):
    overlap_width = max(
        0,
        min(first["left"] + first["width"], second["left"] + second["width"])
        - max(first["left"], second["left"]),
    )
    overlap_height = max(
        0,
        min(first["top"] + first["height"], second["top"] + second["height"])
        - max(first["top"], second["top"]),
    )
    overlap = overlap_width * overlap_height
    union = first["width"] * first["height"] + second["width"] * second["height"] - overlap
    return overlap / union


def grade_answer(reference, answer, threshold=0.5):
    if not 0 < threshold <= 1:
        raise ValueError("IoU threshold must lie in (0, 1]")
    if not isinstance(reference, dict) or not isinstance(answer, dict):
        return False
    status = reference.get("status")
    if status not in {"none", "present"} or answer.get("status") != status:
        return False
    reference_boxes = reference.get("boxes", [])
    answer_boxes = answer.get("boxes", [])
    if not isinstance(reference_boxes, list) or not isinstance(answer_boxes, list):
        return False
    if not all(valid_box(box) for box in reference_boxes + answer_boxes):
        return False
    if status == "none":
        return not reference_boxes and not answer_boxes
    if not reference_boxes or len(reference_boxes) != len(answer_boxes):
        return False

    candidates = [
        [index for index, answer_box in enumerate(answer_boxes) if iou(reference_box, answer_box) >= threshold]
        for reference_box in reference_boxes
    ]
    matching = {}

    def augment(reference_index, visited):
        for answer_index in candidates[reference_index]:
            if answer_index in visited:
                continue
            visited.add(answer_index)
            if answer_index not in matching or augment(matching[answer_index], visited):
                matching[answer_index] = reference_index
                return True
        return False

    return all(augment(index, set()) for index in range(len(reference_boxes)))


def grade_exam(reference_by_id, answers, count=6, minimum=5, threshold=0.5):
    if len(answers) != count or not 0 <= minimum <= count:
        raise ValueError("invalid answer count or pass threshold")
    photo_ids = [str(answer["photo_id"]) for answer in answers]
    if len(set(photo_ids)) != count or any(photo_id not in reference_by_id for photo_id in photo_ids):
        raise ValueError("duplicate or unknown photo ID")
    details = [
        {
            "photo_id": photo_id,
            "correct": grade_answer(reference_by_id[photo_id], answer, threshold),
        }
        for photo_id, answer in zip(photo_ids, answers)
    ]
    correct = sum(item["correct"] for item in details)
    return {"correct": correct, "total": count, "passed": correct >= minimum, "details": details}
