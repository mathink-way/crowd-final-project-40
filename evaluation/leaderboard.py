"""Лидерборд моделей по итоговой разметке data/golden/golden.jsonl (все 400 фото).

    python evaluation/leaderboard.py
    -> predictions/leaderboard.csv         лучшая конфигурация каждой модели
       predictions/leaderboard_groups.csv  те же конфигурации в разрезе source_group и hard_tag
       predictions/thresholds.csv          перебор порога уверенности для Grounding DINO и OWLv2

Метрика как в условии: внутри фото максимальное паросочетание "эталон - предсказание"
с IoU >= порога (каждая рамка не более чем в одной паре); TP, FP, FN суммируются
по набору, F1 = 2TP / (2TP + FP + FN).

Обработка рамок как в models_eval.ipynb: фильтр по score (для DINO и OWLv2),
затем удаление дублей с IoU >= 0.8 (по убыванию score, у Qwen score нет).

Строки с error не подменяются пустым списком: у такого фото нет ответа,
все его эталонные рамки идут в FN, FP не добавляется, а фото без бабочек
с ошибкой не считается правильным пустым ответом (оно в errors, а не в чистых).
"""

import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREDICTIONS = ROOT / "predictions"
GOLDEN = ROOT / "data/golden/golden.jsonl"
MANIFEST = ROOT / "data/manifest.csv"

DETECTORS = ["grounding_dino_tiny", "owlv2_base"]
QWEN = "qwen3_vl_2b"
THRESHOLD_GRID = [i / 100 for i in range(5, 96, 5)]
IOU_THRESHOLDS = (0.5, 0.75)
NMS_IOU = 0.8


def iou(a, b):
    x1, y1 = max(a["left"], b["left"]), max(a["top"], b["top"])
    x2 = min(a["left"] + a["width"], b["left"] + b["width"])
    y2 = min(a["top"] + a["height"], b["top"] + b["height"])
    intersection = max(0, x2 - x1) * max(0, y2 - y1)
    union = a["width"] * a["height"] + b["width"] * b["height"] - intersection
    return intersection / union if union > 0 else 0.0


def matches(truth, predicted, threshold):
    """Максимальное паросочетание (алгоритм Куна) по рёбрам IoU >= threshold."""
    edges = [[j for j, box in enumerate(predicted) if iou(gt, box) >= threshold] for gt in truth]
    matched = [-1] * len(predicted)

    def visit(i, seen):
        for j in edges[i]:
            if j in seen:
                continue
            seen.add(j)
            if matched[j] == -1 or visit(matched[j], seen):
                matched[j] = i
                return True
        return False

    return sum(visit(i, set()) for i in range(len(truth)))


def prepare_boxes(row, score_threshold):
    """None для строки с ошибкой (ответа нет), иначе список рамок после порога и удаления дублей."""
    if row.get("error") is not None:
        return None
    boxes = row["detections"]
    if score_threshold is not None:
        boxes = [b for b in boxes if b["score"] >= score_threshold]
    boxes = sorted(boxes, key = lambda b: b.get("score", 1), reverse = True)
    kept = []
    for box in boxes:
        if all(iou(box, previous) < NMS_IOU for previous in kept):
            kept.append(box)
    return kept


def load_gold():
    gold = {}
    for line in GOLDEN.open():
        row = json.loads(line)
        gold[str(row["photo_id"])] = row["boxes"]
    with MANIFEST.open() as file:
        meta = {row["photo_id"]: row for row in csv.DictReader(file)}
    assert set(gold) == set(meta), "golden.jsonl и manifest.csv расходятся по photo_id"
    return gold, meta


def load_predictions(name):
    rows = [json.loads(line) for line in (PREDICTIONS / f"{name}.jsonl").open()]
    by_id = {}
    for row in rows:
        row["photo_id"] = str(row["photo_id"])
        assert row["photo_id"] not in by_id, f"{name}: дубль photo_id {row['photo_id']}"
        by_id[row["photo_id"]] = row
    return by_id


def per_photo(name, score_threshold, gold, predictions):
    """Счётчики по каждому фото. Фото без строки предсказания считается ошибкой."""
    records = []
    for photo_id, truth in gold.items():
        row = predictions.get(photo_id, {"error": "нет строки в файле предсказаний", "detections": [], "seconds": None})
        pred = prepare_boxes(row, score_threshold)
        record = {"photo_id": photo_id, "gt": len(truth), "error": pred is None,
                  "pred": 0 if pred is None else len(pred), "seconds": row.get("seconds")}
        for t in IOU_THRESHOLDS:
            tp = 0 if pred is None else matches(truth, pred, t)
            record[f"TP@{t}"] = tp
            record[f"FP@{t}"] = record["pred"] - tp
            record[f"FN@{t}"] = len(truth) - tp
        records.append(record)
    return records


def ratio(a, b):
    return a / b if b else None


def summarize(records):
    empty = [r for r in records if r["gt"] == 0]
    timed = [r["seconds"] for r in records if r["seconds"] is not None]
    result = {
        "images": len(records),
        "images_with_butterflies": len(records) - len(empty),
        "gt_boxes": sum(r["gt"] for r in records),
        "errors": sum(r["error"] for r in records),
        "errors_on_empty_images": sum(r["error"] for r in empty),
        "empty_images": len(empty),
        "false_positive_empty_images": sum(r["pred"] > 0 for r in empty),
        "false_positive_empty_boxes": sum(r["pred"] for r in empty),
        "seconds": sum(timed),
        "sec_per_image": ratio(sum(timed), len(timed)),
    }
    for t in IOU_THRESHOLDS:
        tp, fp, fn = (sum(r[f"{k}@{t}"] for r in records) for k in ("TP", "FP", "FN"))
        result.update({f"TP@{t}": tp, f"FP@{t}": fp, f"FN@{t}": fn,
                       f"precision@{t}": ratio(tp, tp + fp), f"recall@{t}": ratio(tp, tp + fn),
                       f"F1@{t}": ratio(2 * tp, 2 * tp + fp + fn)})
    return result


def evaluate(name, score_threshold, gold, predictions = None):
    predictions = predictions if predictions is not None else load_predictions(name)
    records = per_photo(name, score_threshold, gold, predictions)
    return {"model": name, "score_threshold": score_threshold, **summarize(records)}, records


def slices(records, meta):
    out = []
    for column in ("source_group", "hard_tag"):
        values = sorted({meta[r["photo_id"]][column] for r in records})
        for value in values:
            subset = [r for r in records if meta[r["photo_id"]][column] == value]
            out.append({"slice": column, "value": value or "(нет)", **summarize(subset)})
    return out


def write_csv(path, rows):
    columns = list(rows[0])
    for row in rows:
        columns += [c for c in row if c not in columns]
    with path.open("w", newline = "") as file:
        writer = csv.DictWriter(file, fieldnames = columns)
        writer.writeheader()
        writer.writerows(rows)


def main(argv = None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--qwen", default = QWEN, help = "имя файла предсказаний Qwen без .jsonl")
    parser.add_argument("--out-dir", default = str(PREDICTIONS))
    args = parser.parse_args(argv)
    out_dir = Path(args.out_dir)

    gold, meta = load_gold()

    sweep = []
    best = []
    for name in DETECTORS:
        predictions = load_predictions(name)
        runs = [evaluate(name, t, gold, predictions) for t in THRESHOLD_GRID]
        sweep += [summary for summary, _ in runs]
        best.append(max(runs, key = lambda run: run[0]["F1@0.5"] or 0))  # при равенстве - меньший порог
    best.append(evaluate(args.qwen, None, gold))
    best.sort(key = lambda run: run[0]["F1@0.5"] or 0, reverse = True)

    write_csv(out_dir / "thresholds.csv", sweep)
    write_csv(out_dir / "leaderboard.csv", [summary for summary, _ in best])
    write_csv(out_dir / "leaderboard_groups.csv",
              [{"model": s["model"], "score_threshold": s["score_threshold"], **part} for s, records in best for part in slices(records, meta)])

    for summary, _ in best:
        print(f"{summary['model']:22} thr={summary['score_threshold']}  F1@0.5={summary['F1@0.5']:.3f}  F1@0.75={summary['F1@0.75']:.3f}  "
              f"P={summary['precision@0.5']:.3f}  R={summary['recall@0.5']:.3f}  errors={summary['errors']}  "
              f"FP empty: {summary['false_positive_empty_images']} фото / {summary['false_positive_empty_boxes']} рамок")


if __name__ == "__main__":
    main()
