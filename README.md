# crowd-final-project-40

Финальный проект курса "Сбор и разметка данных для машинного обучения" (F26), команда 40.

Задача: разметка бабочек рамками в Яндекс Заданиях (bbox + review), golden set, сравнение моделей Grounding DINO tiny, OWLv2 base, Qwen3-VL-2B-Instruct.

Условие: [docs/task.md](docs/task.md), [docs/task.pdf](docs/task.pdf) (обновлённая версия с уточнением: размечаются все взрослые чешуекрылые, включая молей).

## Структура

```
collect_inat.py     сбор датасета с iNaturalist
requirements.txt    зависимости
docs/               условие задания
data/               результаты сбора (images/, thumbs/, gallery.html не коммитятся)
```

## Сбор датасета

Окружение:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Запуск по шагам:

```bash
python collect_inat.py check        # названия таксонов и число доступных наблюдений по группам
python collect_inat.py candidates   # кандидаты из API -> data/candidates.csv
python collect_inat.py download     # скачивание, проверка, дедуп -> data/images/, data/thumbs/, data/downloaded.csv
python collect_inat.py gallery      # data/gallery.html для ручного отбора
python collect_inat.py finalize --review data/review.csv --moth-review data/moth_review.csv --swap-small-for-multi 25
                                    # итоговый список -> data/manifest.csv, data/manifest.sha256, data/tasks.tsv
```

`--moth-review data/moth_review.csv`: по уточнению преподавателя размечаются все взрослые чешуекрылые, включая молей ("бабочки обывателя"), поэтому моли стали позитивами. Для 120 кандидатов-молей сложные случаи отмечены отдельно (`data/moth_review.csv`), и группа `moth` перевыбрана: сначала сложные, остальное из ранее выбранных. Остальные группы не меняются.

`--swap-small-for-multi 25`: в случайной выборке фото с несколькими бабочками редки (18 из 250), а мелких бабочек много (100 из 250). Поэтому 25 случайных `small` заменяются на 25 случайных `multi` из целевого поиска (`data/exam`, запросы "mating" и "puddling"). Число бабочек и сложных случаев не меняется; происхождение фото записано в колонке `source` манифеста. Команду `finalize` нужно запускать после `--exam` шагов (см. ниже).

Ручной отбор: открыть `data/gallery.html` в браузере, проставить решения, нажать "Скачать review.csv", положить файл в `data/review.csv`.

Если `finalize` сообщает о нехватке фото в группе: увеличить `n_candidates` в `GROUPS` и повторить `candidates`, `download`, `gallery`, `finalize`.

`download` можно перезапускать: уже скачанные фото повторно не загружаются.

Выходные файлы:

| Файл | Содержимое |
| --- | --- |
| `data/candidates.csv` | кандидаты из API |
| `data/downloaded.csv` | результат скачивания и проверки, причина отсева в колонке `reason` |
| `data/review.csv` | решения ручного отбора |
| `data/manifest.csv` | итоговый список фото: ссылки, автор, лицензия, группа источника, тег сложности, sha256 |
| `data/manifest.sha256` | хеш `manifest.csv` |
| `data/tasks.tsv` | задания для проекта bbox в Яндекс Заданиях |

Группа источника (`source_group`) не является разметкой и моделям не передаётся.

## Фото для экзаменов и пилота

Отдельные кандидаты в `data/exam/`, не пересекаются с `data/candidates.csv` (а значит, и с датасетом). Группы: спаривающиеся пары, скопления на влажной земле, обычные бабочки.

```bash
python collect_inat.py --exam check
python collect_inat.py --exam candidates
python collect_inat.py --exam download
python collect_inat.py --exam gallery          # data/exam/gallery.html -> data/exam/review.csv
python collect_inat.py --exam pool --review data/exam/review.csv
                                               # -> data/exam/pool.csv
```

Для негативов (моли, гусеницы, насекомые, растения) в экзамене используются фото из `data/candidates.csv`, не вошедшие в `data/manifest.csv`.

## Лицензия данных

Используются только фотографии с лицензией CC0 (проверяется `license_code` каждой фотографии). Авторство и ссылки на наблюдения сохранены в `data/manifest.csv`.
