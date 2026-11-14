import csv
from pathlib import Path


def make_pilot_tsv(source, destination):
    source, destination = Path(source), Path(destination)

    plan = [
        ("butterfly", "", 4),
        ("butterfly", "multi", 4),
        ("butterfly", "small", 2),
        ("butterfly", "occluded", 2),
        ("moth", None, 2),
        ("caterpillar_pupa", None, 2),
        ("other_insect", None, 2),
        ("plant", None, 2),
    ]

    with source.open(encoding = "utf-8-sig", newline = "") as file:
        rows = list(csv.DictReader(file))

    selected = []

    for group, tag, count in plan:
        candidates = [
            row for row in rows
            if row["source_group"] == group
            and (tag is None or row["hard_tag"] == tag)
        ]

        selected.extend(candidates[:count])

    with destination.open("w", encoding = "utf-8", newline = "") as file:
        writer = csv.writer(file, delimiter="\t")
        writer.writerow(["INPUT:image", "INPUT:photo_id", "INPUT:source_group", "INPUT:hard_tag"])
        writer.writerows(
            [row["image_url"], row["photo_id"], row["source_group"], row["hard_tag"]]
            for row in selected
        )

    return len(selected)


if __name__ == "__main__":
    count = make_pilot_tsv("../manifest.csv", "pilot.tsv")
    print(f"Сохранено {count} изображений")