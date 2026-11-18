"""Очередь ручного разбора для review/manual_tool.html (без сети).

  python review/build_manual_queue.py        -> review/manual_queue.js

Состав очереди задаёт review/golden_lib.py (State.team_queue), чтобы очередь и golden set совпадали:
  - manual из review 6867759 (review/decisions.csv);
  - каждый ответ переразметки rework 6868999: команда проверяет его вместо третьего review
    (появляется после выгрузки bbox/raw/bbox_6868999.csv);
  - manual и rework из второго review 6868998 (review/decisions_6868998.csv, после агрегации);
  - моли из bbox/manual_review.csv со статусом open.
Для каждого фото показываются все ответы bbox из bbox/raw/*.csv и вердикты review к каждому ответу.
Ответ по умолчанию: тот, который проверял review (для rework: ответ переразметки).

Очередь делится на части (golden_lib.State.manual_part), каждая разбирается отдельно:
  manual_tool.html?part=a  manual review 1, manual/rework review 2, моли  -> review/manual_decisions_a.csv
  manual_tool.html?part=b  проверка ответов rework 6868999                -> review/manual_decisions_b.csv
"""
import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden_lib import MANUAL_PARTS, ROOT, State, write_queue  # noqa: E402

OUT = ROOT / "review" / "manual_queue.js"

st = State()
items = [dict(st.queue_item(pid, reasons, base), part=st.manual_part(pid))
         for pid, (reasons, base) in sorted(st.team_queue().items())]
write_queue(OUT, items, "Ручной разбор рамок", MANUAL_PARTS)
print(f"{len(items)} фото -> {OUT.relative_to(ROOT)}; без ответов bbox: {[i['photo_id'] for i in items if not i['answers']]}")
print("источники:", dict(collections.Counter(r.split(":")[0] for i in items for r in i["reasons"])))
print("части:", {p: sum(i["part"] == p for i in items) for p in MANUAL_PARTS})
