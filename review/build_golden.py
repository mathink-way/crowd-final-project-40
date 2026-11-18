"""Финальная сборка golden set на все 400 фото датасета (без сети).

  python review/build_golden.py            полная сборка; если данных не хватает, только отчёт, файлы не пишутся
  python review/build_golden.py --partial  записать то, что уже собрано, в data/golden/golden_partial.jsonl

Выход:
  data/golden/golden.jsonl          {"photo_id", "boxes", "source", "answer", "log_ref"}; boxes в формате Контеста
                                    (left/top/width/height в долях 0..1; [] если бабочек нет)
  data/golden/corrections_log.csv   журнал: всё, что меняла или проверяла команда, и автоматические правки

Источник (source), ровно один на фото:
  crowd_accepted             ответ толпы, принятый review (3 из 3 ok). Если фото попало в выборочную проверку
                             и команда подтвердила ответ, источник не меняется, в журнале есть запись spotcheck.
  crowd_rework+team_check    ответ переразметки rework 6868999, команда проверила и приняла его как есть.
  team_fix                   итоговые рамки решила команда в review/manual_tool.html: manual, моли, исправленный
                             ответ rework, исправление при выборочной проверке.
Откуда что берётся, описано в review/golden_lib.py. Решения команды: review/manual_decisions_a.csv и
review/manual_decisions_b.csv (части очереди ручного разбора), review/spotcheck_decisions_1.csv и
review/spotcheck_decisions_2.csv (части выборочной проверки). Файлы частей склеиваются; одно фото в двух
файлах, посторонние файлы *_decisions*.csv — ошибка; нерешённые фото каждой части перечисляются в отчёте.

Автоматическая правка: рамки уже MIN_SIDE (0,2% кадра) удаляются как случайный клик и записываются в журнал
(kind = auto_degenerate). Если после этого у ответа "есть бабочки" не остаётся рамок, фото считается
недостающим: решать должна команда.

Проверки: ровно 400 уникальных photo_id из data/manifest.csv; все рамки в [0, 1] и ненулевые;
у каждого фото ровно один источник; у молей из bbox/manual_review.csv есть рамки; решения команды
не противоречат друг другу.
"""
import argparse
import collections
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden_lib import (MANUAL_PARTS, ROOT, SPOT_PARTS, SPOT_SAMPLE, State, clean_boxes, rd,  # noqa: E402
                        read_part_decisions, spot_parts)

OUT_DIR = ROOT / "data" / "golden"
SOURCES = ("crowd_accepted", "crowd_rework+team_check", "team_fix")
EPS = 1e-6

ap = argparse.ArgumentParser()
ap.add_argument("--partial", action="store_true")
ap.add_argument("--out-dir", default=str(OUT_DIR), help="папка для файлов (по умолчанию data/golden)")
args = ap.parse_args()
OUT_DIR = Path(args.out_dir)

st = State()
sample_rows = rd(SPOT_SAMPLE)
spot_sample = {r["photo_id"]: r for r in sample_rows}
queue = st.team_queue()
manual, errors, warnings = read_part_decisions("manual", MANUAL_PARTS, st.manual_parts())
spot, e2, w2 = read_part_decisions("spotcheck", SPOT_PARTS, spot_parts(sample_rows))
errors += e2
warnings += w2

golden, log, missing = {}, [], collections.OrderedDict()


def fmt_verdicts(pid, asg):
    return " ".join(f"{v['pool']}:{v['reviewer']}:{v['verdict']}{'(' + ','.join(v['errors']) + ')' if v['errors'] else ''}"
                    for v in st.verdicts(pid, asg))


def answer(pid, asg):
    return st.answers.get((pid, asg)) if asg else None


def log_entry(pid, kind, crowd_asg, prior_asg, team, final_status, final_boxes, reason=None):
    a, p = answer(pid, crowd_asg), answer(pid, prior_asg)
    lid = f"{pid}:{kind}"
    log.append({
        "log_id": lid, "photo_id": pid, "kind": kind,
        "crowd_answer": crowd_asg or "", "crowd_author": a["worker"] if a else "",
        "crowd_status": a["status"] if a else "", "crowd_n_boxes": len(a["boxes"]) if a else "",
        "crowd_verdicts": fmt_verdicts(pid, crowd_asg) if crowd_asg else "",
        "prior_answer": prior_asg or "", "prior_author": p["worker"] if p else "",
        "prior_verdicts": fmt_verdicts(pid, prior_asg) if prior_asg else "",
        "team_decision": team["decision"] if team else "auto", "team_base_answer": team["base_answer"] if team else "",
        "final_status": final_status, "final_n_boxes": len(final_boxes),
        "reason": reason if reason is not None else (team["reason"] if team else ""),
        "decided_by": team["decided_by"] if team else "build_golden.py", "decided_at": team["decided_at"] if team else "",
        "queue_reasons": " | ".join(queue.get(pid, ([], None))[0]),
    })
    return lid


def put(pid, boxes, source, asg, lid):
    golden[pid] = {"photo_id": int(pid), "boxes": [{k: b[k] for k in ("left", "top", "width", "height")} for b in boxes],
                   "source": source, "answer": asg, "log_ref": lid}


for pid in st.man:
    s = st.photos[pid]
    if pid in manual and pid in spot and manual[pid]["boxes"] != spot[pid]["boxes"]:
        errors.append(f"{pid}: решения в {manual[pid]['file']} и {spot[pid]['file']} расходятся")
    if pid in queue:
        team = manual.get(pid)
        if not team:
            missing[pid] = "ждёт решения команды: " + " | ".join(queue[pid][0])
            continue
        if s["crowd"] == "rework_check" and team["decision"] == "accept" and team["base_answer"] == s["answer"] and len(queue[pid][0]) == 1:
            source, kind = "crowd_rework+team_check", "rework_check"
        else:
            source = "team_fix"
            kind = ("moth" if pid in st.moths else "rework_check" if s["crowd"] == "rework_check"
                    else "review2" if s["team_reasons"] and s["team_reasons"][0].startswith("второй review") else "manual")
        boxes = team["boxes"]
        if team["status"] == "present" and not boxes:
            errors.append(f"{pid}: решение команды 'есть бабочки' без рамок")
        lid = log_entry(pid, kind, s["answer"], s["prior"], team, "present" if boxes else "none", boxes)
        put(pid, boxes, source, team["base_answer"] if source != "team_fix" else "team", lid)
        continue
    if s["crowd"] != "accepted":
        missing[pid] = s["missing"] or s["crowd"]
        continue
    a = answer(pid, s["answer"])
    if a is None:
        missing[pid] = f"нет выгрузки ответа {s['answer']} в bbox/raw"
        continue
    if pid in spot:
        sd = spot[pid]
        if sd["decision"] == "accept" and sd["base_answer"] == s["answer"]:
            keep, dropped = clean_boxes(a["boxes"])
            lid = log_entry(pid, "spotcheck", s["answer"], None, sd, "present" if keep else "none", keep)
            if dropped:
                log_entry(pid, "auto_degenerate", s["answer"], None, None, "present" if keep else "none", keep,
                          f"удалено вырожденных рамок: {len(dropped)}")
            put(pid, keep, "crowd_accepted", s["answer"], lid)
        else:
            lid = log_entry(pid, "spotcheck", s["answer"], None, sd, "present" if sd["boxes"] else "none", sd["boxes"])
            put(pid, sd["boxes"], "team_fix", "team", lid)
        continue
    keep, dropped = clean_boxes(a["boxes"])
    lid = None
    if dropped:
        if a["status"] == "present" and not keep:
            missing[pid] = f"у ответа {s['answer']} только вырожденные рамки — нужно решение команды"
            continue
        lid = log_entry(pid, "auto_degenerate", s["answer"], None, None, "present" if keep else "none", keep,
                        f"удалено вырожденных рамок: {len(dropped)} " + json.dumps(dropped))
    if a["status"] == "none" and keep:
        errors.append(f"{pid}: ответ 'нет бабочек' с рамками")
    put(pid, keep, "crowd_accepted", s["answer"], lid)

pending_spot = [p for p in spot_sample if p not in spot]
if spot_sample and pending_spot:
    warnings.append(f"выборочная проверка не завершена: решено {len(spot_sample) - len(pending_spot)} из {len(spot_sample)}")
if not spot_sample:
    warnings.append("выборка для выборочной проверки ещё не создана (review/spotcheck.py sample)")

# --- проверки ---
ids = list(golden)
if len(ids) != len(set(ids)):
    errors.append("повторяющиеся photo_id")
if set(golden) - set(st.man):
    errors.append(f"photo_id не из manifest.csv: {sorted(set(golden) - set(st.man))}")
if len(st.man) != 400:
    errors.append(f"в manifest.csv {len(st.man)} фото вместо 400")
for pid, g in golden.items():
    if g["source"] not in SOURCES:
        errors.append(f"{pid}: неизвестный источник {g['source']}")
    for b in g["boxes"]:
        if not (b["width"] > 0 and b["height"] > 0 and b["left"] >= -EPS and b["top"] >= -EPS
                and b["left"] + b["width"] <= 1 + EPS and b["top"] + b["height"] <= 1 + EPS):
            errors.append(f"{pid}: рамка вне [0, 1] или нулевая: {b}")
    if pid in st.moths and not g["boxes"]:
        errors.append(f"{pid}: моль из manual_review.csv без рамки (по правилу моль = бабочка)")
src_count = collections.Counter(g["source"] for g in golden.values())

# --- отчёт ---
print(f"собрано {len(golden)} из {len(st.man)} фото:", dict(src_count))
if missing:
    print(f"не хватает {len(missing)} фото:")
    for reason, n in collections.Counter(v.split(":")[0] if v.startswith("ждёт решения команды") else v for v in missing.values()).most_common():
        print(f"  {n:>4}  {reason}")
for w in warnings:
    print("предупреждение:", w)
for e in errors:
    print("ОШИБКА:", e)
complete = not missing and not errors and len(golden) == 400

if complete or args.partial:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    name = "golden.jsonl" if complete else "golden_partial.jsonl"
    with open(OUT_DIR / name, "w", encoding="utf-8") as f:
        for pid in st.man:
            if pid in golden:
                f.write(json.dumps(golden[pid], ensure_ascii=False) + "\n")
    with open(OUT_DIR / "corrections_log.csv", "w", encoding="utf-8", newline="") as f:
        cols = ["log_id", "photo_id", "kind", "crowd_answer", "crowd_author", "crowd_status", "crowd_n_boxes", "crowd_verdicts",
                "prior_answer", "prior_author", "prior_verdicts", "team_decision", "team_base_answer", "final_status",
                "final_n_boxes", "reason", "decided_by", "decided_at", "queue_reasons"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(log)
    if args.partial:
        with open(OUT_DIR / "missing.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["photo_id", "reason"])
            w.writerows(missing.items())
    print(f"записано в {OUT_DIR}: {name} ({len(golden)} фото), corrections_log.csv ({len(log)} записей)"
          + (", missing.csv" if args.partial else ""))
else:
    print("golden.jsonl не записан: данных не хватает или есть ошибки (--partial — записать собранное)")
sys.exit(0 if complete else 1)
