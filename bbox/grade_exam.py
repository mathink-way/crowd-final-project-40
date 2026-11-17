"""Проверка экзамена bbox (пул 6863654) по эталону.

Три команды:

  export     выгрузить ответы экзамена и навыки 21328/21335 через API (только GET)
             в bbox/exam_answers.json; id исполнителей заменяются на W01, W02, ...
             (порядок по времени первой отправки). Токен берётся из .env
             (YANDEX_TASKS_TOKEN) и никуда не печатается.
  consensus  построить эталон как консенсус ответов допущенных (21328 = 1)
             и показать спорные фото; --exclude помечает фото, исключённые
             из проверки (консенсус по ним хранится как original_reference).
  grade      сравнить ответы с эталоном при нескольких порогах, сравнить
             с исходной ручной проверкой, записать bbox/exam_results.csv.
             Навыки скрипт не выдаёт и не меняет.

Фото засчитывается, если ответ совпадает с эталоном так же, как в метрике условия:
максимальное паросочетание рамок с IoU >= 0.5, и при этом нет ни лишних (FP),
ни пропущенных (FN) рамок. Фото без бабочек засчитывается только при пустом ответе.

Примеры:
  python bbox/grade_exam.py export
  python bbox/grade_exam.py consensus --exclude "745052045:неоднозначное: моль, похожая на жука"
  python bbox/grade_exam.py grade --thresholds 1.0,0.8
"""
import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAM_POOL = "6863654"
ADMIT_SKILL = "21328"
TRAIN_SKILL = "21335"
IOU_THR = 0.5


# ---------- геометрия ----------

def iou(a, b):
    ax2, ay2 = a["left"] + a["width"], a["top"] + a["height"]
    bx2, by2 = b["left"] + b["width"], b["top"] + b["height"]
    iw = max(0.0, min(ax2, bx2) - max(a["left"], b["left"]))
    ih = max(0.0, min(ay2, by2) - max(a["top"], b["top"]))
    inter = iw * ih
    union = a["width"] * a["height"] + b["width"] * b["height"] - inter
    return inter / union if union > 0 else 0.0


def max_matching(ref, pred, thr=IOU_THR):
    """Максимальное паросочетание ref <-> pred по рёбрам IoU >= thr (алгоритм Куна).
    Возвращает список пар (i_ref, j_pred)."""
    adj = [[j for j, p in enumerate(pred) if iou(r, p) >= thr] for r in ref]
    match_pred = [-1] * len(pred)

    def try_kuhn(i, seen):
        for j in adj[i]:
            if j in seen:
                continue
            seen.add(j)
            if match_pred[j] == -1 or try_kuhn(match_pred[j], seen):
                match_pred[j] = i
                return True
        return False

    for i in range(len(ref)):
        try_kuhn(i, set())
    return [(i, j) for j, i in enumerate(match_pred) if i != -1]


def score_photo(ref_boxes, pred_boxes):
    tp = len(max_matching(ref_boxes, pred_boxes))
    return tp, len(pred_boxes) - tp, len(ref_boxes) - tp


# ---------- export ----------

def cmd_export(args):
    import requests

    token = None
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("YANDEX_TASKS_TOKEN"):
            token = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not token:
        sys.exit("нет YANDEX_TASKS_TOKEN в .env")
    s = requests.Session()
    s.headers.update({"Authorization": "OAuth " + token, "Accept": "application/json"})
    api = "https://tasks.yandex.ru/api/v1"

    def paged(path, params):
        out, last = [], None
        while True:
            p = dict(params, limit=1000, sort="id")
            if last:
                p["id_gt"] = last
            r = s.get(api + path, params=p, timeout=120)  # только GET
            r.raise_for_status()
            res = r.json()
            out += res["items"]
            if not res.get("has_more") or not res["items"]:
                return out
            last = res["items"][-1]["id"]

    asg = [a for a in paged("/assignments", {"pool_id": EXAM_POOL})
           if a["status"] in ("ACCEPTED", "SUBMITTED")]
    skills = {sk: {x["user_id"]: x for x in paged("/user-skills", {"skill_id": sk})}
              for sk in (ADMIT_SKILL, TRAIN_SKILL)}
    first = {}
    for a in asg:
        first[a["user_id"]] = min(first.get(a["user_id"], a["submitted"]), a["submitted"])
    anon = {u: f"W{i:02d}" for i, u in enumerate(sorted(first, key=lambda u: (first[u], u)), 1)}

    workers = {}
    for u, w in anon.items():
        adm, tr = skills[ADMIT_SKILL].get(u), skills[TRAIN_SKILL].get(u)
        workers[w] = {
            "skill_21328": adm["value"] if adm else None,
            "skill_21328_set": adm["modified"] if adm else None,
            "skill_21335": tr["value"] if tr else None,
            "skill_21335_set": tr["modified"] if tr else None,
        }
    answers = []
    for a in sorted(asg, key=lambda a: (anon[a["user_id"]], a["submitted"])):
        for t, sol in zip(a["tasks"], a["solutions"]):
            o = sol["output_values"]
            answers.append({
                "worker": anon[a["user_id"]],
                "photo_id": str(t["input_values"]["photo_id"]),
                "status": o.get("status"),
                "boxes": [{k: b[k] for k in ("left", "top", "width", "height")} for b in (o.get("boxes") or [])],
                "submitted": a["submitted"],
            })
    out = Path(args.out)
    out.write_text(json.dumps({"pool_id": EXAM_POOL, "workers": workers, "answers": answers},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(answers)} ответов, {len(workers)} исполнителей -> {out}")


# ---------- consensus ----------

def by_photo(answers, keep=None):
    res = {}
    for a in answers:
        if keep is None or a["worker"] in keep:
            res.setdefault(a["photo_id"], []).append(a)
    return res


def consensus_photo(ans, dispute_iou):
    """Консенсус ответов одного фото: модальное число рамок, затем медоид и
    покоординатная медиана сопоставленных рамок. Возвращает (эталон, отчёт)."""
    counts = [len(a["boxes"]) for a in ans]
    n = statistics.mode(counts)
    if n == 0:
        verdict = "все пустые" if set(counts) == {0} else "СПОР: число рамок"
        return {"status": "none", "boxes": []}, (len(ans), counts, None, verdict)
    same = [a for a in ans if len(a["boxes"]) == n]
    medoid = max(same, key=lambda a: sum(len(max_matching(a["boxes"], b["boxes"])) for b in same))
    boxes = []
    for i, mb in enumerate(medoid["boxes"]):
        group = [mb]
        for b in same:
            if b is medoid:
                continue
            pair = [j for k, j in max_matching(medoid["boxes"], b["boxes"]) if k == i]
            if pair:
                group.append(b["boxes"][pair[0]])
        x1 = statistics.median(g["left"] for g in group)
        y1 = statistics.median(g["top"] for g in group)
        x2 = statistics.median(g["left"] + g["width"] for g in group)
        y2 = statistics.median(g["top"] + g["height"] for g in group)
        boxes.append({"left": x1, "top": y1, "width": x2 - x1, "height": y2 - y1, "support": len(group)})
    min_iou = 1.0
    for a in ans:  # насколько каждый допущенный близок к консенсусу
        m = max_matching(boxes, a["boxes"])
        if len(m) != len(boxes) or len(a["boxes"]) != len(boxes):
            min_iou = 0.0
        elif m:
            min_iou = min(min_iou, min(iou(boxes[i], a["boxes"][j]) for i, j in m))
    dispute = []
    if len(set(counts)) > 1:
        dispute.append("число рамок")
    if any(b["support"] < len(ans) for b in boxes):
        dispute.append("не все рамки подтверждены")
    if min_iou < dispute_iou:
        dispute.append(f"min IoU {min_iou:.2f} < {dispute_iou}")
    verdict = "СПОР: " + ", ".join(dispute) if dispute else "ок"
    return {"status": "present", "boxes": boxes}, (len(ans), counts, round(min_iou, 2), verdict)


def cmd_consensus(args):
    data = json.loads(Path(args.answers).read_text(encoding="utf-8"))
    admitted = sorted(w for w, v in data["workers"].items() if v["skill_21328"] == 1)
    excluded = dict(e.split(":", 1) for e in args.exclude)
    photos = {}
    print(f"консенсус по {len(admitted)} допущенным ({', '.join(admitted)})")
    print("photo_id    ответов  рамок у каждого         min IoU к консенсусу  итог")
    for pid, ans in sorted(by_photo(data["answers"], set(admitted)).items()):
        ref, (k, counts, mi, verdict) = consensus_photo(ans, args.dispute_iou)
        if pid in excluded:
            # консенсус допущенных сохраняем: именно по нему шла исходная ручная проверка
            photos[pid] = {"excluded": True, "reason": excluded[pid], "original_reference": ref}
            verdict = "ИСКЛЮЧЕНО: " + excluded[pid]
        else:
            photos[pid] = ref
        print(f"{pid:<11} {k:<8} {str(counts):<24} {str(mi):<21} {verdict}")
    out = Path(args.out)
    out.write_text(json.dumps({
        "source": "consensus of admitted workers (skill 21328 = 1)",
        "admitted_workers": admitted,
        "method": "modal box count; medoid answer; coordinate-wise median of boxes matched to medoid at IoU >= 0.5",
        "coordinates": "normalized 0..1, left/top/width/height",
        "iou_threshold": IOU_THR,
        "photos": photos,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"-> {out}")


# ---------- grade ----------

def grade_worker(mine, ref, use_original):
    ok, n, errors = 0, 0, []
    for a in mine:
        r = ref.get(a["photo_id"])
        if r is None:
            sys.exit(f"нет эталона для фото {a['photo_id']}")
        if r.get("excluded"):
            if not use_original:
                continue
            r = r["original_reference"]
        n += 1
        tp, fp, fn = score_photo(r["boxes"], a["boxes"])
        if fp == 0 and fn == 0:
            ok += 1
        else:
            errors.append(f"{a['photo_id']}(FP{fp},FN{fn})")
    return n, ok, errors


def cmd_grade(args):
    data = json.loads(Path(args.answers).read_text(encoding="utf-8"))
    ref = json.loads(Path(args.reference).read_text(encoding="utf-8"))["photos"]
    thresholds = [float(x) for x in args.thresholds.split(",")]
    tag = {t: f"{round(t * 100)}" for t in thresholds}
    rows = []
    for w, info in sorted(data["workers"].items()):
        mine = [a for a in data["answers"] if a["worker"] == w]
        n, ok, errors = grade_worker(mine, ref, use_original=False)
        on, ook, _ = grade_worker(mine, ref, use_original=True)
        rate, orate = (ok / n if n else 0.0), (ook / on if on else 0.0)
        manual = info["skill_21328"] == 1
        row = {
            "worker": w,
            "photos_seen": len(mine),
            "photos_graded": n,
            "photos_correct": ok,
            "correct_rate": round(rate, 3),
            "errors": " ".join(errors),
        }
        for t in thresholds:
            row[f"pass_{tag[t]}"] = rate >= t
        row.update({
            "original_photos": on,
            "original_correct": ook,
            "original_rate": round(orate, 3),
            "original_pass_100": orate >= 1.0,
            "manual_decision": "допущен (21328 = 1)" if manual else "не допущен",
            "skill_21328_set": info["skill_21328_set"] or "",
            "skill_21335": info["skill_21335"] if info["skill_21335"] is not None else "",
        })
        for t in thresholds:
            new = rate >= t
            row[f"change_{tag[t]}"] = ("без изменений" if new == manual
                                       else "был бы допущен" if new else "был бы не допущен")
        rows.append(row)

    print("исходная проверка = консенсус допущенных по всем фото, включая исключённые; "
          "новая = без исключённых фото")
    head = "worker  фото  оцен  верно  доля   " + "  ".join(f"п{tag[t]}" for t in thresholds) + \
           "  исх.доля  вручную     ошибки"
    print(head)
    for r in rows:
        flags = "  ".join(f"{'да' if r[f'pass_{tag[t]}'] else 'нет':<4}" for t in thresholds)
        print(f"{r['worker']:<7} {r['photos_seen']:<5} {r['photos_graded']:<5} {r['photos_correct']:<6} "
              f"{r['correct_rate']:<6} {flags}  {r['original_rate']:<9} "
              f"{'допущен' if r['manual_decision'].startswith('допущен') else 'нет':<11} {r['errors']}")
    repro = [r["worker"] for r in rows if r["original_pass_100"] != r["manual_decision"].startswith("допущен")]
    print("исходный эталон + порог 100% расходится с ручным решением у:", ", ".join(repro) or "никого")
    for t in thresholds:
        ch = [f"{r['worker']} ({r[f'change_{tag[t]}']})" for r in rows if r[f"change_{tag[t]}"] != "без изменений"]
        print(f"порог {tag[t]}%: изменения допуска:", ", ".join(ch) or "нет")
    out = Path(args.out)
    with out.open("w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)
    print(f"-> {out}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--out", default=str(ROOT / "bbox/exam_answers.json"))
    c = sub.add_parser("consensus")
    c.add_argument("--answers", default=str(ROOT / "bbox/exam_answers.json"))
    c.add_argument("--out", default=str(ROOT / "bbox/exam_reference.json"))
    c.add_argument("--dispute-iou", type=float, default=0.7,
                   help="фото спорное, если чей-то ответ допущенного ближе к консенсусу хуже этого IoU")
    c.add_argument("--exclude", action="append", default=[], metavar="PHOTO_ID:ПРИЧИНА",
                   help="исключить фото из проверки (можно несколько раз)")
    g = sub.add_parser("grade")
    g.add_argument("--answers", default=str(ROOT / "bbox/exam_answers.json"))
    g.add_argument("--reference", default=str(ROOT / "bbox/exam_reference.json"))
    g.add_argument("--thresholds", default="1.0,0.8", help="пороги доли верных фото через запятую")
    g.add_argument("--out", default=str(ROOT / "bbox/exam_results.csv"))
    args = ap.parse_args()
    {"export": cmd_export, "consensus": cmd_consensus, "grade": cmd_grade}[args.cmd](args)


if __name__ == "__main__":
    main()
