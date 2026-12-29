#!/usr/bin/env python3
"""Второй датасет: настоящие сообщения покупателей (Wildberries: вопросы и отзывы, CC0, выборка nyuuzyou/* с Hugging Face).

Порядок: python3 -I fetch_real.py  ->  python3 -I filter_real.py  ->  python3 build_real.py
Разметка ниже сделана вручную ИИ-ассистентом (не человеком) - проверьте её в Label Studio.
Ответы взяты из правил нашего вымышленного магазина, а не из ответов продавцов Wildberries.
"""
import ast, csv, json, random
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).parent
OUT = ROOT / "data_real"
H = "Здравствуйте! "
SORRY = H + "Приносим извинения за неудобства. "
NUM = "пришлите, пожалуйста, номер вашего заказа"

# ключ: (category, action, needs_human, ответ)
R = {
 "dlinfo": ("delivery", "provide_information", "no", H + "Сроки и доступность доставки зависят от вашего адреса и отображаются при оформлении заказа. Стандартный срок доставки — от 2 до 5 рабочих дней."),
 "region": ("delivery", "provide_information", "no", H + "Доступность доставки в конкретный регион отображается при оформлении заказа после указания адреса. Если доставка в ваш регион недоступна, оформить заказ с ней пока нельзя."),
 "late":   ("delivery", "request_additional_info", "no", SORRY + "Чтобы проверить статус доставки, " + NUM + "."),
 "addr":   ("delivery", "provide_information", "no", H + "Изменить адрес доставки можно в личном кабинете в разделе «Мои заказы», пока заказ не передан в службу доставки."),
 "cancel": ("cancellation", "request_additional_info", "no", H + "Чтобы отменить заказ, " + NUM + ". Отмена возможна, пока заказ не передан в службу доставки."),
 "howret": ("refund", "provide_information", "no", H + "Вернуть товар надлежащего качества можно в течение 14 дней с момента получения, если сохранены товарный вид и упаковка. Оформить возврат можно в личном кабинете в разделе «Мои заказы»."),
 "retreq": ("refund", "request_additional_info", "no", SORRY + "Чтобы оформить возврат, " + NUM + " и фото товара."),
 "money":  ("refund", "escalate_to_operator", "yes", SORRY + "Мы передали ваше обращение специалисту, он проверит списания и возврат денег и свяжется с вами."),
 "denied": ("refund", "escalate_to_operator", "yes", SORRY + "Мы передали ваше обращение специалисту, он проверит причину отказа в возврате и свяжется с вами."),
 "defect": ("product_issue", "request_additional_info", "no", SORRY + "Пожалуйста, пришлите номер заказа и фото товара и упаковки — мы разберёмся и предложим замену или возврат."),
 "stock":  ("product_issue", "provide_information", "no", H + "К сожалению, мы не можем гарантировать повторное поступление конкретной модели или размера. Вы можете подписаться на уведомление о поступлении на странице товара."),
 "info":   ("product_issue", "provide_information", "no", H + "Характеристики, размеры и состав указаны на странице товара. Если нужной информации там нет, напишите название или артикул товара — мы постараемся уточнить."),
 "warrq":  ("warranty", "provide_information", "no", H + "Гарантийный срок на товары составляет 12 месяцев с даты покупки, если иной срок не указан в описании товара."),
 "warrc":  ("warranty", "request_additional_info", "no", SORRY + "Для гарантийного обращения пришлите, пожалуйста, номер заказа, описание неисправности и фото или видео. Мы проверим, действует ли гарантия."),
 "double": ("payment", "escalate_to_operator", "yes", SORRY + "Мы срочно передали ваше обращение специалисту по платежам. Пожалуйста, сохраните выписку из банка."),
 "price":  ("payment", "request_additional_info", "no", SORRY + "Пришлите, пожалуйста, название или артикул товара и скриншот с ценой — мы проверим расхождение."),
 "disc":   ("promo_code", "request_additional_info", "no", SORRY + "Пришлите, пожалуйста, артикул товара и скриншот из корзины — мы проверим, почему скидка не применилась."),
 "sale":   ("promo_code", "provide_information", "no", H + "Информация о действующих акциях и скидках публикуется на сайте и в нашей рассылке. Заранее сообщить о будущих скидках мы не можем."),
 "praise": ("other", "provide_information", "no", H + "Спасибо за тёплые слова, нам очень приятно! Мы рады, что вам понравилось."),
 "feed":   ("product_issue", "request_additional_info", "no", SORRY + "Расскажите, пожалуйста, подробнее, что именно не так, и укажите номер заказа — мы подскажем, что можно сделать."),
 "dlfeed": ("delivery", "request_additional_info", "no", SORRY + "Если вопрос по доставке ещё актуален, " + NUM + "."),
}

# номер кандидата: (ключ ответа, приоритет l/m/h/c, тон p(ositive)/z(neutral)/n(egative))
L = """
0 dlinfo l z; 2 info l z; 3 praise l p; 5 dlfeed m n; 6 defect h n; 7 praise l p; 8 stock l z; 10 region m n; 11 region l z
12 addr l z; 13 cancel h z; 14 region m z; 15 defect h n; 19 praise l p; 21 praise l p; 22 defect h n; 23 stock l z; 24 praise l p
25 dlfeed m n; 26 praise l p; 27 region m z; 28 praise l p; 29 praise l p; 32 praise l p; 33 defect h n; 35 late h n; 36 price m n
38 praise l p; 39 defect h n; 40 money c n; 42 retreq m z; 45 money h n; 47 warrc h z; 48 warrc h n; 50 retreq m n; 53 retreq m n
58 feed m n; 59 warrc h n; 61 denied h n; 64 denied m n; 65 warrc h n; 67 money h n; 70 retreq m n; 71 retreq m n; 72 howret m z
73 retreq m n; 74 retreq m n; 75 howret l z; 76 defect h n; 78 howret m n; 80 info l z; 81 sale l z; 82 info l z; 84 sale l z
86 info l z; 88 price m n; 90 sale l z; 91 info l z; 92 info l z; 95 info l z; 96 info l z; 98 double c n; 99 stock l z
102 sale l z; 103 price l n; 105 late h n; 106 disc m n; 107 sale l z; 108 info l z; 109 disc m n; 111 feed l n; 114 retreq l z
116 howret l z; 118 defect m n; 121 howret l z; 126 defect h n; 127 feed l n; 130 region m n; 132 warrc m n; 133 stock l z
134 info l z; 136 warrc h n; 137 warrc h n; 138 denied h n; 139 warrq l z; 140 warrq l z; 141 retreq m n; 142 warrq l z
143 warrc h n; 144 info l z; 145 warrc h z; 147 warrc h n; 148 warrc m n; 150 retreq h n; 151 warrc h n; 152 retreq m n
153 warrq l z; 154 warrq l z; 157 warrc h n; 158 warrc h z; 160 defect h n; 161 info l z; 163 info l z; 164 warrc m z
165 defect h n; 166 defect h n; 169 info l z; 170 defect h n; 171 defect h n; 173 defect h n; 175 defect h z; 176 defect h n
177 retreq h n; 179 praise l p; 180 defect h n; 182 defect m n; 183 defect h n; 184 defect h n; 185 defect h n; 186 defect h n
191 retreq m z; 192 denied h n; 193 warrc h n; 194 defect h n; 197 defect h z; 198 defect m n; 199 defect m n; 203 retreq m z
205 stock l z; 206 stock l z; 207 stock l z; 209 stock l z; 210 stock l z; 212 stock l z; 214 stock l z; 216 stock l z
220 stock l z; 225 info l z; 227 info l z; 233 info l z; 235 info l z; 240 stock l z; 241 praise l p; 243 info l z
245 info l z; 248 info l z; 250 praise l p; 251 praise l p; 254 praise l p; 255 praise l p; 257 praise l p; 259 info l z
260 info l z; 263 praise l p; 264 praise l p; 268 praise l p; 270 info l z; 272 praise l p; 273 praise l p
"""
PRIO = dict(l="low", m="medium", h="high", c="critical")
SENT = dict(p="positive", z="neutral", n="negative")

cand = json.loads((OUT / "raw" / "candidates.json").read_text(encoding="utf-8"))
rows = []
for item in L.replace("\n", ";").split(";"):
    if not item.strip():
        continue
    i, key, pr, se = item.split()
    cat, act, human, resp = R[key]
    rows.append(dict(group=f"wb{int(i):03d}", source=cand[int(i)]["source"], customer_message=cand[int(i)]["text"],
                     category=cat, priority=PRIO[pr], sentiment=SENT[se], recommended_action=act,
                     needs_human=human, order_id="", promo_code="", ideal_response=resp))

# стратифицированный сплит 50 / 10 / 40: тест крупнее, чтобы проверять модель на живой речи
random.seed(42)
by = defaultdict(list)
for r in rows:
    by[r["category"]].append(r)
splits = {"train": [], "val": [], "test": []}
for cat, rs in sorted(by.items()):
    random.shuffle(rs)
    n = len(rs); nt = round(n * 0.4); nv = round(n * 0.1)
    for k, r in enumerate(rs):
        splits["test" if k < nt else "val" if k < nt + nv else "train"].append(r)

# Исправления после первого обучения, только train/val (test не трогаем, чтобы метрики версий сравнивались).
# Правило: причина в товаре -> product_issue, high; поломка -> warranty, high. Стоит после сплита, поэтому состав сплитов не меняется.
FIX_DEFECT = {71, 191, 152, 67, 177, 70, 150, 182, 199, 50, 118}
FIX_HIGH = {132, 164, 148}
for sp in ("train", "val"):
    for r in splits[sp]:
        n = int(r["group"][2:])
        if n in FIX_DEFECT:
            cat, act, human, resp = R["defect"]
            r.update(category=cat, priority="high", recommended_action=act, needs_human=human, ideal_response=resp)
        elif n in FIX_HIGH:
            r["priority"] = "high"

src = (ROOT / "generate_dataset.py").read_text(encoding="utf-8")   # тот же системный промпт, что в датасете №1
node = next(n for n in ast.parse(src).body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "SYSTEM")
SYSTEM = ast.literal_eval(node.value)

FIELDS = ["category", "priority", "sentiment", "recommended_action", "needs_human"]
for sp, rs in splits.items():
    with open(OUT / f"{sp}.jsonl", "w", encoding="utf-8") as f:
        for r in rs:
            ans = {k: r[k] for k in FIELDS} | {"entities": {}, "response": r["ideal_response"]}
            msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": r["customer_message"]},
                    {"role": "assistant", "content": json.dumps(ans, ensure_ascii=False)}]
            f.write(json.dumps(dict(messages=msgs, **r), ensure_ascii=False) + "\n")
allr = [dict(split=sp, **r) for sp, rs in splits.items() for r in rs]
with open(OUT / "dataset_full.csv", "w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(allr[0])); w.writeheader(); w.writerows(allr)

def res(name, kind, val):
    return dict(from_name=name, to_name="text", type=kind, value=val)
tasks = []
for r in allr:
    result = [res(k, "choices", {"choices": [r[k]]}) for k in FIELDS]
    result.append(res("ideal_response", "textarea", {"text": [r["ideal_response"]]}))
    tasks.append(dict(data=dict(text=r["customer_message"], split=r["split"], group=r["group"], source=r["source"]),
                      predictions=[dict(model_version="ai-labeled-wb-v1", result=result)]))
(OUT / "label_studio_tasks.json").write_text(json.dumps(tasks, ensure_ascii=False, indent=1), encoding="utf-8")
(OUT / "label_studio_config.xml").write_text((ROOT / "data" / "label_studio_config.xml").read_text(encoding="utf-8"), encoding="utf-8")

print("всего", len(rows), {k: len(v) for k, v in splits.items()})
print("дубли", len(rows) - len({r["customer_message"].lower() for r in rows}))
for k in ("category", "priority", "sentiment", "source"):
    print(k, dict(Counter(r[k] for r in rows)))
