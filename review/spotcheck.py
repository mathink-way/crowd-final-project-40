"""Выборочная проверка принятых ответов толпы командой (без сети).

  python review/spotcheck.py sample [--partial] [--resample]
      случайные 40 фото из crowd_accepted (seed 20261118) -> review/spotcheck_sample.csv и review/spotcheck_queue.js.
      Выборка делается один раз и дальше не меняется (--resample — сделать заново). Пока нет агрегации второго
      review (review/decisions_6868998.csv), crowd_accepted неполон: без --partial скрипт откажется.
  python review/spotcheck.py queue
      пересобрать review/spotcheck_queue.js по существующей выборке (например, после новой выгрузки)
  python review/spotcheck.py score
      склеить review/spotcheck_decisions_1.csv и _2.csv и сравнить с выборкой: сколько из 40 команда исправила
      -> review/spotcheck_result.csv и сводка. Одно фото в двух файлах или посторонний файл — ошибка, отказ.

Разбор: review/manual_tool.html?queue=spotcheck&part=1 и &part=2 — по 20 фото (первая и вторая половина
выборки), у каждой части своё хранилище в браузере и свой файл экспорта spotcheck_decisions_<часть>.csv. «Исправила» = решение не «принять как есть» для проверяемого ответа
(другие рамки, «нет бабочек» или выбран другой ответ). Принятие как есть не меняет golden set;
исправления попадают в golden set как team_fix (review/build_golden.py).
"""
import argparse
import collections
import csv
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden_lib import ROOT, SPOT_PARTS, SPOT_SAMPLE, State, rd, read_part_decisions, spot_parts, write_queue  # noqa: E402

SEED = 20261118
N = 40
QUEUE_JS = ROOT / "review" / "spotcheck_queue.js"
RESULT = ROOT / "review" / "spotcheck_result.csv"

ap = argparse.ArgumentParser()
ap.add_argument("cmd", choices=("sample", "queue", "score"))
ap.add_argument("--partial", action="store_true", help="делать выборку, хотя второй review ещё не агрегирован")
ap.add_argument("--resample", action="store_true")
args = ap.parse_args()


def build_queue(st, sample):
    items, parts = [], spot_parts(sample)
    for r in sample:
        reason = (f"выборочная проверка (seed {SEED}): ответ {r['author']} принят review {r['review_pool']} "
                  f"({r['verdicts']}). Подтвердите или исправьте.")
        items.append(dict(st.queue_item(r["photo_id"], [reason], r["answer"]), part=parts[r["photo_id"]]))
    write_queue(QUEUE_JS, items, "Выборочная проверка принятых ответов", SPOT_PARTS)
    print(f"{len(items)} фото -> {QUEUE_JS.relative_to(ROOT)}; части:",
          {p: sum(i["part"] == p for i in items) for p in SPOT_PARTS})


if args.cmd == "sample":
    if SPOT_SAMPLE.exists() and not args.resample:
        sys.exit(f"{SPOT_SAMPLE.relative_to(ROOT)} уже есть; выборка фиксирована (--resample — сделать заново)")
    st = State()
    if not st.have_review2 and not args.partial:
        sys.exit("второй review ещё не агрегирован: crowd_accepted неполон (--partial — делать выборку из того, что есть)")
    pop = st.crowd_accepted()
    pick = sorted(random.Random(SEED).sample(pop, N))
    rows = []
    for pid in pick:
        s = st.photos[pid]
        a = st.answers[(pid, s["answer"])]
        vs = st.verdicts(pid, s["answer"])
        rows.append({"photo_id": pid, "answer": s["answer"], "author": a["worker"], "status": a["status"],
                     "n_boxes": len(a["boxes"]), "review_pool": vs[0]["pool"] if vs else "",
                     "verdicts": " ".join(f"{v['reviewer']}:{v['verdict']}" for v in vs),
                     "population": len(pop), "seed": SEED, "partial": int(not st.have_review2)})
    with open(SPOT_SAMPLE, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"выборка {N} из {len(pop)} crowd_accepted -> {SPOT_SAMPLE.relative_to(ROOT)}"
          + ("  (неполная совокупность: второй review не агрегирован)" if not st.have_review2 else ""))
    print("по авторам:", dict(collections.Counter(r["author"] for r in rows)),
          "| статусы:", dict(collections.Counter(r["status"] for r in rows)))
    build_queue(st, rows)

elif args.cmd == "queue":
    sample = rd(SPOT_SAMPLE)
    if not sample:
        sys.exit("выборки нет: python review/spotcheck.py sample")
    build_queue(State(), sample)

else:
    sample = rd(SPOT_SAMPLE)
    if not sample:
        sys.exit("выборки нет: python review/spotcheck.py sample")
    dec, errors, warnings = read_part_decisions("spotcheck", SPOT_PARTS, spot_parts(sample))
    for w in warnings:
        print("предупреждение:", w)
    for e in errors:
        print("ОШИБКА:", e)
    if errors:
        sys.exit("оценка не посчитана: исправьте файлы решений")
    st = State()
    out, cnt = [], collections.Counter()
    for r in sample:
        d = dec.get(r["photo_id"])
        if not d:
            res = "не проверено"
        elif d["decision"] == "accept" and d["base_answer"] == r["answer"]:
            res = "подтверждено"
        elif d["decision"] == "accept":
            res = "исправлено: выбран другой ответ"
        elif d["decision"] == "none":
            res = "исправлено: нет бабочек"
        else:
            res = "исправлено: рамки"
        cnt[res] += 1
        out.append({"photo_id": r["photo_id"], "answer": r["answer"], "author": r["author"], "status": r["status"],
                    "n_boxes": r["n_boxes"], "result": res,
                    "team_status": d["status"] if d else "", "team_n_boxes": len(d["boxes"]) if d else "",
                    "reason": d["reason"] if d else "", "decided_by": d["decided_by"] if d else ""})
    with open(RESULT, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    done = sum(v for k, v in cnt.items() if k != "не проверено")
    fixed = sum(v for k, v in cnt.items() if k.startswith("исправлено"))
    print(f"проверено {done} из {len(sample)}; исправлено {fixed} из {done}")
    for k, v in sorted(cnt.items()):
        print(f"  {v:>3}  {k}")
    if done:
        z, p = 1.96, fixed / done      # 95% интервал Уилсона для доли исправленных среди crowd_accepted
        c = (p + z * z / (2 * done)) / (1 + z * z / done)
        h = z * math.sqrt(p * (1 - p) / done + z * z / (4 * done * done)) / (1 + z * z / done)
        print(f"доля исправленных {p:.1%}, 95% интервал Уилсона {max(0, c - h):.1%}..{min(1, c + h):.1%}"
              f" (совокупность {sample[0]['population']} фото{', неполная' if sample[0]['partial'] == '1' else ''})")
    by = collections.defaultdict(collections.Counter)
    for o in out:
        if o["result"] != "не проверено":
            by[o["author"]]["fixed" if o["result"].startswith("исправлено") else "ok"] += 1
    print("по авторам (исправлено/проверено):", {a: f"{c['fixed']}/{c['fixed'] + c['ok']}" for a, c in sorted(by.items())})
    print(f"-> {RESULT.relative_to(ROOT)}")
