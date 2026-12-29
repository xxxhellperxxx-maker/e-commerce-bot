"""Доля обращений без оператора и расчёт эффекта. uv run python evaluation/business_effect.py

Берутся сохранённые ответы дообученной модели на тестах и пропускаются через ту же логику, что в прототипе.
Допущения о магазине задаются здесь, их нужно заменить данными конкретной компании.
"""
import csv, os, sys, tempfile
from pathlib import Path

os.environ["SUPPORT_DB"] = tempfile.mkdtemp() + "/b.sqlite3"
D = Path(__file__).resolve().parent
sys.path.insert(0, str(D.parent))
from app import db, llm, support

PER_DAY = 300          # допущение: «сотни обращений в день» из ТЗ
MINUTES = 6            # допущение: нижняя граница 6-12 минут на обращение (eDesk, B2C e-commerce)
SALARY = 48_000        # руб. в месяц, средняя у оператора горячей линии (DreamJob, 2026)
TAXES = 1.30           # допущение: взносы работодателя
HOURS = 164            # рабочих часов в месяц
DAYS = 30
WATTS, SECONDS, KWH = 40, 2.7, 7   # допущение о мощности ноутбука и тарифе; время измерено

db.init()
con = db.connect(); con.isolation_level = None
total = dict(n=0, auto=0, good=0, missed=0, esc=0)
for t in ("final_test", "synthetic_test", "real_test"):
    c = dict.fromkeys(total, 0)
    for i, r in enumerate(csv.DictReader(open(D / f"{t}_finetuned.csv", encoding="utf-8-sig"))):
        llm.classify = lambda text, raw=r["raw"]: (llm.parse(raw), raw)
        a = support.handle(con, hash((t, i)) % 10**9, r["message"])
        auto = con.execute("SELECT status FROM tickets WHERE id=?", (a.ticket_id,)).fetchone()[0] != "operator"
        gold = r["needs_human_gold"] == "yes"
        c["n"] += 1; c["esc"] += gold; c["auto"] += auto; c["missed"] += auto and gold
        c["good"] += auto and not gold and r["recommended_action_ok"] == "True"
    print(f"{t}: {c['n']} обращений, без оператора {c['auto']/c['n']:.0%}, из них с верным действием {c['good']}/{c['auto']}, пропущено эскалаций {c['missed']}/{c['esc']}")
    for k in c: total[k] += c[k]
n = total["n"]; good = total["good"] / n
print(f"Все: {n}, без оператора {total['auto']/n:.1%}, без оператора и с верным действием {good:.1%}, пропущено эскалаций {total['missed']}/{total['esc']}")

hour = SALARY * TAXES / HOURS
human = hour * MINUTES / 60
ai = WATTS * SECONDS / 3.6e6 * KWH
print(f"Час оператора {hour:.0f} руб., одно обращение {human:.1f} руб.; одно обращение моделью (электричество) {ai:.5f} руб.")
for share in (0.3, 0.5, good):
    h = PER_DAY * DAYS * share * MINUTES / 60
    print(f"Доля {share:.0%}: {PER_DAY*share:.0f} обращений в день, {h:.0f} часов в месяц, {h/HOURS:.1f} ставки, {h*hour:,.0f} руб. в месяц")
