# crowd-final-project-40

Финальный проект курса "Сбор и разметка данных для машинного обучения" (F26), команда 40.

Задача: разметка бабочек рамками в Яндекс Заданиях (bbox + review), golden set, сравнение моделей Grounding DINO tiny, OWLv2 base, Qwen3-VL-2B-Instruct.

Условие: [docs/task.md](docs/task.md), [docs/task.pdf](docs/task.pdf) (обновлённая версия с уточнением: размечаются все взрослые чешуекрылые, дневные и ночные, т.е. включая молей).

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

## Структура

```
collect_inat.py     сбор датасета с iNaturalist
requirements.txt    зависимости
docs/               условие задания
data/               основной датасет
data/exam/          отдельные фото для экзаменов и пилота
```

Картинки, превью и галереи (`images/`, `thumbs/`, `gallery.html`) не коммитятся: они восстанавливаются по ссылкам из `manifest.csv` и сверяются по sha256.

## Воспроизведение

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

## Файлы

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

## Лицензия данных

Используются только фотографии с лицензией CC0 (проверяется `license_code` каждой фотографии). Авторство и ссылки на наблюдения сохранены в `data/manifest.csv`.
