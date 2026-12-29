"""Кандидаты для итогового теста: настоящие сообщения WB, которых нет в candidates.json (т.е. модель и мы их не видели)."""
import json, random, re
from pathlib import Path
RAW = Path(__file__).parent / "data_real" / "raw"
random.seed(11)
used = {c["text"].lower() for c in json.loads((RAW / "candidates.json").read_text(encoding="utf-8"))}
rows = [json.loads(l) for f in sorted(RAW.glob("*.sample.jsonl")) for l in f.open(encoding="utf-8")]
random.shuffle(rows)
B = [(r"доставк|привез|курьер|пункт выдачи|не приш[её]л|задерж", 22), (r"возврат|вернуть|верните|деньг", 28),
     (r"оплат|списал|промокод|скидк|бонус|чек\b", 20), (r"отмен|отказали", 12),
     (r"гаранти|сломал|перестал|не включ", 18), (r"брак|порван|дыр|разбит|трещин|не тот|не хватает", 22),
     (r"когда .{0,20}(появ|будет|поступ)|в наличии", 8), (r"размер|характерист|состав", 8), (r"спасибо|отличн|супер", 8)]
out = []
for rx, n in B:
    k = 0
    for r in rows:
        t = " ".join(r["text"].split())
        if k >= n: break
        if not 15 <= len(t) <= 200 or t.lower() in used or re.search(r"\d{6,}|@|https?:|www\.|меня зовут", t, re.I): continue
        if re.search(rx, t, re.I):
            used.add(t.lower()); out.append(dict(source=r["source"], text=t)); k += 1
(RAW / "candidates_final.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
for i, c in enumerate(out): print(i, c["text"])
