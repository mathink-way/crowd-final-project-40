"""Второй review-пул (проект 11840) для фото, которые не прошли review 6867759.

Состав:
  44  ответа W07/W08 из основного пула 6863578, сданные 17.11 после снятия контроля
  69  ответов переразметки 6868447 (W07/W08/W09/W14 вместо W16/W03)
   2  фото пилота 6863867, бывшие там контрольными: 9228775 -> ответ W06;
      758234691 -> ответ допущенного (21328 >= 1), если есть, иначе W02
  18  обычных фото пилота: ответ допущенного исполнителя (21328 >= 1); если допущенных
      несколько, более ранний. Если на фото допущенного ответа нет, действует --pilot-fallback:
        stop      (по умолчанию) остановиться и показать такие фото
        earliest  взять самый ранний принятый ответ
        skip      не включать фото в пул

Настройки из 6867759: перекрытие 3, 9 обычных + 1 контрольное на странице, те же 23 контрольных,
фильтр 21504 >= 80, правила контроля, 600 с на страницу, цена 0,9 ₽.
В каждой задаче unavailable_for = автор проверяемой разметки (в контрольных: автор их исходной разметки).

  python review/review2_pool.py [--pilot-fallback MODE]                 dry-run, ничего не создаёт
  python review/review2_pool.py [--pilot-fallback MODE] --create        создать пул и задачи, проверить (не открывать)
  python review/review2_pool.py --open POOL_ID                          открыть и проверить статус
"""
import argparse
import collections
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yt_api import (EXAM, MAIN, PILOT, RELABEL, REVIEW, call, check_requester, get, paged,  # noqa: E402
                    skill_holders, worker_aliases)

PROJECT = "11840"
COMMISSION = 1.4
P1_TIME = "2026-11-17T10:04"     # изменение min_golden_tasks_count в 6863578
ADMIT_SKILL = "21328"

ap = argparse.ArgumentParser()
ap.add_argument("--pilot-fallback", choices=("stop", "earliest", "skip"), default="stop")
ap.add_argument("--create", action="store_true")
ap.add_argument("--open", metavar="POOL_ID")
args = ap.parse_args()

base = get(f"/pools/{REVIEW}")
if args.open:
    p = get(f"/pools/{args.open}")
    assert p["project_id"] == PROJECT and p["owner"]["id"] == base["owner"]["id"]
    check_requester(base["owner"])
    call("POST", f"/pools/{args.open}/open")
    for _ in range(20):
        time.sleep(3)
        p = get(f"/pools/{args.open}")
        if p["status"] == "OPEN":
            break
    print("pool", args.open, "status", p["status"])
    sys.exit(0 if p["status"] == "OPEN" else 1)

ASG = {p: paged("/assignments", {"pool_id": p}) for p in (EXAM, PILOT, MAIN, RELABEL)}
TASKS = {p: {t["id"]: t for t in paged("/tasks", {"pool_id": p})} for p in (PILOT, MAIN, RELABEL, REVIEW)}
alias = worker_aliases(ASG[EXAM], ASG[PILOT])
admitted = skill_holders(ADMIT_SKILL, 1)


def answers(pool):
    for a in sorted(ASG[pool], key=lambda a: (a.get("submitted") or "", a["id"])):
        if a["status"] == "ACCEPTED":
            for t, s in zip(a["tasks"], a["solutions"]):
                yield TASKS[pool][t["id"]], a, s["output_values"]


def review_task(task, a, o):
    return {
        "input_values": {
            "image": task["input_values"]["image"], "photo_id": str(task["input_values"]["photo_id"]),
            "boxes": o.get("boxes") or [], "bbox_status": o["status"],
            "bbox_assignment_id": a["id"], "bbox_worker_id": a["user_id"],
        },
        "overlap": 3, "unavailable_for": [a["user_id"]],
    }


real, src = [], {}


def add(kind, task, a, o):
    t = review_task(task, a, o)
    real.append(t)
    src[t["input_values"]["photo_id"]] = kind


for task, a, o in answers(MAIN):
    if not task.get("known_solutions") and a["submitted"] >= P1_TIME and alias[a["user_id"]] in ("W07", "W08"):
        add("main 17.11", task, a, o)
for task, a, o in answers(RELABEL):
    if not task.get("known_solutions"):
        add("relabel", task, a, o)

pilot = collections.defaultdict(list)          # photo_id -> [(task, a, o)] по времени отправки
for x in answers(PILOT):
    pilot[str(x[0]["input_values"]["photo_id"])].append(x)
pilot_choice, no_admitted = {}, []
for pid, xs in sorted(pilot.items()):
    is_gold = bool(xs[0][0].get("known_solutions"))
    adm = [x for x in xs if x[1]["user_id"] in admitted]
    if pid == "9228775":
        pick = next(x for x in xs if alias[x[1]["user_id"]] == "W06")
    elif pid == "758234691":
        pick = adm[0] if adm else next(x for x in xs if alias[x[1]["user_id"]] == "W02")
    elif is_gold:
        continue
    elif adm:
        pick = adm[0]
    else:
        no_admitted.append(pid)
        if args.pilot_fallback == "earliest":
            pick = xs[0]
        else:
            continue
    pilot_choice[pid] = alias[pick[1]["user_id"]] + ("" if pick[1]["user_id"] in admitted else " (не допущен)")
    add("pilot gold" if is_gold else "pilot", *pick)

if no_admitted and args.pilot_fallback == "stop":
    print(f"{len(no_admitted)} обычных фото пилота без ответа допущенного исполнителя:")
    for pid in no_admitted:
        print("  ", pid, [alias[x[1]["user_id"]] for x in pilot[pid]])
    sys.exit("укажите --pilot-fallback earliest|skip")

review_gold = sorted((t for t in TASKS[REVIEW].values() if t.get("known_solutions")), key=lambda t: t["id"])
gold = [{"input_values": t["input_values"], "known_solutions": t["known_solutions"], "infinite_overlap": True,
         "unavailable_for": [t["input_values"]["bbox_worker_id"]]} for t in review_gold]

# --- проверки состава ---
pids = [t["input_values"]["photo_id"] for t in real]
n_pilot = 18 - (len(no_admitted) if args.pilot_fallback == "skip" else 0)
expect = {"main 17.11": 44, "relabel": 69, "pilot gold": 2, "pilot": n_pilot}
assert collections.Counter(src.values()) == expect, collections.Counter(src.values())
assert len(pids) == len(set(pids)) == sum(expect.values())
reviewed_before = {t["input_values"]["photo_id"] for t in TASKS[REVIEW].values() if not t.get("known_solutions")}
relabel_pids = {p for p, k in src.items() if k == "relabel"}
assert set(pids) & reviewed_before <= relabel_pids        # повторно только фото W03 с новым ответом
assert not set(pids) & {t["input_values"]["photo_id"] for t in gold}
assert len(gold) == 23 and all(t["unavailable_for"] == [t["input_values"]["bbox_worker_id"]] for t in real + gold)

qc = json.loads(json.dumps(base["quality_control"]))
for c in qc["configs"]:
    c["collector_config"].pop("uuid", None)
pool = {
    "project_id": base["project_id"],
    "private_name": f"Review 2: {len(real)} фото (W07/W08 17.11, переразметка, пилот)",
    "private_comment": f"Фото, не прошедшие review 6867759: 44 ответа W07/W08 от 17.11, 69 ответов переразметки 6868447, "
                       f"{len(real) - 113} фото пилота 6863867. Настройки, цена и 23 контрольных из 6867759. "
                       f"unavailable_for = автор разметки в каждой задаче.",
    "may_contain_adult_content": base["may_contain_adult_content"],
    "will_expire": base["will_expire"],
    "reward_per_assignment": base["reward_per_assignment"],
    "assignment_max_duration_seconds": base["assignment_max_duration_seconds"],
    "auto_accept_solutions": base["auto_accept_solutions"],
    "auto_accept_period_day": base["auto_accept_period_day"],
    "assignments_issuing_config": base["assignments_issuing_config"],
    "filter": base["filter"],
    "quality_control": qc,
    "mixer_config": base["mixer_config"],
    "defaults": base["defaults"],
    "priority": base["priority"],
}
k = base["mixer_config"]["real_tasks_count"]
pages = math.ceil(len(real) * 3 / k)

print("состав:", dict(collections.Counter(src.values())), "итого", len(real), "фото +", len(gold), "контрольных")
print("ответы пилота:", pilot_choice)
print("авторы проверяемой разметки:", dict(collections.Counter(alias[t["unavailable_for"][0]] for t in real)))
print(f"страниц около {pages} ({len(real) * 3} проверок / {k}); стоимость {pages} x {base['reward_per_assignment']} x {COMMISSION}"
      f" = {pages * base['reward_per_assignment'] * COMMISSION:.2f} ₽")

if not args.create:
    reviewers = skill_holders(base["filter"]["and"][0]["key"], base["filter"]["and"][0]["value"])
    print(f"с навыком 21504 >= 80: {len(reviewers)}; из них авторы: "
          f"{sorted(alias.get(u, '?') for u in reviewers & {t['unavailable_for'][0] for t in real})}")
    print("ограничений в проекте 11840:", len(paged("/user-restrictions", {"project_id": PROJECT})))
    print(json.dumps({k_: pool[k_] for k_ in ("reward_per_assignment", "filter", "mixer_config", "defaults")}, ensure_ascii=False))
    print("dry-run: ничего не создано (--create)")
    sys.exit(0)

# --- создание и проверка ---
req = check_requester(base["owner"])
p = call("POST", "/pools", pool)
pid = p["id"]
print("POOL", pid, p["status"])
Path(__file__).with_name("review2_pool_id.txt").write_text(pid + "\n")
res = call("POST", "/tasks?allow_defaults=true", [dict(t, pool_id=pid) for t in real + gold])
print("tasks created:", len(res.get("items", {})), "errors:", res.get("validation_errors"))
got = paged("/tasks", {"pool_id": pid})
gp = get(f"/pools/{pid}")
by_photo = {t["input_values"]["photo_id"]: t for t in got if not t.get("known_solutions")}
problems = []
if len(got) != len(real) + len(gold):
    problems.append(f"задач {len(got)} вместо {len(real) + len(gold)}")
if sum(1 for t in got if t.get("known_solutions")) != len(gold):
    problems.append("число контрольных не совпадает")
for t in real:
    g = by_photo.get(t["input_values"]["photo_id"])
    if not g or g["unavailable_for"] != t["unavailable_for"] or g["overlap"] != 3 or g["input_values"]["boxes"] != t["input_values"]["boxes"]:
        problems.append("задача не совпадает: " + t["input_values"]["photo_id"])
for key in ("reward_per_assignment", "filter", "mixer_config", "assignment_max_duration_seconds"):
    if gp[key] != pool[key]:
        problems.append(f"настройка {key} не совпадает")
if len(gp["quality_control"]["configs"]) != len(qc["configs"]):
    problems.append("правила контроля не совпадают")
print("проверка:", "OK" if not problems else problems, "| статус", gp["status"])
sys.exit(1 if problems else 0)
