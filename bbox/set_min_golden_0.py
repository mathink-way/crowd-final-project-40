"""Изменение 17.11: min_golden_tasks_count 1 -> 0 в основном пуле 6863578 (см. admission.md).

Без флагов скрипт ничего не меняет: только GET и печать текущего mixer_config.
С --apply: проверить, что токен принадлежит владельцу пула, сохранить настройки
до и после (pool_main_before.json / pool_main_after.json в текущей папке),
закрыть пул для изменения (если открыт), PUT с новым значением, открыть обратно.

Токен: переменная окружения YANDEX_TASKS_TOKEN или строка YANDEX_TASKS_TOKEN=... в .env
в корне репозитория. Токен никуда не печатается.

  python bbox/set_min_golden_0.py            # dry-run
  python bbox/set_min_golden_0.py --apply    # выполнено 17.11 в 10:04 UTC
"""
import copy
import json
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
API = "https://tasks.yandex.ru/api/v1"
PID = "6863578"
PROJECT = "11746"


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


def call(m, path, body=None):
    r = S.request(m, API + path, data=None if body is None else json.dumps(body, ensure_ascii=False).encode(),
                  headers={"Content-Type": "application/json"}, timeout=120)
    print(m, path, r.status_code)
    if r.status_code >= 400:
        print(r.text[:2000])
        sys.exit(1)
    return r.json() if r.text else {}


req = get("/requester")
pool = get(f"/pools/{PID}")
print("requester", req["id"], req["public_name"], "| pool owner", pool["owner"]["id"], "myself", pool["owner"]["myself"],
      "| project", pool["project_id"], "status", pool["status"])
print("mixer_config", pool["mixer_config"])
if "--apply" not in sys.argv:
    print("dry-run: изменение min_golden_tasks_count ->", 0, "не применено (нужен --apply)")
    sys.exit(0)

assert req["id"] == pool["owner"]["id"] and pool["owner"]["myself"] and pool["project_id"] == PROJECT
json.dump(pool, open("pool_main_before.json", "w"), ensure_ascii=False, indent=1)
was_open = pool["status"] == "OPEN"
if was_open:
    call("POST", f"/pools/{PID}/close-for-update")
    for _ in range(30):
        time.sleep(3)
        pool = get(f"/pools/{PID}")
        if pool["status"] != "OPEN":
            break
    print("status after close-for-update:", pool["status"])
body = copy.deepcopy(pool)
for k in ("id", "owner", "status", "created", "last_started", "last_stopped", "last_close_reason", "type"):
    body.pop(k, None)
body["mixer_config"]["min_golden_tasks_count"] = 0
call("PUT", f"/pools/{PID}", body)
if was_open:
    call("POST", f"/pools/{PID}/open")
    for _ in range(30):
        time.sleep(3)
        if get(f"/pools/{PID}")["status"] == "OPEN":
            break
after = get(f"/pools/{PID}")
json.dump(after, open("pool_main_after.json", "w"), ensure_ascii=False, indent=1)
print("after: status", after["status"], "mixer", after["mixer_config"])
