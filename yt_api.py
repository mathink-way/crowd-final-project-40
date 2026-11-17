"""Общий клиент API Яндекс Заданий и правила анонимизации для скриптов bbox/ и review/.

Токен: переменная окружения YANDEX_TASKS_TOKEN или строка YANDEX_TASKS_TOKEN=... в .env
в корне репозитория. Токен никуда не печатается.

Псевдонимы (как в bbox/admission.md):
  W01..W18  участники экзамена bbox 6863654 по времени первой отправки
  P01..     участники пилота 6863867, не сдававшие экзамен bbox, по времени первой отправки в пилоте
"""
import json
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
API = "https://tasks.yandex.ru/api/v1"
EXAM, PILOT, MAIN, RELABEL = "6863654", "6863867", "6863578", "6868447"
REVIEW, REVIEW_EXAM = "6867759", "6867758"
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
        r = S.get(API + path, params=params, timeout=120)
        if r.status_code < 500:
            break
        time.sleep(5 * (i + 1))
    if r.status_code >= 400:
        sys.exit(f"GET {path} {r.status_code} {r.text[:300]}")
    return r.json()


def paged(path, params):
    out, last = [], None
    while True:
        p = dict(params, limit=1000 if path in ("/assignments", "/tasks", "/user-skills") else 100, sort="id")
        if last:
            p["id_gt"] = last
        res = get(path, p)
        out += res["items"]
        if not res.get("has_more") or not res["items"]:
            return out
        last = res["items"][-1]["id"]


def call(method, path, body=None):
    """Изменяющий запрос. Вызывается только из явных режимов --create/--open."""
    r = S.request(method, API + path, data=None if body is None else json.dumps(body, ensure_ascii=False).encode(),
                  headers={"Content-Type": "application/json"}, timeout=120)
    print(method, path, r.status_code)
    if r.status_code >= 400:
        print(r.text[:3000])
        sys.exit(1)
    return r.json() if r.text else {}


def first_submit_order(asg):
    first = {}
    for a in asg:
        if a["status"] in ANSWERED:
            first[a["user_id"]] = min(first.get(a["user_id"], a["submitted"]), a["submitted"])
    return sorted(first, key=lambda u: (first[u], u))


def worker_aliases(exam_asg, pilot_asg):
    alias = {u: f"W{i:02d}" for i, u in enumerate(first_submit_order(exam_asg), 1)}
    alias.update({u: f"P{i:02d}" for i, u in enumerate([u for u in first_submit_order(pilot_asg) if u not in alias], 1)})
    return alias


def skill_holders(skill_id, min_value):
    return {s["user_id"] for s in paged("/user-skills", {"skill_id": skill_id})
            if float(s.get("exact_value", s.get("value", 0))) >= min_value}


def check_requester(owner):
    """owner: поле owner пула-образца. Токен должен принадлежать этому же заказчику."""
    req = get("/requester")
    ok = req["id"] == owner["id"] and owner["myself"]
    print("заказчик", req["public_name"], "совпадает с владельцем пула-образца:", ok, "| баланс", req["balance"])
    if not ok:
        sys.exit("заказчик не совпадает")
    return req
