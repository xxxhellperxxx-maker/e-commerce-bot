import json, re, random
from pathlib import Path
ROOT = Path(__file__).resolve().parent / "data_real" / "raw"
random.seed(3)
rows = [json.loads(l) for f in sorted(ROOT.glob("*.sample.jsonl")) for l in f.open(encoding="utf-8")]
B = [("delivery", r"доставк|привез|курьер|пункт выдачи|не приш[её]л|долго ждал|задерж", 40),
     ("refund", r"возврат|вернуть|верните|деньг", 40),
     ("pay", r"оплат|списал|промокод|скидк|бонус|чек\b", 30),
     ("cancel", r"отмен|отказ", 20),
     ("warranty", r"гаранти|сломал|перестал|не работает|не включ", 30),
     ("defect", r"брак|порван|дыр|разбит|трещин|другой (цвет|размер|товар)|не тот|не хватает|пустая", 45),
     ("stock", r"когда .{0,20}(появ|будет|поступ)|в наличии", 20),
     ("size", r"размер|характерист|состав|подойд", 25),
     ("praise", r"спасибо|отличн|супер|довол", 25)]
seen, cand = set(), []
random.shuffle(rows)
for name, rx, n in B:
    k = 0
    for r in rows:
        t = " ".join(r["text"].split())
        if k >= n: break
        if not 15 <= len(t) <= 170 or t.lower() in seen or not re.search("[а-яё]", t, re.I): continue
        if re.search(r"\d{6,}|@|https?:|www\.|меня зовут", t, re.I): continue
        if re.search(rx, t, re.I):
            seen.add(t.lower()); cand.append(dict(source=r["source"], text=t)); k += 1
(ROOT / "candidates.json").write_text(json.dumps(cand, ensure_ascii=False), encoding="utf-8")
for i, c in enumerate(cand): print(i, c["source"][3], c["text"])
