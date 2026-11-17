"""Выгрузка исходных ответов в анонимизированном виде (только GET).

  python bbox/export_raw.py

Пишет:
  bbox/raw/bbox_6863578.csv      основной пул bbox
  bbox/raw/bbox_6863867.csv      пилот bbox
  bbox/raw/bbox_6868447.csv      переразметка W16/W03
  review/raw/review_6867759.csv  основной review
  review/raw/review_6867758.csv  экзамен review
  bbox/raw/bbox_6868999.csv      переразметка rework (36 фото)
  review/raw/review_6868998.csv  второй review (133 фото)
Пул без ответов пропускается. --out-root DIR пишет файлы в DIR/bbox/raw и DIR/review/raw.

Одна строка = один ответ на одну задачу страницы. Выгружаются страницы с ответами
(ACCEPTED/SUBMITTED/REJECTED); истёкшие и пропущенные страницы ответов не имеют.

Анонимизация (настоящие id исполнителей и страниц в файлы не попадают, таблица соответствия не сохраняется):
  W01..W18  участники экзамена bbox 6863654 по времени первой отправки (как в grade_exam.py и admission.md)
  P01..     участники пилота 6863867, не сдававшие экзамен bbox, по времени первой отправки в пилоте
  R1..R6    ревьюеры основного review 6867759, по возрастанию user_id (как в w03_review_verdicts.csv)
  R7..      остальные участники экзамена review 6867758, затем новые ревьюеры 6868998, по времени первой отправки
  ext       авторы рамок контрольных review: страницы не из наших пулов bbox
Номер страницы: <pool_id>-<NNN>, по времени создания страницы в пуле (считаются все страницы, включая истёкшие).
В review колонка bbox_assignment ссылается на тот же номер страницы bbox, что и в bbox/raw.

Токен: переменная окружения YANDEX_TASKS_TOKEN или .env в корне репозитория. Токен не печатается.
"""
import csv
import json
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
API = "https://tasks.yandex.ru/api/v1"
EXAM, PILOT, MAIN, RELABEL = "6863654", "6863867", "6863578", "6868447"
REVIEW, REVIEW_EXAM = "6867759", "6867758"
REVIEW2, REWORK = "6868998", "6868999"
BBOX_POOLS = (MAIN, PILOT, RELABEL, REWORK)
REVIEW_POOLS = (REVIEW, REVIEW_EXAM, REVIEW2)
OUT = Path(sys.argv[sys.argv.index("--out-root") + 1]).resolve() if "--out-root" in sys.argv else None
ANSWERED = ("ACCEPTED", "SUBMITTED", "REJECTED")


def load_token():
    tok = os.environ.get("YANDEX_TASKS_TOKEN")
    env = ROOT / ".env"
    if not tok and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("YANDEX_TASKS_TOKEN"):
                tok = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not tok:
        sys.exit("нет YANDEX_TASKS_TOKEN (ни в окружении, ни в .env)")
    return tok


S = requests.Session()
S.headers.update({"Authorization": "OAuth " + load_token(), "Accept": "application/json"})


def get(path, params=None):
    for i in range(5):
        r = S.get(API + path, params=params, timeout=120)  # только GET
        if r.status_code < 500:
            break
        time.sleep(5 * (i + 1))
    if r.status_code >= 400:
        sys.exit(f"GET {path} {r.status_code} {r.text[:300]}")
    return r.json()


def paged(path, params):
    out, last = [], None
    while True:
        p = dict(params, limit=1000, sort="id")
        if last:
            p["id_gt"] = last
        res = get(path, p)
        out += res["items"]
        if not res.get("has_more") or not res["items"]:
            return out
        last = res["items"][-1]["id"]


def first_submit_order(asg):
    first = {}
    for a in asg:
        if a["status"] in ANSWERED:
            first[a["user_id"]] = min(first.get(a["user_id"], a["submitted"]), a["submitted"])
    return sorted(first, key=lambda u: (first[u], u))


def seconds(a):
    from datetime import datetime as dt
    return round((dt.fromisoformat(a["submitted"]) - dt.fromisoformat(a["created"])).total_seconds(), 1)


def boxes_json(boxes):
    return json.dumps([{k: round(b[k], 6) for k in ("left", "top", "width", "height")} for b in (boxes or [])])


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"{path}: {len(rows)} строк")


pools = [EXAM, *BBOX_POOLS, *REVIEW_POOLS]
ASG = {p: paged("/assignments", {"pool_id": p}) for p in pools}
TASKS = {p: {t["id"]: t for t in paged("/tasks", {"pool_id": p})} for p in pools}
for p in pools:  # API изредка отдаёт неполные записи: лучше упасть, чем записать дыру
    for a in ASG[p]:
        if a["status"] in ANSWERED:
            ok = (a.get("tasks") and a.get("solutions") and len(a["tasks"]) == len(a["solutions"])
                  and all(t and t.get("id") in TASKS[p] for t in a["tasks"]))
            if not ok:
                sys.exit(f"неполная страница в пуле {p}, перезапустите выгрузку")

# --- анонимизация исполнителей ---
alias = {u: f"W{i:02d}" for i, u in enumerate(first_submit_order(ASG[EXAM]), 1)}
pilot_new = [u for u in first_submit_order(ASG[PILOT]) if u not in alias]
alias.update({u: f"P{i:02d}" for i, u in enumerate(pilot_new, 1)})
reviewers = sorted({a["user_id"] for a in ASG[REVIEW] if a["status"] in ANSWERED})
ralias = {u: f"R{i}" for i, u in enumerate(reviewers, 1)}
for u in first_submit_order(ASG[REVIEW_EXAM]) + first_submit_order(ASG[REVIEW2]):
    if u not in ralias:
        ralias[u] = f"R{len(ralias) + 1}"

# --- анонимизация страниц ---
page = {}
for p in pools:
    for i, a in enumerate(sorted(ASG[p], key=lambda a: (a["created"], a["id"])), 1):
        page[a["id"]] = f"{p}-{i:03d}"


def bbox_rows(pool):
    rows = []
    for a in sorted(ASG[pool], key=lambda a: (a["created"], a["id"])):
        if a["status"] not in ANSWERED:
            continue
        if a["user_id"] not in alias:
            sys.exit(f"исполнитель без псевдонима в пуле {pool}")
        for t, s in zip(a["tasks"], a["solutions"]):
            ks = TASKS[pool][t["id"]].get("known_solutions")
            o = s["output_values"]
            rows.append({
                "pool_id": pool, "assignment": page[a["id"]], "assignment_status": a["status"],
                "worker": alias[a["user_id"]], "created": a["created"], "submitted": a["submitted"],
                "page_seconds": seconds(a), "photo_id": str(t["input_values"]["photo_id"]),
                "is_gold": int(bool(ks)), "gold_status": ks[0]["output_values"].get("status", "") if ks else "",
                "status": o.get("status"), "n_boxes": len(o.get("boxes") or []), "boxes": boxes_json(o.get("boxes")),
            })
    return rows


def review_rows(pool):
    rows = []
    for a in sorted(ASG[pool], key=lambda a: (a["created"], a["id"])):
        if a["status"] not in ANSWERED:
            continue
        for t, s in zip(a["tasks"], a["solutions"]):
            ks = TASKS[pool][t["id"]].get("known_solutions")
            iv, o = t["input_values"], s["output_values"]
            own = iv["bbox_assignment_id"] in page and page[iv["bbox_assignment_id"]].split("-")[0] in (EXAM, *BBOX_POOLS)
            rows.append({
                "pool_id": pool, "assignment": page[a["id"]], "assignment_status": a["status"],
                "reviewer": ralias[a["user_id"]], "reviewer_bbox_alias": alias.get(a["user_id"], ""),
                "created": a["created"], "submitted": a["submitted"], "page_seconds": seconds(a),
                "photo_id": str(iv["photo_id"]),
                "is_gold": int(bool(ks)), "gold_verdict": ks[0]["output_values"].get("verdict", "") if ks else "",
                "bbox_author": alias.get(iv["bbox_worker_id"], "?") if own else "ext",
                "bbox_assignment": page[iv["bbox_assignment_id"]] if own else "ext",
                "bbox_status": iv["bbox_status"], "bbox_n_boxes": len(iv.get("boxes") or []), "bbox_boxes": boxes_json(iv.get("boxes")),
                "verdict": o.get("verdict"),
                "err_missed": int(bool(o.get("err_missed"))), "err_extra": int(bool(o.get("err_extra"))),
                "err_border": int(bool(o.get("err_border"))),
            })
    return rows


base_dir = OUT or ROOT
for pool in BBOX_POOLS:
    rows = bbox_rows(pool)
    if rows:
        write(base_dir / "bbox" / "raw" / f"bbox_{pool}.csv", rows)
for pool in REVIEW_POOLS:
    rows = review_rows(pool)
    if rows:
        write(base_dir / "review" / "raw" / f"review_{pool}.csv", rows)
