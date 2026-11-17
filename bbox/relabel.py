"""Пул переразметки 6868447: 51 фото W16 и 18 фото W03 с контролем (см. admission.md).

Режимы:
  python bbox/relabel.py --data DIR                  dry-run: напечатать тело пула и расчёт стоимости
  python bbox/relabel.py --data DIR --create         создать пул и задачи (пул не открывается)
  python bbox/relabel.py --data DIR --open POOL_ID   открыть созданный пул

DIR — папка с выгрузками API (только GET), которые в репозиторий не кладутся,
потому что содержат настоящие id исполнителей:
  asg_6863654.json         задания экзамена (по ним строится анонимизация W01..W18)
  tasks_6863654.json       задачи экзамена (контрольные переразметки)
  tasks_6863578.json       задачи основного пула
  asg_6863578_after.json   задания основного пула после изменения 17.11
  w16_photos_after_p1.csv  51 фото W16, сданные 17.11 без контроля (photo_id, task_id, ...)

Токен: переменная окружения YANDEX_TASKS_TOKEN или строка YANDEX_TASKS_TOKEN=... в .env
в корне репозитория. Токен никуда не печатается.
"""
import csv
import json
import os
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
API = "https://tasks.yandex.ru/api/v1"
MAIN = "6863578"
PROJECT = "11746"
DATA = Path(sys.argv[sys.argv.index("--data") + 1]) if "--data" in sys.argv else Path(".")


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
    r = S.get(API + path, params=params, timeout=120)
    if r.status_code >= 400:
        sys.exit(f"GET {path} {r.status_code} {r.text[:500]}")
    return r.json()


def load(name):
    return json.load(open(DATA / name, encoding="utf-8"))


def anon_map():
    first = {}
    for a in load("asg_6863654.json"):
        if a["status"] in ("ACCEPTED", "SUBMITTED"):
            first[a["user_id"]] = min(first.get(a["user_id"], a["submitted"]), a["submitted"])
    return {f"W{i:02d}": u for i, u in enumerate(sorted(first, key=lambda u: (first[u], u)), 1)}


AN = anon_map()
W16, W03 = AN["W16"], AN["W03"]
EXCL = [W16, W03]
main_tasks = {t["id"]: t for t in load("tasks_6863578.json")}
w16_rows = list(csv.DictReader(open(DATA / "w16_photos_after_p1.csv", encoding="utf-8")))
assert len(w16_rows) == 51 and len({r["photo_id"] for r in w16_rows}) == 51
w03_ids = [t["id"] for a in load("asg_6863578_after.json") if a["status"] == "ACCEPTED" and a["user_id"] == W03
           for t in a["tasks"] if not main_tasks[t["id"]].get("known_solutions")]
assert len(w03_ids) == 18
real_ids = [r["task_id"] for r in w16_rows] + w03_ids
assert len(set(real_ids)) == 69
real = [{"input_values": main_tasks[i]["input_values"], "overlap": 1, "unavailable_for": EXCL} for i in real_ids]

# контрольные основного пула НЕ копируем (по ним внешний сервер ставит 21337); только фото экзамена
gold = []
ref = json.load(open(ROOT / "bbox" / "exam_reference.json", encoding="utf-8"))["photos"]
for t in load("tasks_6863654.json"):
    pid = str(t["input_values"]["photo_id"])
    r = ref[pid]
    if r.get("excluded"):
        continue
    gold.append({"input_values": {"image": t["input_values"]["image"], "photo_id": pid},
                 "known_solutions": [{"output_values": {"status": r["status"]}, "correctness_weight": 1.0}],
                 "infinite_overlap": True, "unavailable_for": EXCL})
real_pids = {t["input_values"]["photo_id"] for t in real}
assert len(gold) == 10 and not ({g["input_values"]["photo_id"] for g in gold} & real_pids)

main = get(f"/pools/{MAIN}")
pool = {
    "project_id": main["project_id"],
    "private_name": "Переразметка: 69 фото W16 и W03 (17.11)",
    "private_comment": "69 фото основного пула от двух исполнителей, массово ставивших 'нет бабочек' (W16: 51 фото 17.11 без контроля; W03: 18 фото до 17.11). Оба исключены через unavailable_for на всех задачах. 10 контрольных: фото экзамена со статусом из bbox/exam_reference.json (745052045 исключено), по одному на каждой странице. Контрольные основного пула не используются. Навыки не выставляются.",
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
                                   "private_comment": "переразметка: ошибки на контрольных"}}}]},
            {"collector_config": {"type": "ASSIGNMENT_SUBMIT_TIME", "parameters": {"history_size": 5, "fast_submit_threshold_seconds": 15}},
             "rules": [{"conditions": [{"key": "fast_submitted_count", "operator": "GTE", "value": 2}],
                        "action": {"type": "RESTRICTION_V2", "parameters": {"scope": "POOL", "duration_unit": "PERMANENT",
                                   "private_comment": "переразметка: слишком быстрые страницы"}}}]},
        ]},
}


def call(m, path, body=None):
    r = S.request(m, API + path, data=None if body is None else json.dumps(body, ensure_ascii=False).encode(),
                  headers={"Content-Type": "application/json"}, timeout=120)
    print(m, path, r.status_code)
    if r.status_code >= 400:
        print(r.text[:3000])
        sys.exit(1)
    return r.json() if r.text else {}


def check_requester(owner_id=None):
    req = get("/requester")
    ok = req["id"] == main["owner"]["id"] and main["owner"]["myself"] and (owner_id in (None, req["id"]))
    print("заказчик", req["public_name"], "совпадает с владельцем основного пула:", ok, "баланс", req["balance"])
    assert ok


if "--create" in sys.argv:
    check_requester()
    p = call("POST", "/pools", pool)
    pid = p["id"]
    print("POOL", pid, p["status"])
    open("relabel_pool_id.txt", "w").write(pid)
    tasks = [dict(t, pool_id=pid) for t in real + gold]
    res = call("POST", "/tasks?allow_defaults=true", tasks)
    print("tasks created:", len(res.get("items", {})), "errors:", res.get("validation_errors"))
elif "--open" in sys.argv:
    pid = sys.argv[sys.argv.index("--open") + 1]
    p = get(f"/pools/{pid}")
    check_requester(p["owner"]["id"])
    assert p["project_id"] == PROJECT
    call("POST", f"/pools/{pid}/open")
else:
    print(json.dumps(pool, ensure_ascii=False, indent=1))
    print("real", len(real), "gold", len(gold), "gold status",
          {s: sum(1 for g in gold if g["known_solutions"][0]["output_values"]["status"] == s) for s in ("present", "none")})
    print("excluded prefixes", W16[:6], W03[:6])
    pages = -(-len(real) // pool["mixer_config"]["real_tasks_count"])
    print(f"страниц {pages}, стоимость {pages} x {pool['reward_per_assignment']} x 1.4 = {pages * pool['reward_per_assignment'] * 1.4:.2f} руб")
