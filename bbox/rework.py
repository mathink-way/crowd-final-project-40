"""Пул переразметки (проект 11746) для фото с решением rework в review/decisions.csv.

Устроен как 6868447: цена, инструкция, фильтр (21328 >= 1 и 21335 >= 1), требование по обучению
и 600 с на страницу из основного пула 6863578; 3 фото + 1 контрольное на каждой странице;
10 контрольных: фото экзамена 6863654 со статусом из bbox/exam_reference.json (745052045 исключено);
бан в пуле за ошибки на контрольных (< 75% на последних 5 при минимуме 2) и за 2 из 5 страниц быстрее 15 с.
В каждой задаче unavailable_for = исходный автор фото; --exclude W16,W03 дополнительно закрывает
пул целиком для перечисленных исполнителей (как в 6868447).

  python bbox/rework.py [--exclude W16,W03]                    dry-run: состав, настройки, стоимость
  python bbox/rework.py [--exclude W16,W03] --create           создать пул и задачи, проверить (не открывать)
  python bbox/rework.py --open POOL_ID                         открыть и проверить статус
"""
import argparse
import collections
import copy
import csv
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yt_api import EXAM, MAIN, PILOT, ROOT, call, check_requester, get, paged, worker_aliases  # noqa: E402

PROJECT = "11746"
COMMISSION = 1.4

ap = argparse.ArgumentParser()
ap.add_argument("--exclude", default="", help="псевдонимы через запятую, закрыть для них весь пул")
ap.add_argument("--create", action="store_true")
ap.add_argument("--open", metavar="POOL_ID")
args = ap.parse_args()

main = get(f"/pools/{MAIN}")
if args.open:
    p = get(f"/pools/{args.open}")
    assert p["project_id"] == PROJECT and p["owner"]["id"] == main["owner"]["id"]
    check_requester(main["owner"])
    call("POST", f"/pools/{args.open}/open")
    for _ in range(20):
        time.sleep(3)
        p = get(f"/pools/{args.open}")
        if p["status"] == "OPEN":
            break
    print("pool", args.open, "status", p["status"])
    sys.exit(0 if p["status"] == "OPEN" else 1)

asg = {p: paged("/assignments", {"pool_id": p}) for p in (EXAM, PILOT, MAIN)}
alias = worker_aliases(asg[EXAM], asg[PILOT])
by_alias = {v: k for k, v in alias.items()}
main_tasks = {t["id"]: t for t in paged("/tasks", {"pool_id": MAIN})}

author = {}                                   # photo_id -> (user_id, task)
for a in asg[MAIN]:
    if a["status"] == "ACCEPTED":
        for t in a["tasks"]:
            mt = main_tasks[t["id"]]
            if not mt.get("known_solutions"):
                author[str(mt["input_values"]["photo_id"])] = (a["user_id"], mt)

rework = [r for r in csv.DictReader(open(ROOT / "review" / "decisions.csv", encoding="utf-8")) if r["decision"] == "rework"]
excl_all = [by_alias[w] for w in args.exclude.split(",") if w]
real = []
for r in rework:
    uid, mt = author[r["photo_id"]]
    assert alias[uid] == r["bbox_author"], r["photo_id"]
    real.append({"input_values": mt["input_values"], "overlap": 1, "unavailable_for": sorted({uid, *excl_all})})

ref = json.load(open(ROOT / "bbox" / "exam_reference.json", encoding="utf-8"))["photos"]
gold = []
for t in paged("/tasks", {"pool_id": EXAM}):
    pid = str(t["input_values"]["photo_id"])
    if ref[pid].get("excluded"):
        continue
    gold.append({"input_values": {"image": t["input_values"]["image"], "photo_id": pid},
                 "known_solutions": [{"output_values": {"status": ref[pid]["status"]}, "correctness_weight": 1.0}],
                 "infinite_overlap": True, "unavailable_for": excl_all})
pids = {str(t["input_values"]["photo_id"]) for t in real}
assert len(real) == len(pids) == len(rework) and len(gold) == 10 and not pids & {g["input_values"]["photo_id"] for g in gold}

pool = {
    "project_id": main["project_id"],
    "private_name": f"Переразметка rework: {len(real)} фото после review 6867759",
    "private_comment": f"{len(real)} фото с решением rework (2+ вердикта error из 3) в review/decisions.csv. "
                       "unavailable_for = исходный автор" + (f"; весь пул закрыт для {args.exclude}" if excl_all else "") +
                       ". 10 контрольных: фото экзамена со статусом из bbox/exam_reference.json (745052045 исключено), "
                       "по одному на каждой странице. Навыки не выставляются.",
    "may_contain_adult_content": main["may_contain_adult_content"],
    "will_expire": main["will_expire"],
    "reward_per_assignment": main["reward_per_assignment"],
    "assignment_max_duration_seconds": main["assignment_max_duration_seconds"],
    "auto_accept_solutions": main["auto_accept_solutions"],
    "auto_accept_period_day": main["auto_accept_period_day"],
    "assignments_issuing_config": main["assignments_issuing_config"],
    "filter": main["filter"],
    "defaults": {"default_overlap_for_new_task_suites": 1, "default_overlap_for_new_tasks": 1},
    "mixer_config": dict(main["mixer_config"], min_golden_tasks_count=1),
    "priority": main["priority"],
    "quality_control": {
        "training_requirement": main["quality_control"]["training_requirement"],
        "configs": [
            {"collector_config": {"type": "GOLDEN_SET", "parameters": {"history_size": 5}},
             "rules": [{"conditions": [{"key": "golden_set_answers_count", "operator": "GTE", "value": 2},
                                       {"key": "golden_set_correct_answers_rate", "operator": "LT", "value": 75}],
                        "action": {"type": "RESTRICTION_V2", "parameters": {"scope": "POOL", "duration_unit": "PERMANENT",
                                   "private_comment": "переразметка rework: ошибки на контрольных"}}}]},
            {"collector_config": {"type": "ASSIGNMENT_SUBMIT_TIME", "parameters": {"history_size": 5, "fast_submit_threshold_seconds": 15}},
             "rules": [{"conditions": [{"key": "fast_submitted_count", "operator": "GTE", "value": 2}],
                        "action": {"type": "RESTRICTION_V2", "parameters": {"scope": "POOL", "duration_unit": "PERMANENT",
                                   "private_comment": "переразметка rework: слишком быстрые страницы"}}}]},
        ]},
}
pages = math.ceil(len(real) / pool["mixer_config"]["real_tasks_count"])
print("фото:", len(real), "по авторам:", dict(collections.Counter(r["bbox_author"] for r in rework)),
      "| группы:", dict(collections.Counter(r["bbox_status"] for r in rework)))
print("контрольных:", len(gold), dict(collections.Counter(g["known_solutions"][0]["output_values"]["status"] for g in gold)),
      "| пул закрыт целиком для:", args.exclude or "никого")
print(f"страниц {pages}, лимит {len(gold)} страниц на исполнителя; стоимость {pages} x {pool['reward_per_assignment']} x {COMMISSION}"
      f" = {pages * pool['reward_per_assignment'] * COMMISSION:.2f} ₽")

if not args.create:
    print(json.dumps({k: pool[k] for k in ("filter", "mixer_config", "quality_control")}, ensure_ascii=False))
    print("dry-run: ничего не создано (--create)")
    sys.exit(0)

check_requester(main["owner"])
p = call("POST", "/pools", copy.deepcopy(pool))
pid = p["id"]
print("POOL", pid, p["status"])
Path(__file__).with_name("rework_pool_id.txt").write_text(pid + "\n")
res = call("POST", "/tasks?allow_defaults=true", [dict(t, pool_id=pid) for t in real + gold])
print("tasks created:", len(res.get("items", {})), "errors:", res.get("validation_errors"))
got = paged("/tasks", {"pool_id": pid})
ok = len(got) == len(real) + len(gold) and sum(1 for t in got if t.get("known_solutions")) == len(gold)
by = {str(t["input_values"]["photo_id"]): t for t in got if not t.get("known_solutions")}
ok = ok and all(sorted(by[str(t["input_values"]["photo_id"])]["unavailable_for"]) == t["unavailable_for"] for t in real)
print("проверка:", "OK" if ok else "РАСХОЖДЕНИЕ", "| статус", get(f"/pools/{pid}")["status"])
sys.exit(0 if ok else 1)
