"""Агрегация вердиктов review по фото (без сети, по анонимизированным выгрузкам).

  python review/aggregate.py                                   # пул 6867759 -> review/decisions.csv
  python review/aggregate.py --pool 6867759 --out review/decisions.csv

Правило по контрольным не меняется: учитываются только обычные задачи (is_gold = 0).
  все 3 вердикта "ok"     -> accept
  2 и больше "error"      -> rework
  иначе                   -> manual (одна ошибка из трёх, меньше трёх вердиктов, not_loaded)
Фото, у которых проверялся ответ, уже заменённый переразметкой (bbox/raw/bbox_6868447.csv, bbox_6868999.csv),
получают decision = replaced и в rework не идут; что дало бы правило, видно в rule_decision.
Если проверялся сам ответ переразметки (второй review), фото оценивается по обычному правилу.
Для второго review: python review/aggregate.py --pool 6868998 --out review/decisions_6868998.csv
Фото из bbox/manual_review.csv помечаются в колонке note.
"""
import argparse
import collections
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ERR = ("err_missed", "err_extra", "err_border")
RELABEL_POOLS = ("6868447", "6868999")

ap = argparse.ArgumentParser()
ap.add_argument("--pool", default="6867759")
ap.add_argument("--out", default=str(ROOT / "review" / "decisions.csv"))
args = ap.parse_args()

rows = [r for r in csv.DictReader(open(ROOT / "review" / "raw" / f"review_{args.pool}.csv", encoding="utf-8"))
        if r["is_gold"] == "0" and r["assignment_status"] in ("ACCEPTED", "SUBMITTED")]
# фото -> страницы переразметки (6868447 W16/W03, 6868999 rework), если выгрузка уже есть
relabeled = collections.defaultdict(set)
for pool in RELABEL_POOLS:
    f = ROOT / "bbox" / "raw" / f"bbox_{pool}.csv"
    if f.exists():
        for r in csv.DictReader(open(f, encoding="utf-8")):
            if r["is_gold"] == "0":
                relabeled[r["photo_id"]].add(r["assignment"])
manual_list = {r["photo_id"]: r["reason"] for r in csv.DictReader(open(ROOT / "bbox" / "manual_review.csv", encoding="utf-8"))}

by = collections.defaultdict(list)
for r in rows:
    by[r["photo_id"]].append(r)


def rule(verdicts):
    ok, err = verdicts.count("ok"), verdicts.count("error")
    if len(verdicts) == 3 and ok == 3:
        return "accept"
    if err >= 2:
        return "rework"
    return "manual"


out = []
for pid, rs in sorted(by.items()):
    rs.sort(key=lambda r: int(r["reviewer"][1:]))
    heads = {(r["bbox_author"], r["bbox_assignment"], r["bbox_status"], r["bbox_n_boxes"]) for r in rs}
    assert len(heads) == 1, f"у фото {pid} разные исходные ответы bbox"
    author, asg, status, nbox = heads.pop()
    verdicts = [r["verdict"] for r in rs]
    errs = collections.Counter(e for r in rs for e in ERR if r[e] == "1")
    rd = rule(verdicts)
    decision, notes = rd, []
    newer = relabeled.get(pid, set()) - {asg}       # проверяли не ответ переразметки, а заменённый им
    if newer:
        decision = "replaced"
        notes.append("ответ bbox заменён переразметкой " + ", ".join(sorted(newer)))
    if pid in manual_list:
        notes.append("в bbox/manual_review.csv: " + manual_list[pid])
    out.append({
        "photo_id": pid, "bbox_author": author, "bbox_assignment": asg, "bbox_status": status, "bbox_n_boxes": nbox,
        "verdicts": " ".join(f"{r['reviewer']}:{r['verdict']}" for r in rs),
        "n_ok": verdicts.count("ok"), "n_error": verdicts.count("error"),
        "error_types": " ".join(f"{e[4:]}:{errs[e]}" for e in ERR if errs[e]),
        "rule_decision": rd, "decision": decision, "note": "; ".join(notes),
    })

with open(args.out, "w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0]))
    w.writeheader()
    w.writerows(out)

dec = collections.Counter(r["decision"] for r in out)
print(f"пул {args.pool}: {len(out)} фото -> {Path(args.out).resolve()}")
for k in ("accept", "rework", "manual", "replaced"):
    print(f"  {k:<9} {dec.get(k, 0)}")
rep = collections.Counter(r["rule_decision"] for r in out if r["decision"] == "replaced")
if rep:
    print("  replaced по правилу дали бы:", dict(rep))
print("по авторам bbox (accept / rework / manual / replaced):")
for a in sorted({r["bbox_author"] for r in out}):
    c = collections.Counter(r["decision"] for r in out if r["bbox_author"] == a)
    print(f"  {a}: {c['accept']} / {c['rework']} / {c['manual']} / {c['replaced']}")
for d in ("rework", "manual"):
    c = collections.Counter()
    for r in out:
        if r["decision"] == d:
            c.update({k: int(v) for k, v in (x.split(":") for x in r["error_types"].split())})
    print(f"отметки ошибок у {d}:", dict(c))
