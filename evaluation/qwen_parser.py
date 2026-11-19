"""Разбор ответа Qwen3-VL в рамки и повторные попытки генерации.

Используется в evaluation/models_eval.ipynb и contest/exam_inference.ipynb.

Модель просят вернуть JSON-массив [[x1, y1, x2, y2], ...] в координатах 0..1000.
Парсер работает по ступеням и останавливается на первой удачной:

1. strict   - JSON от первой "[" до последней "]" (как в старом парсере v1);
2. repaired - тот же фрагмент после починки: убрать "..." и хвост после JSON,
              вставить пропущенные запятые, убрать висячие запятые,
              обрезать оборванный хвост и закрыть скобки;
3. regex    - все четвёрки чисел вида [a, b, c, d] из текста.

Каждая найденная рамка проходит валидацию: обрезка в [0, scale],
затем x2 > x1 и y2 > y1; вырожденные рамки выбрасываются и попадают в dropped.
Если не удалось получить ни одной рамки и ответ не является пустым массивом,
статус "error": такой ответ нельзя подменять пустым списком.
"""

import json
import math
import re
import time

SCALE = 1000

# Попытки генерации. Первая совпадает с исходными настройками (v1).
# Повтор нужен, только если ответ не разобрался или оборвался на max_new_tokens.
RETRY_SETTINGS = (
    {"max_new_tokens": 256, "do_sample": False},
    {"max_new_tokens": 1024, "do_sample": False},
    {"max_new_tokens": 1024, "do_sample": False, "no_repeat_ngram_size": 20},
)

NUMBER = r"-?\d+(?:\.\d+)?"
SEPARATOR = r"(?:\s*[,;]\s*|\s+)"
QUAD = re.compile(
    rf"[\[\(]\s*({NUMBER}){SEPARATOR}({NUMBER}){SEPARATOR}({NUMBER}){SEPARATOR}({NUMBER})\s*[\]\)]"
)
FENCE = re.compile(r"```(?:json)?", re.I)
ELLIPSIS = re.compile(r",?\s*(?:\.\.\.|…)\s*,?")
BOX_KEYS = ("bbox_2d", "bbox", "box", "coordinates")


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _collect(node, found, dropped, top = False):
    """Собирает списки чисел, похожие на рамки, из разобранного JSON."""
    if isinstance(node, dict):
        for key in BOX_KEYS:
            if key in node:
                _collect(node[key], found, dropped)
                return
        dropped.append({"raw": node, "reason": "объект без поля рамки"})
    elif isinstance(node, list):
        if node and all(_is_number(value) for value in node):
            if len(node) == 4:
                found.append(node)
            else:
                dropped.append({"raw": node, "reason": f"рамка из {len(node)} чисел вместо 4"})
        elif not node:
            if not top:
                dropped.append({"raw": node, "reason": "пустая рамка []"})
        else:
            for value in node:
                _collect(value, found, dropped)
    else:
        dropped.append({"raw": node, "reason": "не рамка"})


def validate_box(coordinates, scale = SCALE):
    """Возвращает (рамка в долях кадра или None, причина отказа, замечания)."""
    try:
        x1, y1, x2, y2 = map(float, coordinates)
    except (TypeError, ValueError):
        return None, "не числа", []

    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
        return None, "не конечные числа", []

    notes = []
    clipped = [min(max(v, 0.0), float(scale)) for v in (x1, y1, x2, y2)]
    if clipped != [x1, y1, x2, y2]:
        notes.append("координаты вне диапазона, обрезаны")
        x1, y1, x2, y2 = clipped

    if x2 <= x1 or y2 <= y1:
        return None, "вырожденная рамка (x2 <= x1 или y2 <= y1)", notes

    # Та же арифметика, что дала сохранённые предсказания v1 (бит в бит): x2 / scale - x1 / scale
    box = {"left": x1 / scale, "top": y1 / scale, "width": x2 / scale - x1 / scale, "height": y2 / scale - y1 / scale}
    return box, None, notes


def _strict_span(text):
    match = re.search(r"\[.*\]", text, re.S)
    return match.group() if match else None


def _repair(text):
    """Пытается починить JSON-массив. Возвращает (объект или None, список починок)."""
    start = text.find("[")
    if start < 0:
        return None, []

    fixes = []
    s = text[start:]

    fence = FENCE.search(s)
    if fence:
        s = s[:fence.start()]

    if ELLIPSIS.search(s):
        s = ELLIPSIS.sub(",", s)
        fixes.append("убрано '...'")

    fixed = re.sub(r"\]\s*\[", "],[", s)
    fixed = re.sub(r"(\d)\s+(?=-?\d)", r"\1,", fixed)
    if fixed != s:
        fixes.append("вставлены пропущенные запятые")
        s = fixed

    fixed = re.sub(r",\s*(?=[\]\}])", "", s)
    fixed = re.sub(r"\[\s*,", "[", fixed)
    if fixed != s:
        fixes.append("убраны лишние запятые")
        s = fixed

    depth = 0
    for char in s:
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                break
    if depth > 0:
        last = s.rfind("]")
        s = s[:last + 1] if last >= 0 else "["
        s = s.rstrip().rstrip(",")
        s += "]" * (s.count("[") - s.count("]"))
        fixes.append("оборванный хвост обрезан до последней полной рамки, скобки закрыты")

    try:
        value, end = json.JSONDecoder().raw_decode(s)
    except json.JSONDecodeError:
        return None, fixes

    if s[end:].strip():
        fixes.append("отброшен текст после JSON")
    return value, fixes


def parse_qwen_boxes(raw_text, scale = SCALE):
    """Разбирает ответ модели.

    Возвращает dict:
      detections - рамки {left, top, width, height} в долях кадра;
      status     - "ok" | "repaired" | "regex" | "error";
      issues     - что было не так с ответом и что сделано;
      dropped    - выброшенные рамки с причиной;
      truncated  - ответ оборван (незакрытые скобки);
      error      - текст ошибки при status == "error", иначе None.
    """
    text = (raw_text or "").strip()
    issues = []
    dropped = []
    candidates = []
    status = None

    span = _strict_span(text)
    if span is not None:
        before = text[:text.find(span)]
        after = text[text.find(span) + len(span):]
        if FENCE.sub("", before).strip():
            issues.append("текст до JSON")
        if FENCE.sub("", after).strip():
            issues.append("текст после JSON")

    truncated = text.count("[") > text.count("]")

    strict_error = None
    if span is not None:
        try:
            value = json.loads(span)
            status = "ok"
        except json.JSONDecodeError as exc:
            strict_error = f"{type(exc).__name__}: {exc}"
            value = None
    else:
        value = None
        strict_error = "в ответе нет '['"

    if status is None:
        value, fixes = _repair(text)
        if value is not None:
            status = "repaired"
            issues.append(f"JSON не разобрался ({strict_error})")
            issues.extend(fixes)

    if status is not None:
        if _is_number(value) or (isinstance(value, list) and value and all(_is_number(v) for v in value)):
            value = [value]
            issues.append("одна рамка без внешнего массива")
        _collect(value, candidates, dropped, top = True)
        if dropped and not candidates and not (isinstance(value, list) and not value):
            # JSON разобрался, но рамок нет: пробуем регулярку, вдруг рамки в другом виде
            regex_quads = [list(map(float, m.groups())) for m in QUAD.finditer(text)]
            if regex_quads:
                candidates = regex_quads
                status = "regex"
                issues.append("рамки извлечены регуляркой")

    if status is None:
        candidates = [list(map(float, m.groups())) for m in QUAD.finditer(text)]
        if candidates:
            status = "regex"
            issues.append(f"JSON не разобрался ({strict_error}), рамки извлечены регуляркой")

    if status is None:
        return {"detections": [], "status": "error", "issues": issues, "dropped": dropped,
                "truncated": truncated, "error": f"не удалось разобрать ответ: {strict_error}"}

    flat = [float(v) for c in candidates for v in c if _is_number(v)]
    if flat and max(flat) <= 1.0 and any(v != int(v) for v in flat):
        scale = 1
        issues.append("координаты в долях 0..1, а не 0..1000")

    detections = []
    for coordinates in candidates:
        box, reason, notes = validate_box(coordinates, scale)
        issues.extend(note for note in notes if note not in issues)
        if box is None:
            dropped.append({"raw": coordinates, "reason": reason})
        else:
            detections.append(box)

    if dropped:
        issues.append(f"выброшено рамок: {len(dropped)}")
    if status == "ok" and (dropped or any(i.startswith(("координаты", "одна рамка")) for i in issues)):
        status = "repaired"

    return {"detections": detections, "status": status, "issues": issues, "dropped": dropped,
            "truncated": truncated, "error": None}


def make_qwen_generate(model, processor, image, prompt):
    """Функция generate(settings) -> (raw_text, число новых токенов, остановилась ли по EOS, секунды)."""
    import torch

    eos = model.generation_config.eos_token_id
    eos = set(eos if isinstance(eos, (list, tuple)) else [eos])

    def generate(settings):
        messages = [{"role": "user", "content": [{"type": "image", "image": image}, {"type": "text", "text": prompt}]}]
        start = time.perf_counter()
        inputs = processor.apply_chat_template(
            messages,
            tokenize = True,
            add_generation_prompt = True,
            return_dict = True,
            return_tensors = "pt"
        ).to(model.device)
        with torch.no_grad():
            generated = model.generate(**inputs, **settings)
        elapsed = time.perf_counter() - start
        answer_ids = generated[0, inputs["input_ids"].shape[1]:]
        raw_text = processor.decode(answer_ids, skip_special_tokens = True).strip()
        stopped = len(answer_ids) > 0 and int(answer_ids[-1]) in eos
        return raw_text, int(len(answer_ids)), stopped, elapsed

    return generate


def run_with_retries(generate, attempts = RETRY_SETTINGS, scale = SCALE):
    """Генерация с повторами. generate(settings) -> (raw_text, n_tokens, stopped, seconds).

    Повтор делается, если ответ не разобрался (status == "error") или оборвался
    на лимите токенов. Берётся первая попытка без этих проблем; если таких нет,
    последняя разобранная (из оборванного ответа берутся только полные рамки);
    если не разобралась ни одна, строка остаётся с error.
    """
    log = []
    chosen = None
    for number, settings in enumerate(attempts, 1):
        raw_text, n_tokens, stopped, seconds = generate(settings)
        parsed = parse_qwen_boxes(raw_text, scale)
        hit_limit = not stopped and n_tokens >= settings["max_new_tokens"]
        retry = parsed["status"] == "error" or hit_limit or parsed["truncated"]
        log.append({"attempt": number, "settings": dict(settings), "seconds": seconds, "new_tokens": n_tokens,
                    "hit_token_limit": hit_limit, "raw_text": raw_text, "parse_status": parsed["status"],
                    "parse_issues": parsed["issues"], "dropped": parsed["dropped"],
                    "boxes": len(parsed["detections"]), "error": parsed["error"], "retry": retry})
        if not retry:
            chosen = (number, parsed)
            break

    if chosen is None:
        usable = [(entry["attempt"], parse_qwen_boxes(entry["raw_text"], scale)) for entry in log if entry["parse_status"] != "error"]
        chosen = usable[-1] if usable else (log[-1]["attempt"], parse_qwen_boxes(log[-1]["raw_text"], scale))

    number, parsed = chosen
    accepted = log[number - 1]
    issues = list(parsed["issues"])
    if accepted["hit_token_limit"] or parsed["truncated"]:
        issues.append("все попытки оборваны, взяты полные рамки из попытки %d" % number)

    return {
        "detections": parsed["detections"],
        "seconds": sum(entry["seconds"] for entry in log),
        "raw_text": accepted["raw_text"],
        "error": parsed["error"],
        "parse_status": parsed["status"],
        "parse_issues": issues,
        "accepted_attempt": number,
        "attempts": log,
    }
