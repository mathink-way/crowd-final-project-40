# Посылка в Яндекс Контест

Итоговая модель: Qwen3-VL-2B-Instruct (лучшая по F1@0.5 на golden set, см. `predictions/leaderboard.csv`).

| Файл | Что это |
|---|---|
| `dataset.jsonl` | экзаменационный датасет преподавателя (400 фото) |
| `submission-template.jsonl` | шаблон посылки |
| `exam_inference.ipynb` | ноутбук инференса на экзаменационном датасете |
| `contest_submission.jsonl` | отправленная посылка |
| `contest_run_config.json` | конфигурация прогона: модель, dtype, промпт, попытки, NMS, версии, GPU |
| `contest_qwen_log.jsonl` | сырой лог прогона: ответы модели по каждой попытке |

## Прогон

- Colab, Tesla T4, `torch.float16`, transformers 5.23.0.
- Разбор ответа и повторы из `evaluation/qwen_parser.py`: до 3 попыток (256 токенов; 1024; 1024 и `no_repeat_ngram_size = 20`), повтор только если ответ не разобрался или оборвался. NMS с IoU 0.8, как в `evaluation/leaderboard.py`.
- Итог: 400 фото, ошибок 0, перезапусков 0. 399 ответов разобрались с первой попытки, 1 ответ в формате `bbox_2d` разобран парсером. Ручных правок предсказаний нет.

## Отличие от прогона на golden set

Модель, dtype, попытки и NMS те же. Промпт отличается формулировкой: на golden set стоял промпт из `evaluation/models_eval.ipynb` со словом "CRUSIALLY!" и опечаткой "boxeson format" (склеились строки), в Контесте "boxes in the format" без "CRUSIALLY!". Смысл инструкции тот же, но метрики на golden set формально посчитаны для первой версии промпта.
