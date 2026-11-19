"""Повторный запуск Qwen3-VL-2B только на фото, где в predictions/qwen3_vl_2b.jsonl error != null.

Настройки первой попытки совпадают с evaluation/models_eval.ipynb (тот же запрос, float16,
жадная генерация, max_new_tokens = 256); повторы и разбор ответа - из qwen_parser.py.
Изображения берутся из локальных файлов manifest.csv (сверяются по sha256) или по image_url.

    python evaluation/rerun_qwen_failed.py --out predictions/qwen_rerun.json
"""

import argparse
import hashlib
import io
import json
import sys
import time
from pathlib import Path

import pandas as pd
import requests
import torch
from PIL import Image
from transformers import AutoProcessor, Qwen3VLForConditionalGeneration

sys.path.insert(0, str(Path(__file__).resolve().parent))
from qwen_parser import RETRY_SETTINGS, make_qwen_generate, run_with_retries  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MODEL_ID = "Qwen/Qwen3-VL-2B-Instruct"
PROMPT = ("Find every adult butterfly and moth in this image. Ignore caterpillars, pupae and other insects. CRUSIALLY! Return ONLY a JSON array of boxes"
          "on format [[x1,y1,x2,y2], ...]. Coordinates are integers from 0 to 1000 relative to the full image width and height, origin at top left. "
          "Return [] if there are none.")


def load_image(photo):
    path = ROOT / photo.file
    if path.exists():
        content = path.read_bytes()
        source = str(photo.file)
    else:
        content = requests.get(photo.image_url, timeout = 120).content
        source = photo.image_url
    if hashlib.sha256(content).hexdigest() != photo.sha256:
        raise ValueError(f"sha256 не совпадает для {photo.photo_id}")
    return Image.open(io.BytesIO(content)).convert("RGB"), source


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--predictions", default = str(ROOT / "predictions/qwen3_vl_2b.jsonl"))
    parser.add_argument("--out", required = True)
    parser.add_argument("--ids", nargs = "*", help = "по умолчанию все строки с error")
    args = parser.parse_args()

    rows = [json.loads(line) for line in open(args.predictions)]
    ids = args.ids or [row["photo_id"] for row in rows if row["error"] is not None]
    manifest = pd.read_csv(ROOT / "data/manifest.csv", dtype = {"photo_id": str}).set_index("photo_id")

    device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    processor = AutoProcessor.from_pretrained(MODEL_ID)
    model = Qwen3VLForConditionalGeneration.from_pretrained(MODEL_ID, dtype = torch.float16).to(device).eval()
    environment = {"device": device, "torch": torch.__version__, "transformers": __import__("transformers").__version__,
                   "model_id": MODEL_ID, "dtype": "float16", "retry_settings": list(RETRY_SETTINGS)}
    print(environment, flush = True)

    results = []
    for photo_id in ids:
        photo = manifest.loc[photo_id]
        photo.photo_id = photo_id
        image, source = load_image(photo)
        started = time.perf_counter()
        result = run_with_retries(make_qwen_generate(model, processor, image, PROMPT))
        result.update({"photo_id": photo_id, "image_source": source, "wall_seconds": time.perf_counter() - started})
        results.append(result)
        print(photo_id, result["parse_status"], "attempt", result["accepted_attempt"], "of", len(result["attempts"]),
              "boxes", len(result["detections"]), "error", result["error"], flush = True)
        for entry in result["attempts"]:
            print("   ", entry["attempt"], entry["settings"], entry["new_tokens"], "tokens", entry["parse_status"],
                  repr(entry["raw_text"][:120]), flush = True)

    Path(args.out).write_text(json.dumps({"environment": environment, "results": results}, ensure_ascii = False, indent = 1))
    print("Сохранено в", args.out)


if __name__ == "__main__":
    main()
