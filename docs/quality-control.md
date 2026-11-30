# Quality-control logic

`quality_control` contains pure, offline validation code for the butterfly bounding-box task.

- `scoring.py` validates normalized rectangles, calculates IoU, and grades a submission through one-to-one matching.
- `window.py` converts accepted training, exam, and hidden-control assignments into per-photo events. It evaluates the latest 5–8 scored photos after training and requires at least 80% correct. A failed complete window revokes an access skill through an injected API client.

The package does not contain OAuth credentials, requester identifiers, pool identifiers, source images, reference labels, database files, or code that creates, opens, or pays a pool.

Run the offline tests with:

```bash
python3 -m unittest discover -s tests -v
```
