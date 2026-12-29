"""Response Quality и Hallucination Rate по слепой таблице A/B.

python3 evaluation/score_review.py
Если в manual_review.csv заполнены оценки человека, они заменяют оценки ИИ (ratings_ai.txt) в этих строках.
"""
import csv, random
from pathlib import Path

D = Path(__file__).parent
read = lambda n: list(csv.DictReader(open(D / n, encoding="utf-8-sig")))
sheet, key = read("manual_review.csv"), read("manual_review_key.csv")
ai = {}
for line in open(D / "ratings_ai.txt", encoding="utf-8"):
    if line.strip() and line[0] != "#":
        i, qa, ha, qb, hb, *_ = line.split(maxsplit=5)
        ai[int(i)] = dict(A=(int(qa), int(ha)), B=(int(qb), int(hb)))
assert len(ai) == len(sheet) == len(key)

rows, human = [], 0
for i, (s, k) in enumerate(zip(sheet, key)):
    assert (s["test"], s["id"]) == (k["test"], k["id"])
    r = {"test": s["test"]}
    for L in "AB":
        q, h = s[f"quality_{L}_1to5"].strip(), s[f"hallucination_{L}_0or1"].strip()
        human += bool(q or h)
        r[k[L]] = (int(float(q)) if q else ai[i][L][0], int(float(h)) if h else ai[i][L][1])
    rows.append(r)

mean = lambda x: sum(x) / len(x)
print(f"Обращений: {len(rows)}, ответов с оценкой человека: {human}\n")
out = []
for t in ["все", *dict.fromkeys(r["test"] for r in rows)]:
    R = [r for r in rows if t in ("все", r["test"])]
    for m in ("base_fewshot", "fine_tuned"):
        q, h = [r[m][0] for r in R], [r[m][1] for r in R]
        out.append(dict(test=t, model=m, n=len(R), response_quality=round(mean(q), 2), good_4_5=round(mean([x >= 4 for x in q]), 3), hallucination_rate=round(mean(h), 3)))
        print(out[-1])
d = [(r["fine_tuned"][0] - r["base_fewshot"][0], r["fine_tuned"][1] - r["base_fewshot"][1]) for r in rows]
rng = random.Random(0)
boot = [[mean([x[j] for x in rng.choices(d, k=len(d))]) for _ in range(5000)] for j in (0, 1)]
for j, n in enumerate(("качество", "выдумки")):
    b = sorted(boot[j]); print(f"Разница, {n}: {mean([x[j] for x in d]):+.2f}, 95% интервал {b[125]:+.2f}..{b[4874]:+.2f}")
print("Лучше дообученная / ничья / лучше базовая:", sum(x[0] > 0 for x in d), sum(x[0] == 0 for x in d), sum(x[0] < 0 for x in d))
with open(D / "response_metrics.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, out[0]); w.writeheader(); w.writerows(out)
