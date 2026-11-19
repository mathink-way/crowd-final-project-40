# crowd-final-project-40

Финальный проект курса "Сбор и разметка данных для машинного обучения" (F26), команда 40.

Задача: собрать датасет, разметить бабочек рамками в Яндекс Заданиях (bbox + review), собрать golden set, сравнить Grounding DINO tiny, OWLv2 base и Qwen3-VL-2B-Instruct и отправить предсказания лучшей модели на закрытый экзаменационный набор в Контест.

Условие: [docs/task.md](docs/task.md), [docs/task.pdf](docs/task.pdf) (обновлённая версия с уточнением: размечаются все взрослые чешуекрылые, дневные и ночные, т.е. включая молей).

## Итог

| Этап | Результат | Где |
|---|---|---|
| Датасет | 400 фото iNaturalist (CC0), 294 с бабочками, 106 без | `data/manifest.csv` |
| Разметка | bbox: 11 допущенных из 18 сдавших экзамен; review с перекрытием 3; 2 переразметки и второй review | `bbox/admission.md` |
| Golden set | 400 фото, 419 рамок; журнал всех правок команды (127 записей) | `data/golden/` |
| Выборочная проверка | 40 случайных принятых толпой фото: 3 существенные ошибки (7,5%, 95% интервал Уилсона 2,6-19,9%) | `review/spotcheck_result.csv` |
| Расходы | 424,84 ₽ с комиссией из 850 ₽ бюджета, без доп. бюджета | `bbox/admission.md`, раздел "Расходы" |
| Лидерборд | Qwen3-VL-2B: F1@0.5 = 0,847 на golden set | `predictions/leaderboard.csv` |
| Контест | посылка Qwen3-VL-2B, 10 / 10 (F1@0.5 >= 0,70 на скрытом эталоне) | `contest/` |

## Как устроен пайплайн

```
iNaturalist API -> ручной отбор -> 400 фото (data/manifest.csv)
   -> bbox (проект 11746): обучение -> экзамен -> ручная проверка -> навык допуска -> основной пул с контрольными
   -> review (проект 11840): экзамен ревьюеров -> 3 вердикта на ответ -> accept / rework / manual
   -> переразметка rework + второй review -> ручной разбор командой -> выборочная проверка 40 фото
   -> golden set (data/golden/golden.jsonl)
   -> 3 модели на всех 400 фото -> лидерборд -> Qwen3-VL-2B -> Контест
```

## Датасет

400 фотографий с iNaturalist, только CC0.

| Группа источника | Фото | Сложных | Ожидаемо |
| --- | ---: | ---: | --- |
| `butterfly` (дневные бабочки, Papilionoidea) | 250 | 148 | с бабочками |
| `moth` (остальные чешуекрылые) | 45 | 29 | с бабочками |
| `caterpillar_pupa` (гусеницы и куколки) | 35 | | без бабочек |
| `other_insect` (стрекозы, перепончатокрылые, двукрылые, жуки) | 35 | | без бабочек |
| `plant` (цветковые растения) | 35 | | без бабочек |

Теги сложности (`hard_tag`), бабочки / моли: `small` 75 / 17, `multi` 43 / 1, `occluded` 13 / 4, `other_hard` 10 / 5, `camo` 7 / 2.

Группа источника и теги сложности не являются разметкой: наличие и положение бабочек определяются только по итоговой разметке (golden set). Моделям эти поля не передаются.

### Критерии ручного отбора

- `drop`: технический брак или вне задачи: коллаж, скриншот, рисунок, фото экрана, коллекционный экземпляр (расправленный на подложке, с линейкой), водяной знак с копирайтом.
- Отсутствие бабочки не причина для `drop`.
- Сложный случай: первый подходящий тег по порядку `multi` (2 и больше бабочек), `small` (рамка меньше ~5% площади кадра), `occluded` (заметную часть закрывает объект перед бабочкой или край кадра), `camo` (сливается с фоном), `other_hard` (размыта сама бабочка, необычный ракурс, блики, съёмка через стекло).

## Разметка в Яндекс Заданиях

Подробный журнал со всеми решениями, датами, пулами и расходами: [bbox/admission.md](bbox/admission.md).

- **Проект bbox 11746.** Пилот 6863867, обучение 6863787 (навык 21335, порог 80%), экзамен 6863654 (11 фото, ручная проверка, порог 100% верных фото, навык допуска 21328), основной пул 6863578 (3 фото + 1 контрольное на странице, проверка контрольных по IoU >= 0,5 внешним сервером), переразметки 6868447 (ответы W16/W03 после снятия контроля) и 6868999 (фото с решением rework).
- **Проект review 11840.** Экзамен ревьюеров 6867758, основной review 6867759 и второй review 6868998: перекрытие 3, 9 фото + 1 контрольное на странице, ревьюеры не проверяют свою разметку.
- **Агрегация review** (`review/aggregate.py`): 3 из 3 "ок" -> accept, 2 и больше "ошибка" -> rework, иначе manual. Вердикты ревьюера R23 исключены (`review/golden_lib.py`, `EXCLUDED_REVIEWERS`).
- **Настройки** проектов, пулов, навыков и инструкции исполнителям: `settings/` (выгрузка `python export_settings.py`).
- **Исходные ответы** исполнителей и ревьюеров, анонимизированы (W01.., P01.., R1..): `bbox/raw/`, `review/raw/` (выгрузка `python bbox/export_raw.py`).

## Golden set

`data/golden/golden.jsonl`: одна строка на фото, `boxes` в долях от 0 до 1, `source` и ссылка на ответ-основу. Сборка: `python review/build_golden.py`, порядок шагов в [bbox/admission.md](bbox/admission.md), раздел "Сборка golden set".

| Источник | Фото |
|---|---:|
| `crowd_accepted`: review принял ответ толпы 3 из 3 | 299 |
| `crowd_rework+team_check`: ответ переразметки, команда приняла как есть | 23 |
| `team_fix`: рамки решила команда (manual, моли, исправленные rework, исправления выборочной проверки) | 78 |

Правила ручного разбора и инструмент: [review/MANUAL.md](review/MANUAL.md), `review/manual_tool.html`. Решения команды: `review/manual_decisions_a.csv`, `review/manual_decisions_b.csv`, `review/spotcheck_decisions_1.csv`, `review/spotcheck_decisions_2.csv`. Каждое отличие golden set от ответа толпы с причиной и автором решения: `data/golden/corrections_log.csv`.

Выборочная проверка (`python review/spotcheck.py sample` / `score`): 40 случайных фото из `crowd_accepted` (seed 20261118). Подтверждено 25, исправлено 15. Существенных ошибок, которые меняют сопоставление при IoU 0,5, три: две пары бабочек в одной рамке и пропущенная моль. Остальные 12 исправлений: подвинутые границы.

## Модели и лидерборд

Все модели запускаются на всех 400 фото, метрики считаются по golden set: `evaluation/models_eval.ipynb` (Colab, T4), метрики `evaluation/leaderboard.py`. Object F1 при IoU 0,5 (основная) и 0,75, максимальное паросочетание внутри фото, TP/FP/FN суммируются по набору; отдельно считаются ложные срабатывания на 106 фото без бабочек.

| Модель | Порог | Precision@0.5 | Recall@0.5 | F1@0.5 | F1@0.75 | Фото без бабочек с FP | с / фото |
|---|---:|---:|---:|---:|---:|---:|---:|
| Qwen3-VL-2B-Instruct | | 0,834 | 0,862 | **0,847** | 0,700 | 8 | 3,58 |
| OWLv2 base | 0,40 | 0,838 | 0,716 | 0,772 | 0,551 | 23 | 0,97 |
| Grounding DINO tiny | 0,05 | 0,787 | 0,442 | 0,566 | 0,498 | 36 | 0,49 |

| Файл | Содержимое |
|---|---|
| `predictions/<модель>.jsonl` | предсказания на 400 фото со score и временем |
| `predictions/leaderboard.csv` | итоговая таблица при лучшем пороге |
| `predictions/leaderboard_groups.csv` | те же метрики по группам источника и тегам сложности |
| `predictions/thresholds.csv` | эксперимент с одним фактором: перебор порога score для Grounding DINO и OWLv2 на тех же предсказаниях |
| `predictions/errors_log.md` | журнал технических ошибок Qwen (8 неразобранных ответов в первом прогоне), их причины и перезапуск |
| `predictions/qwen3_vl_2b.v1.jsonl` | первый прогон Qwen, на который ссылается журнал ошибок |

Разбор ответов Qwen и повторные попытки: `evaluation/qwen_parser.py`; перезапуск только упавших фото: `evaluation/rerun_qwen_failed.py`.

## Контест

`contest/dataset.jsonl`: экзаменационный набор преподавателя (400 фото, эталона нет, с нашим датасетом не пересекается). Отправлена `contest/contest_submission.jsonl`, 10 / 10. Код, версия модели, запрос и настройки прогона: [contest/README.md](contest/README.md), `contest/exam_inference.ipynb`, `contest/contest_run_config.json`, сырой лог `contest/contest_qwen_log.jsonl`.

## Структура

```
docs/              условие задания
collect_inat.py    сбор датасета с iNaturalist
data/              датасет: manifest.csv, ручной отбор, задания для bbox
data/exam/         отдельные фото для экзаменов и пилота (не пересекаются с датасетом)
data/pilot/        выборка пилота и эталон для него (make_pilot_tsv.py)
data/golden/       golden set и журнал правок
yt_api.py          общий клиент API Яндекс Заданий и анонимизация (для скриптов bbox/ и review/)
export_settings.py выгрузка настроек проектов и пулов -> settings/
settings/          настройки проектов, пулов, навыков, инструкции исполнителям
bbox/              допуск исполнителей, экзамен, переразметки, выгрузка ответов
  admission.md       журнал разметки: допуск, инциденты, review, golden set, расходы
  grade_exam.py      проверка экзамена bbox по эталону exam_reference.json
  set_min_golden_0.py, relabel.py, rework.py  изменение настроек и создание пулов (dry-run по умолчанию)
  raw/               анонимизированные ответы bbox
review/            агрегация review, ручной разбор, выборочная проверка, сборка golden set
  raw/               анонимизированные вердикты review
evaluation/        запуск моделей, разбор ответов Qwen, метрики
predictions/       предсказания моделей и лидерборд
contest/           экзаменационный набор и посылка в Контест
```

Скрипты, которые создают пулы или меняют настройки, без флагов `--create` / `--open` / `--apply` ничего не меняют. Им нужен токен `YANDEX_TASKS_TOKEN` в окружении или в `.env` (файл в `.gitignore`). Выгрузки API с настоящими id исполнителей в репозиторий не кладутся.

## Воспроизведение

### Сбор датасета

Окружение:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

1. Основные кандидаты:

```bash
python collect_inat.py check        # названия таксонов и число доступных наблюдений по группам
python collect_inat.py candidates   # кандидаты из API -> data/candidates.csv
python collect_inat.py download     # скачивание, проверка, дедуп -> data/images/, data/thumbs/, data/downloaded.csv
python collect_inat.py gallery      # data/gallery.html для ручного отбора -> data/review.csv
```

2. Кандидаты для экзаменов и пилота (не пересекаются с `data/candidates.csv`; группы: спаривающиеся пары, скопления на влажной земле, обычные бабочки):

```bash
python collect_inat.py --exam candidates
python collect_inat.py --exam download
python collect_inat.py --exam gallery          # data/exam/gallery.html -> data/exam/review.csv
```

3. Итоговый список и пул для экзамена:

```bash
python collect_inat.py finalize --review data/review.csv --moth-review data/moth_review.csv --swap-small-for-multi 25
                                               # -> data/manifest.csv, data/manifest.sha256, data/tasks.tsv
python collect_inat.py --exam pool --review data/exam/review.csv
                                               # -> data/exam/pool.csv (без фото из manifest.csv)
```

Ручной отбор: открыть галерею в браузере, проставить решения, нажать "Скачать review.csv", положить файл по указанному пути.

Опции `finalize`:

- `--moth-review data/moth_review.csv`: по уточнению преподавателя моли тоже размечаются, поэтому стали позитивами. Для 120 кандидатов-молей сложные случаи отмечены отдельно, и группа `moth` перевыбрана: сначала сложные, остальное из ранее выбранных. Остальные группы не меняются.
- `--swap-small-for-multi 25`: в случайной выборке фото с несколькими бабочками редки (18 из 250), а мелких много (100 из 250). Поэтому 25 случайных `small` заменяются на 25 случайных `multi` из целевого поиска (`data/exam`, запросы "mating" и "puddling"). Число бабочек и сложных случаев не меняется; происхождение записано в колонке `source`.

Если `finalize` сообщает о нехватке фото в группе: увеличить `n_candidates` в `GROUPS` и повторить шаги. `download` можно перезапускать: уже скачанные фото повторно не загружаются.

### Файлы датасета

| Файл | Содержимое |
| --- | --- |
| `data/candidates.csv` | кандидаты из API |
| `data/downloaded.csv` | результат скачивания и проверки, причина отсева в колонке `reason` |
| `data/review.csv` | решения ручного отбора |
| `data/moth_review.csv` | решения ручного отбора для молей (после уточнения условия) |
| `data/manifest.csv` | итоговый список: ссылки, автор, лицензия, группа источника, тег сложности, источник (`source`), sha256 |
| `data/manifest.sha256` | хеш `manifest.csv` |
| `data/tasks.tsv` | задания для проекта bbox в Яндекс Заданиях (порядок перемешан) |
| `data/exam/candidates.csv`, `data/exam/downloaded.csv`, `data/exam/review.csv` | то же для экзаменационных кандидатов |
| `data/exam/pool.csv` | фото бабочек для экзамена и пилота с тегами |

Фото без бабочек и моли для экзамена: `data/candidates.csv`, группы кроме `butterfly`, не вошедшие в `data/manifest.csv`.

### Модели и Контест

Ноутбуки рассчитаны на Colab с GPU (T4): `evaluation/models_eval.ipynb` для лидерборда, `contest/exam_inference.ipynb` для посылки. Рядом с ноутбуком положить `evaluation/qwen_parser.py` и `evaluation/leaderboard.py`, для лидерборда ещё `data/manifest.csv` и `data/golden/golden.jsonl`. Версии пакетов: `requirements-models.txt` (посылка сделана на transformers 5.23.0, torch 2.14.1+cu130).

Лидерборд по сохранённым предсказаниям без GPU:

```bash
python evaluation/leaderboard.py
```

### Разметка и golden set

Скрипты в `bbox/` и `review/` читают API Яндекс Заданий только на чтение, кроме явных режимов создания пулов. Golden set собирается без сети из файлов репозитория:

```bash
python review/aggregate.py --pool 6868998 --out review/decisions_6868998.csv
python review/spotcheck.py score
python review/build_golden.py
```

## Лицензия данных

Используются только фотографии с лицензией CC0 (проверяется `license_code` каждой фотографии). Авторство и ссылки на наблюдения сохранены в `data/manifest.csv`.
