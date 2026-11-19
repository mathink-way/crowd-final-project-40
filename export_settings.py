"""Выгрузка настроек проектов и пулов Яндекс Заданий в settings/ (только GET).

  python export_settings.py

Пишет:
  settings/project_<id>.json        проект: интерфейс, спецификация задания, инструкция
  settings/instructions_<id>.html   инструкция исполнителям отдельным файлом
  settings/pools/pool_<id>.json     каждый пул проекта: цена, фильтры, навыки, контроль качества, перекрытие
  settings/pools/training_<id>.json обучающие пулы (если API их отдаёт)
  settings/skills.json              названия и описания навыков, которые упоминаются в фильтрах и правилах

Поле owner (id аккаунта заказчика) вырезается. Токен берётся как в yt_api.py и не печатается.
"""
import json
import re
from pathlib import Path

import yt_api

PROJECTS = {"11746": "bbox", "11840": "review"}
OUT = yt_api.ROOT / "settings"


def strip(obj):
    if isinstance(obj, dict):
        return {k: strip(v) for k, v in obj.items() if k != "owner"}
    if isinstance(obj, list):
        return [strip(v) for v in obj]
    return obj


def soft_get(path, params=None):
    r = yt_api.S.get(yt_api.API + path, params=params, timeout=120)
    if r.status_code >= 400:
        print(f"  пропуск {path}: {r.status_code}")
        return None
    return r.json()


def soft_paged(path, params):
    out, last = [], None
    while True:
        p = dict(params, limit=100, sort="id")
        if last:
            p["id_gt"] = last
        res = soft_get(path, p)
        if res is None:
            return out
        out += res["items"]
        if not res.get("has_more") or not res["items"]:
            return out
        last = res["items"][-1]["id"]


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(strip(obj), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("  ", path.relative_to(yt_api.ROOT))


skills = set()
for pid, name in PROJECTS.items():
    print(f"проект {pid} ({name})")
    project = soft_get(f"/projects/{pid}")
    if project is None:
        continue
    save(OUT / f"project_{pid}.json", project)
    instructions = project.get("public_instructions")
    if instructions:
        (OUT / f"instructions_{pid}.html").write_text(instructions, encoding="utf-8")
        print("  ", f"settings/instructions_{pid}.html")
    for kind, path in (("pool", "/pools"), ("training", "/trainings")):
        for pool in soft_paged(path, {"project_id": pid}):
            save(OUT / "pools" / f"{kind}_{pool['id']}.json", pool)
            skills.update(re.findall(r'"(?:key|skill_id)": "(\d+)"', json.dumps(pool)))

info = {}
for sid in sorted(skills):
    skill = soft_get(f"/skills/{sid}")
    if skill:
        info[sid] = {k: skill.get(k) for k in ("name", "private_comment", "public_requester_description", "hidden")}
save(OUT / "skills.json", info)
