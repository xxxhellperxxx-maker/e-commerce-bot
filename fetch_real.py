import json, random, re, time, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parent / "data_real" / "raw"
random.seed(5)
def rows(ds, offset):
    u = f"https://datasets-server.huggingface.co/rows?dataset=nyuuzyou/{ds}&config=default&split=train&offset={offset}&length=100"
    for a in range(4):
        try:
            with urllib.request.urlopen(u, timeout=60) as r:
                return [x["row"] for x in json.load(r)["rows"]]
        except Exception as e:
            time.sleep(5 * (a + 1))
    return []
for ds, col, total in (("wb-questions", "question", 7_400_000), ("wb-feedbacks", "text", 12_000_000)):
    out = []
    for _ in range(40):
        out += [{"source": ds, "text": x[col]} for x in rows(ds, random.randrange(total)) if x.get(col)]
        time.sleep(1)
    (ROOT / f"{ds}.sample.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out), encoding="utf-8")
    print(ds, len(out))
