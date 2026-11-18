"""Общая логика итоговой разметки: где у каждого фото ответ толпы, что ждёт решения команды.

Используется в review/build_manual_queue.py, review/build_golden.py и review/spotcheck.py, чтобы очередь
ручного разбора, golden set и выборочная проверка считали одно и то же. Работает без сети,
только по анонимизированным файлам репозитория.

Путь каждого фото из data/manifest.csv (400 фото):
  1. review 6867759 (review/decisions.csv), если ответ не заменён переразметкой 6868447 (фото W03):
       accept -> ответ толпы принят
       manual -> решение команды
       rework -> переразметка 6868999, затем проверка её ответа командой (третьего review нет)
  2. второй review 6868998 (review/decisions_6868998.csv): 44 фото W07/W08 от 17.11,
     69 ответов переразметки 6868447, 20 фото пилота:
       accept -> ответ толпы принят
       manual или rework -> решение команды (переразметки после второго review нет)
  3. моли из bbox/manual_review.csv со статусом open -> решение команды в любом случае
Решающим считается правило (rule_decision), а не колонка decision: она зависит от того,
какие переразметки уже выгружены.
"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN_REVIEW, REVIEW2 = "6867759", "6868998"
RELABEL, REWORK = "6868447", "6868999"
DECISIONS = {MAIN_REVIEW: ROOT / "review" / "decisions.csv", REVIEW2: ROOT / "review" / f"decisions_{REVIEW2}.csv"}
SPOT_SAMPLE = ROOT / "review" / "spotcheck_sample.csv"
MOTHS = ROOT / "bbox" / "manual_review.csv"
POOL_KIND = {"6863578": "bbox", "6863867": "пилот", RELABEL: "переразметка W16/W03", REWORK: "переразметка rework"}
# Очереди manual_tool.html делятся на части между участниками команды (manual_tool.html?part=a и т. д.).
# Каждая часть экспортируется в свой файл review/<очередь>_decisions_<часть>.csv, скрипты склеивают все части.
MANUAL_PARTS = {"a": "manual review 6867759, manual/rework второго review 6868998, моли",
                "b": "проверка ответов переразметки rework 6868999"}
SPOT_PARTS = {"1": "выборочная проверка, первая половина выборки", "2": "выборочная проверка, вторая половина выборки"}
MIN_SIDE = 0.002   # рамка уже 0,2% кадра по любой стороне считается случайным кликом
# Ревьюеры, чьи вердикты не учитываются при агрегации пула (review/aggregate.py). В очереди ручного
# разбора их вердикты видны с пометкой "не учтён". Основание: bbox/admission.md, раздел про второй review.
EXCLUDED_REVIEWERS = {
    REVIEW2: {"R23": "отмечает пропуск на любом ответе «нет бабочек»: 33 из 33; все 6 ошибок на контрольных "
                     "с пустым ответом; порог бана (< 60%) не сработал, доля верных держалась ровно на 60%"},
}


def rd(path):
    path = Path(path)
    return list(csv.DictReader(open(path, encoding="utf-8"))) if path.exists() else []


def manifest():
    return {r["photo_id"]: r for r in rd(ROOT / "data" / "manifest.csv")}


def load_answers(photos):
    """(photo_id, assignment) -> ответ bbox по фото датасета из всех выгруженных пулов bbox.
    Фильтр по датасету, а не по is_gold: 2 фото пилота (9228775, 758234691) были там контрольными,
    но входят в датасет; контрольные остальных пулов — фото экзамена, их в датасете нет."""
    out = {}
    for f in sorted((ROOT / "bbox" / "raw").glob("bbox_*.csv")):
        for r in rd(f):
            if r["photo_id"] in photos:
                out[(r["photo_id"], r["assignment"])] = {
                    "id": r["assignment"], "pool": r["pool_id"], "kind": POOL_KIND.get(r["pool_id"], "пул " + r["pool_id"]),
                    "worker": r["worker"], "status": r["status"], "boxes": json.loads(r["boxes"]),
                    "submitted": r["submitted"], "page_seconds": float(r["page_seconds"]),
                }
    return out


def load_reviews():
    """(photo_id, bbox_assignment) -> [вердикты] по всем выгруженным review."""
    out = {}
    for f in sorted((ROOT / "review" / "raw").glob("review_*.csv")):
        for r in rd(f):
            if r["is_gold"] == "1":
                continue
            errs = [e[4:] for e in ("err_missed", "err_extra", "err_border") if r[e] == "1"]
            out.setdefault((r["photo_id"], r["bbox_assignment"]), []).append(
                {"pool": r["pool_id"], "reviewer": r["reviewer"], "verdict": r["verdict"], "errors": errs,
                 "excluded": r["reviewer"] in EXCLUDED_REVIEWERS.get(r["pool_id"], {})})
    for v in out.values():
        v.sort(key=lambda x: (x["pool"], int(x["reviewer"][1:])))
    return out


def clean_boxes(boxes):
    """Убрать вырожденные рамки. Возвращает (оставшиеся, удалённые)."""
    keep = [b for b in boxes if b["width"] > MIN_SIDE and b["height"] > MIN_SIDE]
    return keep, [b for b in boxes if b not in keep]


class State:
    """Состояние всех фото по текущим файлам."""

    def __init__(self):
        self.man = manifest()
        self.answers = load_answers(self.man)
        self.reviews = load_reviews()
        self.dec = {pool: {r["photo_id"]: r for r in rd(path)} for pool, path in DECISIONS.items()}
        self.have_review2 = DECISIONS[REVIEW2].exists()
        self.moths = {r["photo_id"]: r for r in rd(MOTHS) if r["status"] == "open"}
        self.by_photo = {}
        for (pid, _), a in self.answers.items():
            self.by_photo.setdefault(pid, []).append(a)
        for v in self.by_photo.values():
            v.sort(key=lambda a: a["submitted"])
        self.photos = {pid: self._resolve(pid) for pid in self.man}

    def answers_of(self, pid, pool):
        return [a for a in self.by_photo.get(pid, []) if a["pool"] == pool]

    def verdicts(self, pid, asg):
        return self.reviews.get((pid, asg), [])

    def _resolve(self, pid):
        """{'crowd': 'accepted'|'team'|'rework_check'|'missing', 'answer': id ответа толпы или None,
            'prior': заменённый ответ (для rework), 'team_reasons': [...], 'missing': причина}"""
        st = {"crowd": "missing", "answer": None, "prior": None, "team_reasons": [], "missing": ""}
        d1, d2 = self.dec[MAIN_REVIEW].get(pid), self.dec[REVIEW2].get(pid)
        if d1 and not self.answers_of(pid, RELABEL):
            rule = d1["rule_decision"]
            st["answer"] = d1["bbox_assignment"]
            if rule == "accept":
                st["crowd"] = "accepted"
            elif rule == "manual":
                st["crowd"] = "team"
                st["team_reasons"].append(f"review {MAIN_REVIEW}: manual ({d1['verdicts']}{'; ' + d1['error_types'] if d1['error_types'] else ''})")
            else:
                rw = self.answers_of(pid, REWORK)
                st["prior"] = d1["bbox_assignment"]
                if rw:
                    st.update(crowd="rework_check", answer=rw[-1]["id"])
                    st["team_reasons"].append(f"переразметка rework {REWORK}: проверить ответ {rw[-1]['worker']} "
                                              f"(исходный ответ отклонён review {MAIN_REVIEW}: {d1['verdicts']}; {d1['error_types']})")
                else:
                    st["crowd"], st["answer"] = "missing", None
                    st["missing"] = f"ждёт переразметки rework {REWORK}"
        elif d2:
            rule = d2["rule_decision"]
            st["answer"] = d2["bbox_assignment"]
            if rule == "accept":
                st["crowd"] = "accepted"
            else:
                st["crowd"] = "team"
                st["team_reasons"].append(f"второй review {REVIEW2}: {rule} ({d2['verdicts']}{'; ' + d2['error_types'] if d2['error_types'] else ''})")
        else:
            st["missing"] = (f"ждёт второго review {REVIEW2}" if not self.have_review2 or (d1 and self.answers_of(pid, RELABEL))
                             else "нет ни одного review")
        if pid in self.moths:
            m = self.moths[pid]
            st["team_reasons"].append(f"bbox/manual_review.csv: {m['reason']} -> {m['action']}")
        return st

    def team_queue(self):
        """photo_id -> (причины, ответ по умолчанию) для очереди ручного разбора."""
        return {pid: (st["team_reasons"], st["answer"]) for pid, st in self.photos.items() if st["team_reasons"]}

    def manual_part(self, pid):
        """Часть очереди ручного разбора: b — проверка ответа rework (без других причин), a — всё остальное."""
        st = self.photos[pid]
        return "b" if st["crowd"] == "rework_check" and len(st["team_reasons"]) == 1 else "a"

    def manual_parts(self):
        return {pid: self.manual_part(pid) for pid in self.team_queue()}

    def crowd_accepted(self):
        return sorted(pid for pid, st in self.photos.items() if st["crowd"] == "accepted" and not st["team_reasons"])

    def queue_item(self, pid, reasons, default_base=None):
        m = self.man[pid]
        local = m["file"] if (ROOT / m["file"]).exists() else ""
        ans = []
        for a in self.by_photo.get(pid, []):
            ans.append(dict(a, reviews=self.verdicts(pid, a["id"])))
        return {
            "photo_id": pid, "image_local": "../" + local if local else "", "image_url": m["image_url"],
            "observation_url": m["observation_url"], "taxon": m["taxon_name"], "group": m["source_group"],
            "hard_tag": m["hard_tag"], "width": int(m["width"]), "height": int(m["height"]),
            "reasons": reasons, "default_base": default_base, "answers": ans,
        }


def spot_parts(sample):
    """photo_id -> часть выборочной проверки: первая половина выборки (в порядке файла) — 1, вторая — 2."""
    half = (len(sample) + 1) // 2
    return {r["photo_id"]: "1" if i < half else "2" for i, r in enumerate(sample)}


def write_queue(path, items, title, parts):
    """items: у каждого есть поле part из parts (ключ -> описание части)."""
    bad = [i["photo_id"] for i in items if i.get("part") not in parts]
    assert not bad, f"фото без части: {bad}"
    meta = {k: {"title": v, "n": sum(i["part"] == k for i in items)} for k, v in parts.items()}
    Path(path).write_text("// сгенерировано скриптом в review/, не править руками\nwindow.MANUAL_QUEUE = "
                          + json.dumps({"title": title, "parts": meta, "items": items}, ensure_ascii=False, indent=1)
                          + ";\n", encoding="utf-8")


def decisions_path(queue, part):
    return ROOT / "review" / f"{queue}_decisions_{part}.csv"


def read_tool_decisions(path):
    """Экспорт manual_tool.html -> [решения] в порядке файла (boxes разобраны)."""
    return [dict(r, boxes=json.loads(r["boxes"] or "[]")) for r in rd(path)]


def read_part_decisions(queue, part_names, parts):
    """Склеить экспорты всех частей очереди queue ("manual" или "spotcheck").

    part_names — все части очереди (MANUAL_PARTS или SPOT_PARTS), parts — photo_id -> часть для фото,
    которые сейчас в очереди. Возвращает (photo_id -> решение, ошибки, предупреждения).
    Ошибки: одно фото в двух файлах или дважды в одном, посторонний файл <queue>_decisions*.csv.
    Предупреждения: нет файла части, нерешённые фото части, фото вне очереди, фото не из своей части."""
    out, src, errors, warnings = {}, {}, [], []
    expected = {decisions_path(queue, p).name: p for p in part_names}
    for f in sorted((ROOT / "review").glob(f"{queue}_decisions*.csv")):
        if f.name not in expected:
            errors.append(f"посторонний файл review/{f.name}: ожидаются только {', '.join(sorted(expected))}")
    for name, part in sorted(expected.items(), key=lambda x: x[1]):
        todo = sorted(pid for pid, p in parts.items() if p == part)
        path = ROOT / "review" / name
        if not path.exists():
            if todo:
                warnings.append(f"часть {part}: нет файла review/{name} (решено 0 из {len(todo)})")
            continue
        for r in read_tool_decisions(path):
            pid = r["photo_id"]
            if pid in src:
                errors.append(f"{pid}: дубль — решение есть и в review/{src[pid]}, и в review/{name}"
                              + (", решения расходятся" if (out[pid]["status"], out[pid]["boxes"]) != (r["status"], r["boxes"]) else ""))
                continue
            src[pid] = name
            out[pid] = dict(r, file=name)
            if pid not in parts:
                warnings.append(f"{pid}: решение в review/{name}, но фото не в очереди — не используется")
            elif parts[pid] != part:
                warnings.append(f"{pid}: решение в review/{name}, хотя фото из части {parts[pid]}")
        left = [pid for pid in todo if pid not in out]
        if left:
            warnings.append(f"часть {part}: решено {len(todo) - len(left)} из {len(todo)}, пропущены: "
                            + ", ".join(left[:15]) + (f" и ещё {len(left) - 15}" if len(left) > 15 else ""))
    return {pid: d for pid, d in out.items() if pid in parts}, errors, warnings
