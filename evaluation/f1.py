"""F1 по версиям модели. python3 evaluation/f1.py

macro-F1: среднее F1 по классам, которые есть в правильных метках теста; редкие классы весят столько же, сколько частые.
Для needs_human считается F1 класса «yes» (обращение нужно передать оператору).
Без sklearn, чтобы скрипт запускался где угодно.
"""
import csv
from pathlib import Path

D = Path(__file__).parent
FIELDS = ["category", "priority", "sentiment", "recommended_action", "needs_human"]
RUNS = {"base_fewshot": "{}_base_fewshot.csv", "v1": "v1/{}_finetuned.csv", "v2": "{}_finetuned.csv"}


def f1(gold, pred, c):
    tp = sum(g == p == c for g, p in zip(gold, pred))
    return 2 * tp / max(1, sum(g == c for g in gold) + sum(p == c for p in pred))


def load(path):
    return list(csv.DictReader(open(path, encoding="utf-8-sig"))) if path.exists() else None


out = []
for test in ("synthetic_test", "real_test", "final_test"):
    gold_ref = None
    for run, name in RUNS.items():
        rows = load(D / name.format(test))
        if not rows:
            continue
        gold_all = [(r["message"], *(r[f + "_gold"] for f in FIELDS)) for r in rows]
        assert gold_ref in (None, gold_all), f"тест {test} отличается у {run}"
        gold_ref = gold_all
        res = dict(test=test, model=run, n=len(rows))
        for f in FIELDS:
            g, p = [r[f + "_gold"] for r in rows], [r[f + "_pred"] for r in rows]
            res[f] = round(f1(g, p, "yes") if f == "needs_human" else sum(f1(g, p, c) for c in set(g)) / len(set(g)), 3)
        out.append(res)
        print(res)

print("\nF1 по категориям, synthetic_test")
R = {run: load(D / name.format("synthetic_test")) for run, name in RUNS.items()}
for c in sorted({r["category_gold"] for r in R["v2"]}):
    print(f"{c:15}", *(f"{run} {f1([r['category_gold'] for r in x], [r['category_pred'] for r in x], c):.2f}  " for run, x in R.items() if x))
with open(D / "f1_metrics.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, out[0]); w.writeheader(); w.writerows(out)
