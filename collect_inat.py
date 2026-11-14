#!/usr/bin/env python3
"""Сбор датасета с iNaturalist для финального проекта (детекция бабочек).

Порядок запуска:
  python collect_inat.py check        # проверить taxon_id: печатает названия таксонов и сколько фото доступно
  python collect_inat.py candidates   # кандидаты из API          -> data/candidates.csv
  python collect_inat.py download     # скачать, проверить, дедуп -> data/images/, data/thumbs/, data/downloaded.csv
  python collect_inat.py gallery      # страница для ручного отбора -> data/gallery.html
  python collect_inat.py finalize --review review.csv
                                      # итоговый список -> data/manifest.csv, data/tasks.tsv

Категория источника (source_group) это НЕ разметка: она нужна только для состава
выборки и для метрик по группам. Модели её не получают.
"""
import argparse
import csv
import hashlib
import io
import json
import math
import random
import sys
import time
from pathlib import Path

import requests
from PIL import Image, ImageOps

try:
    import imagehash
except ImportError:  # дедуп по perceptual hash необязателен, но очень желателен
    imagehash = None

API = "https://api.inaturalist.org/v1"
S3 = "https://inaturalist-open-data.s3.amazonaws.com/photos/{photo_id}/original.{ext}"
HEADERS = {"User-Agent": "butterfly-bbox-student-project/1.0"}

DATA = Path("data")
SEED = 2026
API_PAUSE = 1.1          # iNaturalist просит не чаще ~60 запросов в минуту
MAX_PER_USER = 3         # не больше 3 фото одного автора в группе: иначе 100 фото из одного сада
MIN_SIDE = 400           # минимальная короткая сторона картинки, px
PHASH_DIST = 6           # расстояние Хэмминга phash, ниже которого считаем фото почти-дублями

# Аннотация iNaturalist "Life Stage": term_id=1; значения: 2 = Adult, 4 = Pupa, 6 = Larva
COMMON = {"photos": "true", "photo_license": "cc0", "quality_grade": "research", "per_page": 200}
GROUPS = {
    # бабочки-имаго: основная положительная группа; из кандидатов вручную отмечаем сложные случаи
    "butterfly":        {"params": {"taxon_id": 47224, "term_id": 1, "term_value_id": 2},
                         "target": 250, "n_candidates": 600},
    # моли/ночные бабочки (Lepidoptera без Papilionoidea): главный источник ложных срабатываний
    "moth":             {"params": {"taxon_id": 47157, "without_taxon_id": 47224, "term_id": 1, "term_value_id": 2},
                         "target": 45, "n_candidates": 120},
    # гусеницы и куколки чешуекрылых: тот же таксон, но не взрослые особи
    "caterpillar_pupa": {"params": {"taxon_id": 47157, "term_id": 1, "term_value_id": "4,6"},
                         "target": 35, "n_candidates": 100},
    # другие летающие насекомые: стрекозы, перепончатокрылые, двукрылые, жуки
    "other_insect":     {"params": {"taxon_id": "47792,47201,47822,47208"},
                         "target": 35, "n_candidates": 100},
    # цветковые растения: фон без бабочек (а иногда и с бабочкой, это выяснит разметка)
    "plant":            {"params": {"taxon_id": 47125},
                         "target": 35, "n_candidates": 100},
}

# Кандидаты для экзаменов и пилота (режим --exam): не пересекаются с data/candidates.csv,
# поэтому не пересекаются и с датасетом. Нужны прежде всего сложные случаи для экзамена.
EXAM_GROUPS = {
    # спаривающиеся пары: поиск по описанию наблюдения
    "exam_mating":    {"params": {"taxon_id": 47224, "q": "mating", "search_on": "description"},
                       "target": 0, "n_candidates": 60},
    # скопления на влажной земле
    "exam_puddling":  {"params": {"taxon_id": 47224, "q": "puddling", "search_on": "description"},
                       "target": 0, "n_candidates": 40},
    # обычные бабочки-имаго: среди них ищем мелких, перекрытых и т.п.
    "exam_butterfly": {"params": {"taxon_id": 47224, "term_id": 1, "term_value_id": 2},
                       "target": 0, "n_candidates": 100},
}
ACTIVE_GROUPS = GROUPS
EXAM = False

CAND_FIELDS = ["photo_id", "observation_id", "observation_url", "api_url", "s3_url", "ext",
               "source_group", "taxon_id", "taxon_name", "user_login", "attribution",
               "license_code", "orig_width", "orig_height"]
DL_FIELDS = CAND_FIELDS + ["image_url", "file", "width", "height", "exif_orientation",
                           "sha256", "phash", "status", "reason"]


# ----------------------------------------------------------------- утилиты
def api_get(path, params):
    for attempt in range(5):
        try:
            r = requests.get(f"{API}/{path}", params=params, headers=HEADERS, timeout=60)
            if r.status_code == 429:          # слишком часто: ждём и повторяем
                time.sleep(30 * (attempt + 1))
                continue
            r.raise_for_status()
            time.sleep(API_PAUSE)
            return r.json()
        except requests.RequestException as e:
            print(f"  API error ({e}), retry {attempt + 1}/5", file=sys.stderr)
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"API {path} {params} не ответил после 5 попыток")


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def ext_of(url):
    return url.split("?")[0].rsplit(".", 1)[-1].lower()


# ----------------------------------------------------------------- check
def cmd_check(_):
    ids = set()
    for g in ACTIVE_GROUPS.values():
        for key in ("taxon_id", "without_taxon_id"):
            if key in g["params"]:
                ids.update(str(g["params"][key]).split(","))
    data = api_get(f"taxa/{','.join(sorted(ids))}", {})
    for t in data["results"]:
        print(f"  {t['id']:>7}  {t['rank']:<10} {t['name']}  ({t.get('preferred_common_name', '')})")
    print()
    for name, g in ACTIVE_GROUPS.items():
        total = api_get("observations", {**COMMON, **g["params"], "per_page": 0})["total_results"]
        print(f"  {name:<17} наблюдений с CC0-фото: {total:>8}   нужно кандидатов: {g['n_candidates']}")


# ----------------------------------------------------------------- candidates
def cmd_candidates(_):
    rng = random.Random(SEED + 1 if EXAM else SEED)
    rows, seen_photos = [], set()
    if EXAM:  # исключаем всех кандидатов основного датасета
        main = Path("data") / "candidates.csv"
        seen_photos = {int(r["photo_id"]) for r in read_csv(main)}
        print(f"исключаю {len(seen_photos)} фото из {main}")
    for name, g in ACTIVE_GROUPS.items():
        params = {**COMMON, **g["params"]}
        total = api_get("observations", {**params, "per_page": 0})["total_results"]
        # API отдаёт не больше 10000 результатов на запрос, то есть не больше 50 страниц по 200
        n_pages = max(1, min(math.ceil(total / 200), 10000 // 200))
        pages = list(range(1, n_pages + 1))
        rng.shuffle(pages)  # случайные страницы: разнообразие по времени загрузки, а не только свежие
        per_user, got = {}, []
        for page in pages:
            if len(got) >= g["n_candidates"]:
                break
            for obs in api_get("observations", {**params, "page": page})["results"]:
                if len(got) >= g["n_candidates"]:
                    break
                login = (obs.get("user") or {}).get("login", "")
                if per_user.get(login, 0) >= MAX_PER_USER:
                    continue
                # одно фото на наблюдение: несколько фото одного наблюдения почти дубли друг друга
                photo = next((p for p in obs.get("photos", []) if p.get("license_code") == "cc0"), None)
                if photo is None or photo["id"] in seen_photos:
                    continue
                dims = photo.get("original_dimensions") or {}
                if dims and min(dims.get("width", 0), dims.get("height", 0)) < MIN_SIDE:
                    continue
                api_url = photo["url"].replace("/square.", "/original.")
                ext = ext_of(api_url)
                taxon = obs.get("taxon") or {}
                got.append({
                    "photo_id": photo["id"], "observation_id": obs["id"],
                    "observation_url": obs.get("uri") or f"https://www.inaturalist.org/observations/{obs['id']}",
                    "api_url": api_url, "s3_url": S3.format(photo_id=photo["id"], ext=ext), "ext": ext,
                    "source_group": name, "taxon_id": taxon.get("id", ""), "taxon_name": taxon.get("name", ""),
                    "user_login": login, "attribution": photo.get("attribution", ""),
                    "license_code": photo["license_code"],
                    "orig_width": dims.get("width", ""), "orig_height": dims.get("height", ""),
                })
                seen_photos.add(photo["id"])
                per_user[login] = per_user.get(login, 0) + 1
        print(f"{name:<17} кандидатов: {len(got)} / {g['n_candidates']}  (всего в API: {total})")
        rows += got
    write_csv(DATA / "candidates.csv", rows, CAND_FIELDS)
    print(f"-> {DATA / 'candidates.csv'}: {len(rows)} строк")


# ----------------------------------------------------------------- download
def fetch(url):
    for attempt in range(3):
        try:
            r = requests.get(url, headers=HEADERS, timeout=120)  # без авторизации: так же, как у исполнителей
            if r.status_code == 200 and r.content:
                return r.content
            if r.status_code in (403, 404):
                return None
        except requests.RequestException:
            pass
        time.sleep(3 * (attempt + 1))
    return None


def cmd_download(_):
    rows = read_csv(DATA / "candidates.csv")
    img_dir, th_dir = DATA / "images", DATA / "thumbs"
    img_dir.mkdir(parents=True, exist_ok=True)
    th_dir.mkdir(parents=True, exist_ok=True)
    done = {r["photo_id"]: r for r in read_csv(DATA / "downloaded.csv")} if (DATA / "downloaded.csv").exists() else {}
    out = []
    for i, r in enumerate(rows, 1):
        if r["photo_id"] in done and done[r["photo_id"]]["status"] != "error":
            out.append(done[r["photo_id"]])  # уже скачано при прошлом запуске
            continue
        r = dict(r, status="ok", reason="")
        # сначала публичный S3 (эту же ссылку получат исполнители), потом ссылка из API
        content, used = None, ""
        for url in (r["s3_url"], r["api_url"]):
            content = fetch(url)
            if content:
                used = url
                break
        if content is None:
            out.append(dict(r, status="error", reason="download failed"))
            continue
        path = img_dir / f"{r['photo_id']}.{r['ext']}"
        path.write_bytes(content)
        try:
            Image.open(io.BytesIO(content)).verify()   # битый файл упадёт здесь
            img = Image.open(io.BytesIO(content))
            orientation = img.getexif().get(0x0112, 1)
            img = img.convert("RGB")
        except Exception as e:
            out.append(dict(r, status="error", reason=f"cannot open: {e}"))
            continue
        w, h = img.size
        r.update(image_url=used, file=str(path), width=w, height=h, exif_orientation=orientation,
                 sha256=hashlib.sha256(content).hexdigest(),
                 phash=str(imagehash.phash(img)) if imagehash else "")
        if min(w, h) < MIN_SIDE:
            r.update(status="drop", reason="too small")
        elif orientation != 1:
            # браузер (исполнители) повернёт картинку по EXIF, а PIL (модели) нет:
            # рамки разъедутся. Проще не брать такие фото, чем следить за этим везде.
            r.update(status="drop", reason=f"exif orientation {orientation}")
        thumb = ImageOps.contain(img, (512, 512))
        thumb.save(th_dir / f"{r['photo_id']}.jpg", quality=85)
        out.append(r)
        if i % 25 == 0:
            print(f"  {i}/{len(rows)}")
            write_csv(DATA / "downloaded.csv", out, DL_FIELDS)  # промежуточное сохранение

    # дедуп: точные копии по sha256, почти-копии по phash
    seen_sha, kept_hashes = {}, []
    for r in out:
        if r["status"] != "ok":
            continue
        if r["sha256"] in seen_sha:
            r.update(status="drop", reason=f"duplicate of {seen_sha[r['sha256']]}")
            continue
        seen_sha[r["sha256"]] = r["photo_id"]
        if imagehash and r["phash"]:
            h = imagehash.hex_to_hash(r["phash"])
            twin = next((pid for pid, h2 in kept_hashes if h - h2 <= PHASH_DIST), None)
            if twin:
                r.update(status="drop", reason=f"near-duplicate of {twin}")
                continue
            kept_hashes.append((r["photo_id"], h))
    write_csv(DATA / "downloaded.csv", out, DL_FIELDS)
    stat = {}
    for r in out:
        stat.setdefault(r["source_group"], {}).setdefault(r["status"], 0)
        stat[r["source_group"]][r["status"]] += 1
    for g, s in stat.items():
        print(f"{g:<17} {s}")
    print(f"-> {DATA / 'downloaded.csv'}  (причины отсева в колонке reason)")


# ----------------------------------------------------------------- gallery
GALLERY_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>Отбор фото</title>
<style>
body{font-family:sans-serif;margin:16px;background:#f4f4f4}
h2{margin-top:32px}
.grid{display:flex;flex-wrap:wrap;gap:10px}
.card{background:#fff;padding:6px;border-radius:6px;width:240px;font-size:12px;border:3px solid transparent}
.card img{width:240px;height:200px;object-fit:contain;background:#222;cursor:zoom-in}
.card.drop{opacity:.35;border-color:#c33}
.card.hard{border-color:#e90}
select{width:100%;margin-top:4px}
#bar{position:sticky;top:0;background:#fff;padding:8px;z-index:9;border-bottom:1px solid #ccc}
</style></head><body>
<div id="bar"><b>Отбор фото.</b> keep: оставить; drop: только технический брак и вне задачи (коллаж из нескольких кадров,
скриншот, рисунок, фото экрана); мелкая/размытая/спрятанная бабочка это НЕ drop, а сложный случай:
multi/small/occluded/camo/other_hard.
Клик по картинке открывает оригинал. <button onclick="exportCsv()">Скачать review.csv</button>
<span id="cnt"></span></div>
<div id="root"></div>
<script>
const DATA = __DATA__;
const OPTS = ["keep","drop","multi","small","occluded","camo","other_hard"];
let state = {};
const KEY = "__KEY__";
try { state = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch(e) {}
function save(){ try { localStorage.setItem(KEY, JSON.stringify(state)); } catch(e) {} count(); }
function count(){
  const c = {}; DATA.forEach(r => { const d = state[r.photo_id] || "keep"; c[d] = (c[d]||0)+1; });
  document.getElementById("cnt").textContent = " " + JSON.stringify(c);
}
const root = document.getElementById("root");
const groups = [...new Set(DATA.map(r => r.source_group))];
groups.forEach(g => {
  const rows = DATA.filter(r => r.source_group === g);
  root.insertAdjacentHTML("beforeend", `<h2>${g} (${rows.length})</h2>`);
  const grid = document.createElement("div"); grid.className = "grid"; root.appendChild(grid);
  rows.forEach(r => {
    const card = document.createElement("div"); card.className = "card";
    const v = state[r.photo_id] || "keep";
    card.innerHTML = `<a href="${r.file}" target="_blank"><img loading="lazy" src="thumbs/${r.photo_id}.jpg"></a>
      <div>${r.photo_id} · <a href="${r.observation_url}" target="_blank">obs</a> · <i>${r.taxon_name}</i></div>
      <select>${OPTS.map(o => `<option ${o===v?"selected":""}>${o}</option>`).join("")}</select>`;
    const paint = d => { card.className = "card" + (d==="drop" ? " drop" : (d==="keep" ? "" : " hard")); };
    paint(v);
    card.querySelector("select").onchange = e => { state[r.photo_id] = e.target.value; paint(e.target.value); save(); };
    grid.appendChild(card);
  });
});
count();
function exportCsv(){
  const lines = ["photo_id,decision"].concat(DATA.map(r => r.photo_id + "," + (state[r.photo_id] || "keep")));
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([lines.join("\\n")], {type: "text/csv"}));
  a.download = "review.csv"; a.click();
}
</script></body></html>"""


def cmd_gallery(_):
    rows = [r for r in read_csv(DATA / "downloaded.csv") if r["status"] == "ok"]
    items = [{"photo_id": r["photo_id"], "source_group": r["source_group"], "taxon_name": r["taxon_name"],
              "observation_url": r["observation_url"],
              "file": Path(r["file"]).relative_to(DATA).as_posix()} for r in rows]
    key = "inat_review" if DATA == Path("data") else "inat_review_" + DATA.as_posix()
    html = GALLERY_HTML.replace("__DATA__", json.dumps(items, ensure_ascii=False)).replace("__KEY__", key)
    (DATA / "gallery.html").write_text(html, encoding="utf-8")
    print(f"-> {DATA / 'gallery.html'}: {len(items)} фото. Откройте в браузере, отметьте, нажмите 'Скачать review.csv'.")


# ----------------------------------------------------------------- finalize
def cmd_finalize(args):
    rng = random.Random(SEED)
    rows = [r for r in read_csv(DATA / "downloaded.csv") if r["status"] == "ok"]
    decisions = {r["photo_id"]: r["decision"] for r in read_csv(args.review)}
    final = []
    for name, g in GROUPS.items():
        pool = [dict(r, hard_tag="") for r in rows
                if r["source_group"] == name and decisions.get(r["photo_id"], "keep") != "drop"]
        for r in pool:
            d = decisions.get(r["photo_id"], "keep")
            r["hard_tag"] = "" if d == "keep" else d
        hard = [r for r in pool if r["hard_tag"]]
        easy = [r for r in pool if not r["hard_tag"]]
        rng.shuffle(hard)
        rng.shuffle(easy)
        chosen = (hard + easy)[: g["target"]]  # сложные случаи берём все, остальное добираем случайно
        print(f"{name:<17} выбрано {len(chosen):>3} / {g['target']}  (из них сложных: {sum(bool(r['hard_tag']) for r in chosen)})")
        if len(chosen) < g["target"]:
            print(f"   ! не хватает {g['target'] - len(chosen)}: увеличьте n_candidates и перезапустите candidates/download")
        for r in chosen:
            r["source"] = "random"
        final += chosen

    # Моли стали позитивами (уточнение преподавателя: размечаем всех взрослых чешуекрылых).
    # Теги для молей ставились отдельно (--moth-review); перевыбираем только группу moth:
    # сначала все сложные, остальное добираем из уже выбранных простых. Другие группы не трогаем.
    if args.moth_review:
        mdec = {r["photo_id"]: r["decision"] for r in read_csv(args.moth_review)}
        target = GROUPS["moth"]["target"]
        pool = sorted((r for r in rows if r["source_group"] == "moth" and mdec.get(r["photo_id"], "keep") != "drop"),
                      key=lambda r: int(r["photo_id"]))
        current = {r["photo_id"] for r in final if r["source_group"] == "moth"}
        hard = [r for r in pool if mdec.get(r["photo_id"], "keep") != "keep"][:target]
        easy_cur = [r for r in pool if mdec.get(r["photo_id"], "keep") == "keep" and r["photo_id"] in current]
        easy_new = [r for r in pool if mdec.get(r["photo_id"], "keep") == "keep" and r["photo_id"] not in current]
        rng_m = random.Random(SEED + 3)
        need = target - len(hard)
        easy = rng_m.sample(easy_cur, min(need, len(easy_cur)))
        if len(easy) < need:
            easy += rng_m.sample(easy_new, need - len(easy))
        moths = [dict(r, hard_tag=mdec.get(r["photo_id"], "keep").replace("keep", ""), source="random")
                 for r in hard + easy]
        final = [r for r in final if r["source_group"] != "moth"] + moths
        print(f"moth: перевыбор по {args.moth_review}: сложных {len(hard)}, простых {len(easy)}")

    # Замена части small на multi из целевого поиска (data/exam): multi в случайной выборке редки,
    # а small в избытке. Число бабочек и число сложных случаев при этом не меняется.
    if args.swap_small_for_multi:
        n = args.swap_small_for_multi
        exam_dl = [r for r in read_csv(DATA / "exam" / "downloaded.csv") if r["status"] == "ok"]
        exam_dec = {r["photo_id"]: r["decision"] for r in read_csv(args.exam_review)}
        multi = sorted((r for r in exam_dl if exam_dec.get(r["photo_id"]) == "multi"),
                       key=lambda r: int(r["photo_id"]))
        small = sorted((r for r in final if r["source_group"] == "butterfly" and r["hard_tag"] == "small"),
                       key=lambda r: int(r["photo_id"]))
        if len(multi) < n or len(small) < n:
            sys.exit(f"не хватает фото для замены: multi {len(multi)}, small {len(small)}, нужно {n}")
        rng_swap = random.Random(SEED + 2)
        drop_ids = {r["photo_id"] for r in rng_swap.sample(small, n)}
        added = rng_swap.sample(multi, n)
        final = [r for r in final if r["photo_id"] not in drop_ids]
        queries = {name: g["params"].get("q", "random") for name, g in EXAM_GROUPS.items()}
        for r in added:
            final.append(dict(r, source_group="butterfly", hard_tag="multi",
                              source=f"q={queries[r['source_group']]}" if queries[r["source_group"]] != "random" else "random_extra"))
        print(f"замена: -{n} small, +{n} multi из {args.exam_review}")

    assert all(r["license_code"] == "cc0" for r in final)
    assert len({r["photo_id"] for r in final}) == len(final)
    final.sort(key=lambda r: int(r["photo_id"]))
    fields = ["photo_id", "observation_id", "observation_url", "image_url", "source_group", "hard_tag",
              "source", "taxon_id", "taxon_name", "user_login", "attribution", "license_code",
              "width", "height", "sha256", "file"]
    write_csv(DATA / "manifest.csv", final, fields)
    for g in ("butterfly", "moth"):
        tags = {}
        for r in final:
            if r["source_group"] == g:
                tags[r["hard_tag"] or "keep"] = tags.get(r["hard_tag"] or "keep", 0) + 1
        print(f"{g} по тегам: {tags}")
    # задания для Яндекс Заданий: перемешиваем, чтобы группы не шли подряд
    tasks = final[:]
    rng.shuffle(tasks)
    with open(DATA / "tasks.tsv", "w", encoding="utf-8") as f:
        f.write("INPUT:image\tINPUT:photo_id\n")
        for r in tasks:
            f.write(f"{r['image_url']}\t{r['photo_id']}\n")
    digest = hashlib.sha256((DATA / "manifest.csv").read_bytes()).hexdigest()
    (DATA / "manifest.sha256").write_text(f"{digest}  manifest.csv\n")
    print(f"-> {DATA / 'manifest.csv'} ({len(final)} фото), {DATA / 'tasks.tsv'}, sha256 {digest[:16]}...")


def cmd_pool(args):
    """Пул для экзаменов и пилота: всё, кроме drop, с тегами и ссылками -> <data>/pool.csv."""
    rows = [r for r in read_csv(DATA / "downloaded.csv") if r["status"] == "ok"]
    decisions = {r["photo_id"]: r["decision"] for r in read_csv(args.review)}
    in_manifest = set()
    if (Path("data") / "manifest.csv").exists():
        in_manifest = {r["photo_id"] for r in read_csv(Path("data") / "manifest.csv")}
    pool = []
    for r in rows:
        d = decisions.get(r["photo_id"], "keep")
        if d == "drop" or r["photo_id"] in in_manifest:
            continue
        pool.append(dict(r, hard_tag="" if d == "keep" else d))
    fields = ["photo_id", "observation_url", "image_url", "source_group", "hard_tag",
              "taxon_name", "user_login", "attribution", "license_code", "width", "height", "sha256"]
    write_csv(DATA / "pool.csv", pool, fields)
    c = {}
    for r in pool:
        c[r["hard_tag"] or "keep"] = c.get(r["hard_tag"] or "keep", 0) + 1
    print(f"-> {DATA / 'pool.csv'}: {len(pool)} фото {c}")


def main():
    global DATA, ACTIVE_GROUPS, EXAM
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--exam", action="store_true",
                   help="кандидаты для экзаменов и пилота в data/exam/ (не пересекаются с датасетом)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("candidates")
    sub.add_parser("download")
    sub.add_parser("gallery")
    f = sub.add_parser("finalize")
    f.add_argument("--review", required=True, help="review.csv, скачанный из gallery.html")
    f.add_argument("--swap-small-for-multi", type=int, default=0,
                   help="заменить N фото small на N фото multi из data/exam (целевой поиск)")
    f.add_argument("--moth-review", default="",
                   help="отдельные теги для молей (моли теперь позитивы); перевыбирает только группу moth")
    f.add_argument("--exam-review", default="data/exam/review.csv",
                   help="review.csv экзаменационной галереи (для --swap-small-for-multi)")
    pl = sub.add_parser("pool")
    pl.add_argument("--review", required=True, help="review.csv, скачанный из gallery.html")
    args = p.parse_args()
    if args.exam:
        EXAM, ACTIVE_GROUPS, DATA = True, EXAM_GROUPS, Path("data") / "exam"
        if args.cmd == "finalize":
            sys.exit("finalize в режиме --exam не нужен: используйте pool")
    {"check": cmd_check, "candidates": cmd_candidates, "download": cmd_download,
     "gallery": cmd_gallery, "finalize": cmd_finalize, "pool": cmd_pool}[args.cmd](args)


if __name__ == "__main__":
    main()
