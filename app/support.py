"""Обработка обращения: правила -> модель -> данные из базы -> ответ. Используется ботом и песочницей админки."""
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import config, db, llm, rules
from .prompt import POLICY
from .rules import HI

SORRY = HI + "Приносим извинения за неудобства. "


@dataclass
class Answer:
    text: str = ""                                # пусто: ведёт оператор, бот молчит
    buttons: list = field(default_factory=list)   # [(подпись, данные)]
    ticket_id: int = 0


# ---------- запись в базу ----------
def _message(con, ticket_id, sender, text, photo="", delivered=1):
    con.execute("INSERT INTO messages(ticket_id, sender, text, photo, delivered, created_at) VALUES(?,?,?,?,?,?)",
                (ticket_id, sender, text, photo, delivered, db.now()))


def _update(con, ticket_id, **values):
    con.execute(f"UPDATE tickets SET {', '.join(k + '=?' for k in values)} WHERE id=?", (*values.values(), ticket_id))


def _reply(con, ticket_id, text, status="answered", waiting="", buttons=(), **values):
    _update(con, ticket_id, status=status, waiting=waiting, **values)
    _message(con, ticket_id, "bot", text)
    return Answer(text, list(buttons), ticket_id)


def _escalate(con, ticket_id, reason, extra="", **values):
    t = con.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
    category = values.get("category") or t["category"]
    if not extra and category == "payment":
        extra = " Пожалуйста, сохраните выписку из банка."
    text = f"{SORRY}Мы передали обращение №{ticket_id} специалисту, он разберётся и ответит вам здесь.{extra}"
    return _reply(con, ticket_id, text, "operator", needs_human=1, reason=reason, action="escalate_to_operator", **values)


# ---------- ответы по данным заказа ----------
def _days(iso):
    return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).days


def _date(iso):
    return datetime.fromisoformat(iso).strftime("%d.%m.%Y")


def order_line(order):
    return f"№{order['number']}: {db.ORDER_STATUS[order['status']].lower()}, {db.PAYMENT_STATUS[order['payment_status']].lower()}"


def _rub(value):
    return f"{value:,} ₽".replace(",", " ")


def orders_summary(con, customer, kind):
    """Неоплаченные заказы или сумма по заказам. Отменённые и возвращённые в сумму не входят."""
    if not customer:
        return "Аккаунт пока не привязан. Откройте бота по личной ссылке от магазина."
    cost = lambda o: sum(i["qty"] * i["price"] for i in db.order_items(con, o["id"]))
    line = lambda o: f"№{o['number']} ({_items(con, o)}): {_rub(cost(o))}"
    active = [o for o in db.customer_orders(con, customer["id"]) if o["status"] not in ("cancelled", "returned")]
    unpaid = [o for o in active if o["payment_status"] == "pending"]
    if kind == "unpaid":
        return "Не оплачены:\n" + "\n".join(map(line, unpaid)) if unpaid else "Неоплаченных заказов у вас нет."
    if not active:
        return "У вас пока нет активных заказов."
    left = f"\nИз них ждут оплаты: {_rub(sum(map(cost, unpaid)))}." if unpaid else ""
    return "Ваши заказы:\n" + "\n".join(map(line, active)) + f"\nВсего: {_rub(sum(map(cost, active)))}.{left}\nОтменённые и возвращённые заказы не учитываю."


def orders_list(con, customer):
    if not customer:
        return "Аккаунт пока не привязан. Откройте бота по личной ссылке от магазина."
    rows = db.customer_orders(con, customer["id"])[:15]
    return "\n\n".join(order_line(o) + "\n" + "\n".join(f"• {i['name']} × {i['qty']}" for i in db.order_items(con, o["id"])) for o in rows) or "У вас пока нет заказов."


def _same_word(a, b):
    """Одно слово в разных формах: куртка - куртку, пылесос - пылесосом. Но не город - городской."""
    k = len(os.path.commonprefix((a, b)))
    return k >= max(4, max(len(a), len(b)) - 2) or (k >= 6 and k == min(len(a), len(b)))


def _plain(word):
    """Рюкзачок - рюкзак, чайничек - чайник, наушнички - наушники."""
    return re.sub(r"ач(ок|к)", "ак", re.sub(r"ич(ек|к)", "ик", word))


def _named_in(text, rows):
    """Строки (объект, название), чьё название лучше всего совпало со словами клиента. Пусто, если совпадений нет."""
    words = [_plain(w) for w in re.findall(r"[а-яa-z]{4,}", rules.norm(text))]
    scored = [(sum(any(_same_word(w, x) for w in words) for x in set(re.findall(r"[а-яa-z]{4,}", rules.norm(name)))), obj) for obj, name in rows]
    best = max((n for n, _ in scored), default=0)
    return [obj for n, obj in scored if n == best] if best else []


def _items(con, order):
    return ", ".join(i["name"] for i in db.order_items(con, order["id"]))


def _orders_by_product(con, customer, text):
    return _named_in(text, [(o, _items(con, o)) for o in db.customer_orders(con, customer["id"])]) if customer else []


def _do(con, tid, act, order, text):
    """Выполнить действие по конкретному заказу клиента."""
    n, st, pay = order["number"], order["status"], order["payment_status"]
    items = _items(con, order)
    full = f"№{n} ({items})" if items else f"№{n}"
    _update(con, tid, order_id=order["id"], action={"refund_status": "check_order_status"}.get(act, act))
    if act == "check_order_status":
        if st == "delivered":
            if re.search(r"\bне (получ|прив|приш|приех|достав|отда)|нет (заказа|посылки)", rules.norm(text)):
                return _escalate(con, tid, "В базе заказ доставлен, клиент пишет, что не получил")
            return _reply(con, tid, f"{HI}Заказ {full} доставлен {_date(order['delivered_at'])}." if order["delivered_at"] else f"{HI}Заказ {full} доставлен.")
        if st in ("cancelled", "return_requested", "returned"):
            return _do(con, tid, "refund_status", order, text)
        if _days(order["created_at"]) > 7:     # 5 рабочих дней уже точно прошли
            return _escalate(con, tid, f"Заказ в статусе «{db.ORDER_STATUS[st]}» больше 7 дней", f" Сейчас заказ №{n} в статусе «{db.ORDER_STATUS[st]}», стандартный срок доставки уже прошёл.")
        upset = con.execute("SELECT sentiment FROM tickets WHERE id=?", (tid,)).fetchone()["sentiment"] == "negative"
        return _reply(con, tid, f"{HI}{'Понимаю, что ждать неприятно, извините за это. ' if upset else ''}Заказ {full} от {_date(order['created_at'])}: статус «{db.ORDER_STATUS[st]}»{', оплата пока не подтверждена' if pay == 'pending' else ''}. Стандартный срок доставки: 2–5 рабочих дней.")
    if act == "check_payment_status":
        return _reply(con, tid, HI + {
            "paid": f"Оплата заказа №{n} прошла успешно.",
            "pending": f"Оплата заказа №{n} пока не подтверждена. Подтверждение может занять до 1 рабочего дня.",
            "refund_pending": f"По заказу №{n} оформлен возврат денег. Он занимает 3–10 рабочих дней.",
            "refunded": f"Деньги за заказ №{n} уже возвращены тем же способом, которым вы платили."}[pay])
    if act == "refund_status":
        if pay == "refunded":
            return _reply(con, tid, f"{HI}Деньги за заказ №{n} уже возвращены. Если их нет на счёте, уточните зачисление в вашем банке.")
        if pay == "refund_pending":
            return _reply(con, tid, f"{HI}Возврат денег за заказ №{n} оформлен. Деньги приходят в течение 3–10 рабочих дней тем же способом, которым вы платили.")
        if st == "return_requested":
            return _reply(con, tid, f"{HI}Возврат по заказу №{n} оформляется. Деньги вернутся в течение 3–10 рабочих дней после получения товара на склад.")
        if st == "cancelled" and pay == "pending":
            return _reply(con, tid, f"{HI}Заказ №{n} отменён, оплаты по нему не было.")
        return _escalate(con, tid, "Клиент ждёт возврат, которого нет в базе", order_id=order["id"])
    if act == "cancel_order":
        if st in ("cancelled", "returned", "return_requested"):
            return _do(con, tid, "refund_status", order, text)
        if st in ("new", "assembling"):
            return _reply(con, tid, f"Отменить заказ {full}? После отмены вернуть его не получится.", "waiting", "confirm:cancel_order",
                          [("Да, отменить", f"y:{tid}"), ("Нет", f"n:{tid}")])
        return _reply(con, tid, f"{HI}Заказ №{n} уже {'доставлен' if st == 'delivered' else 'передан в службу доставки'}, отменить его нельзя. "
                                + ("Можно оформить возврат: напишите «хочу вернуть заказ»." if st == "delivered" else "Можно отказаться от него при получении."))
    # initiate_refund
    if st in ("cancelled", "return_requested", "returned"):
        return _do(con, tid, "refund_status", order, text)
    if st != "delivered":
        return _do(con, tid, "cancel_order", order, text)
    if order["delivered_at"] and _days(order["delivered_at"]) > 14:
        return _reply(con, tid, f"{HI}Заказ №{n} доставлен {_date(order['delivered_at'])}, срок возврата 14 дней уже прошёл. Если товар неисправен, опишите проблему: гарантия действует дольше.")
    return _reply(con, tid, f"Оформить возврат по заказу {full}? Нужны товарный вид и упаковка.", "waiting", "confirm:initiate_refund",
                  [("Да, оформить", f"y:{tid}"), ("Нет", f"n:{tid}")])


def _with_order(con, tid, act, customer, text):
    """Найти заказ клиента: по номеру, единственный или через кнопки."""
    if not customer:
        return _reply(con, tid, HI + "Чтобы я мог посмотреть ваши заказы, откройте бота по личной ссылке от магазина. Без привязки я отвечаю только на общие вопросы.")
    orders = db.customer_orders(con, customer["id"])
    named = rules.order_numbers(text)
    if named:
        order = next((o for o in orders if o["number"].upper() in named), None)
        if order:
            return _do(con, tid, act, order, text)
        return _reply(con, tid, f"Не нашёл заказ №{named[0]} среди ваших. Проверьте номер или выберите заказ:" if orders else f"Не нашёл заказ №{named[0]}, у вас пока нет заказов.",
                      "waiting" if orders else "answered", f"order:{act}" if orders else "", _order_buttons(con, tid, orders, act))
    if not orders:
        return _reply(con, tid, HI + "У вас пока нет заказов.")
    # сначала товар, который назвал клиент, затем только заказы, с которыми действие возможно
    pool = _orders_by_product(con, customer, text) or orders
    if len(pool) > 1:
        fits = {"cancel_order": ("new", "assembling"), "initiate_refund": ("delivered",)}.get(act)
        pool = [o for o in pool if not fits or o["status"] in fits] or pool
    if len(pool) == 1:
        return _do(con, tid, act, pool[0], text)
    return _reply(con, tid, ASK_ORDER.get(act, "О каком заказе речь?"), "waiting", f"order:{act}", _order_buttons(con, tid, pool, act))


ASK_ORDER = {
    "check_order_status": "Понял, вопрос о доставке. О каком заказе речь?",
    "check_payment_status": "Понял, вопрос об оплате. Какой заказ проверить?",
    "refund_status": "Понял, вопрос о возврате денег. По какому заказу?",
    "cancel_order": "Понял, вы хотите отменить заказ. Какой именно?",
    "initiate_refund": "Понял, вы хотите оформить возврат. По какому заказу?"}


def _order_buttons(con, tid, orders, act):
    def label(o):
        items = _items(con, o)
        state = db.PAYMENT_STATUS[o["payment_status"]] if act == "check_payment_status" else db.ORDER_STATUS[o["status"]]
        return (items[:33] + "… · " if len(items) > 34 else items + " · " if items else "") + f"№{o['number']}, {state.lower()}"
    return [(label(o), f"o:{tid}:{o['id']}") for o in orders[:8]]


def _promo(con, tid, text):
    known = {r["code"] for r in con.execute("SELECT code FROM promo_codes")}
    code = rules.promo_code(text, known)
    if not code:
        return _reply(con, tid, HI + "Чтобы проверить промокод, пришлите, пожалуйста, сам код.", "waiting", "promo")
    _update(con, tid, action="check_promo_code")
    p = con.execute("SELECT * FROM promo_codes WHERE code=?", (code,)).fetchone()
    if not p:
        return _reply(con, tid, f"{HI}Промокода {code} нет в нашей базе. Проверьте, пожалуйста, как он написан.")
    if p["expires_at"] and p["expires_at"][:10] < db.now()[:10]:
        return _reply(con, tid, f"{HI}Срок действия промокода {code} закончился {_date(p['expires_at'])}.")
    if not p["active"]:
        return _reply(con, tid, f"{HI}Промокод {code} сейчас не действует.")
    limit = f" при заказе от {p['min_total']} ₽" if p["min_total"] else ""
    return _reply(con, tid, f"{HI}Промокод {code} действует: скидка {p['discount']}%{limit}. Введите его при оформлении в поле «Промокод».")


def _product_facts(con, t):
    """Цена и наличие из базы, если спрашивают об одном известном товаре."""
    price = re.search(r"(сколько|скок|скока|скольк) сто[ия]т|(сколько|скок|скока) .{0,25}сто[ия]т|\bдорого|почем\b|какая цена|цена какая|какова цена", t)
    stock = re.search(r"\bналичи[иея]\b|еще (есть|остал)|остал(ся|ось|ись|ась) ли|закончил(ся|ось|ись|ась)", t)
    if not price and not stock:
        return ""
    found = _named_in(t, [(p, p["name"]) for p in con.execute("SELECT name, price, stock FROM products")])
    if len(found) != 1:
        return "Напишите, пожалуйста, полное название товара: подскажу цену и наличие." if price and re.search(r"стоит|почем", t) and not re.search(r"достав|возврат|пересыл", t) else ""
    p = found[0]
    cost = f"{p['price']:,}".replace(",", " ")
    return f"«{p['name']}»: цена {cost} ₽, " + ("есть в наличии." if p["stock"] > 0 else "сейчас нет в наличии. На странице товара можно подписаться на уведомление о поступлении.")


def _for_model(text):
    """У длинных сообщений оставляем начало и конец: вопрос чаще всего в конце."""
    return text if len(text) <= 1500 else text[:700] + " ... " + text[-800:]


def _product_warranty(con, t):
    """Товар, названный в вопросе, если он ровно один."""
    found = _named_in(t, [(p, p["name"]) for p in con.execute("SELECT name, warranty_months FROM products")])
    return found[0] if len(found) == 1 else None


# ---------- выбор ответа ----------
def _route(con, tid, m, text, customer, photo):
    cat, act = m["category"], m["action"]
    t = rules.norm(text)
    # прямую просьбу отменить выполняем сами: перед отменой всё равно спросим подтверждение
    if customer and cat == "cancellation" and re.search(r"\bотмен(ите|яйте|яем|и|ить)\b", t) and not re.search(r"\bне (мог|получ|отмен|да)", t):
        act = "cancel_order"
        _update(con, tid, action=act)
    elif act == "escalate_to_operator" or m["needs_human"]:
        return _escalate(con, tid, "Решение модели")
    if cat == "off_topic" or act == "refuse_off_topic" or rules.OFF_TOPIC.search(t):
        return _reply(con, tid, rules.REFUSAL, category="off_topic", action="refuse_off_topic")
    if act in ("provide_information", "request_additional_info") and "?" not in text and (m["sentiment"] == "positive" and not rules.TROUBLE.search(t) or m["sentiment"] != "negative" and rules.is_praise(text)):
        return _reply(con, tid, rules.THANKS)
    known = {r["code"] for r in con.execute("SELECT code FROM promo_codes")}
    if act == "check_promo_code" or rules.promo_code(text, known) in known or (cat == "promo_code" and act == "request_additional_info"):
        return _promo(con, tid, text)
    # «заказывал чайник, а он не пришёл»: товар есть в заказах клиента, значит вопрос о доставке
    mine = _orders_by_product(con, customer, text)
    if act in ("provide_information", "request_additional_info") and (facts := _product_facts(con, t)):
        return _reply(con, tid, HI + facts, action="provide_information")
    if cat in ("cancellation", "refund", "delivery") and rules.CANCEL_UNDO.search(t):
        return _reply(con, tid, HI + rules.NO_UNDO, action="provide_information")
    if cat == "refund" and re.search(r"сколько .{0,20}(ждать|ид[её]т|идут|занимает).{0,30}(деньг|денег|возврат)|(деньг|денег|возврат)\w* .{0,20}сколько .{0,15}ждать", t):
        waiting_refund = customer and [o for o in db.customer_orders(con, customer["id"]) if o["payment_status"] == "refund_pending" or o["status"] == "return_requested"]
        if not waiting_refund:
            return _reply(con, tid, rules.faq("refund", "когда вернутся деньги"), action="provide_information")
        act = "refund_status"
    if cat == "payment" and re.search(r"цен\w* .{0,25}(друг|больше|выше|не та)|(взяли|списали|сняли) .{0,12}больше|больше денег", t):
        return _reply(con, tid, SORRY + "Пришлите, пожалуйста, название товара и скриншот с ценой: мы проверим расхождение.", "waiting", "details")
    if cat in ("product_issue", "other", "delivery") and act != "check_order_status" and re.search(r"(добав|долож)\w* .{0,20}заказ|(поменя|обменя)\w* .{0,40}(цвет|размер|друг)", t) and not rules.TROUBLE.search(t):
        return _reply(con, tid, HI + "Изменить состав заказа или обменять товар сам я не могу. Напишите «позовите оператора», и я передам просьбу сотруднику.", action="provide_information")
    if mine and re.search(r"г\*|говн|дерьм|отстой|фигн|хлам", t):
        cat, act = "product_issue", "request_additional_info"
        _update(con, tid, category=cat)
    if cat != "delivery" and re.search(r"(что|какие товары).{0,15}(есть )?(у вас )?(есть )?(в наличии|прода[её]те|в продаже)|какие товары .{0,10}(есть|прода)|посовет\w* .{0,20}(подар|товар|купить)|что .{0,15}(подарить|купить|выбрать)", t):
        goods = con.execute("SELECT name, price FROM products WHERE stock>0 ORDER BY id LIMIT 5").fetchall()
        if goods:
            return _reply(con, tid, HI + "Сейчас в наличии:\n" + "\n".join(f"• {g['name']}, " + f"{g['price']:,} ₽".replace(",", " ") for g in goods) + "\nПодробности есть на страницах товаров.", category="other", action="provide_information")
    # «третий день жду наушники», «че там по рюкзаку»: спрашивают о своём заказе
    if mine and cat in ("delivery", "product_issue", "other") and re.search(r"\b(жду|ждем|ждать|едет|едут|приедет|приедут|придет|придут|находится|доедет)\b|\bгде (?!посмотр|найти|купить|указ|скач|чек|гарант|инструк|можно|написан)|(пишу|спрашиваю) про\b|срочно .{0,12}нуж|\b(че|чо|что|как) там\b", t) and not re.search(rules.TROUBLE.pattern.replace("|недел|месяц|опозд|задерж", "").replace("приш|приех|привез|получ|", "") + r"|не домой|на работу|адрес|замен|ремонт|налич", t):
        _update(con, tid, category="delivery")
        return _with_order(con, tid, "check_order_status", customer, text)
    if mine and re.search(r"(случайно|нечаянно|по ошибке|без спроса|без разрешения).{0,30}(заказ|купил)|(заказ|купил)\w* .{0,40}(случайно|нечаянно|по ошибке|без спроса|без разрешения)", t):
        _update(con, tid, category="cancellation")
        return _with_order(con, tid, "cancel_order", customer, text)
    if customer and (re.search(r"^\W*(заказ|посылка) где\b", t) or re.search(r"(деньг|оплат)\w*", t) and re.search(r"\b(товара|заказа|посылки) (так и |до сих пор |все )?нет\b(?! в налич)", t)):
        _update(con, tid, category="delivery")
        return _with_order(con, tid, "check_order_status", customer, text)
    if cat == "delivery" and re.search(r"\bне (заберу|выкуплю)", t):
        return _reply(con, tid, HI + rules.UNKNOWN, action="provide_information")
    if cat == "delivery" and re.search(r"(номер|телефон)\w* .{0,15}курьер|курьер\w* .{0,25}(позвон|набрал|предупред|связал)|не домой", t) and not re.search(r"\bне (позвон|приех|набрал|предупред|связал)", t):
        return _reply(con, tid, rules.faq("delivery", text), action="provide_information")
    if mine and re.search(r"\bне (приш|приех|привез|достав|получ)|нет до сих пор|до сих пор нет|\bгде (же )?(мо[йяеи]|наш[аеи]?)\b", t) and not re.search(r"чек|код|письм|смс|sms|деньг|возврат|уведомл|получается|полност", t):
        _update(con, tid, category="delivery")
        return _with_order(con, tid, "check_order_status", customer, text)
    if mine and re.search(r"(передума|раздума)\w*", t) and not re.search(r"верн|возврат", t):
        _update(con, tid, category="cancellation")
        return _with_order(con, tid, "cancel_order", customer, text)
    if customer and cat == "delivery" and (mine and re.search(r"отправил|отправлен|выслал|в пути|едет", t) or re.search(r"where is my|\bmy order", t)):
        return _with_order(con, tid, "check_order_status", customer, text)
    # клиент с заказами спрашивает «когда привезут»: ему нужен его заказ, а не общие сроки
    if cat == "delivery" and act == "provide_information" and customer and re.search(r"(когда|где|почему|долго).{0,40}(привез|достав|прид|приед|заказ|посылк|жд)", t) and not re.search(r"если (я )?(закаж|оформ)|адрес|трек", t):
        act = "check_order_status"
    # «гдэ мой закас»: слово с опечаткой, но спрашивают о своём
    if cat == "delivery" and act == "provide_information" and customer and re.search(r"\bмо[йяею]\b(?! (город|адрес|район|регион|посел|дом))", t) and not re.search(r"адрес|трек", t):
        act = "check_order_status"
    if act == "provide_information" or (cat == "payment" and re.search(r"\bчек", t)):
        if config.REPLY_MODE == "model" and rules.safe_draft(m["response"], text, POLICY):
            return _reply(con, tid, m["response"])
        months = _product_warranty(con, t) if cat == "warranty" else None
        if months:
            both = len(mine) == 1 and re.search(r"(когда|где).{0,40}(прид|приед|привез|достав|заказ)", t)
            status = f" Ваш заказ с этим товаром №{mine[0]['number']}: статус «{db.ORDER_STATUS[mine[0]['status']]}»." if both else ""
            return _reply(con, tid, f"{HI}Гарантия на товар «{months['name']}»: {months['warranty_months']} мес. с даты покупки. Для обращения понадобятся номер заказа и описание неисправности.{status}")
        if cat == "promo_code" and re.search(r"вернуть|возврат", t):
            return _reply(con, tid, rules.faq("refund", text), category="refund")
        if cat == "other" and not re.search(r"контакт|телефон|номер|график|режим|часы|работает|работаете|адрес|магазин|пункт|находи|связаться|позвонить|почт|email|e-mail", t):
            return _reply(con, tid, HI + rules.UNKNOWN)
        if cat in rules.TOPIC and not rules.TOPIC[cat].search(t):
            return _reply(con, tid, HI + rules.UNKNOWN)
        return _reply(con, tid, rules.faq(cat, text))
    if cat == "payment" and re.search(r"ошибк|не проход|не могу оплат|не получается оплат|отклон", t):
        return _reply(con, tid, SORRY + "Напишите, пожалуйста, способ оплаты и текст ошибки, можно скриншотом. Данные карты не присылайте.", "waiting", "details")
    if cat == "delivery" and re.search(r"пуст(ая|ой|ую)|не хватает|разбит|поврежд|вскрыт|промок", t):
        cat = "product_issue"
        act = "request_additional_info"
        _update(con, tid, category=cat, priority="high")
    if cat in ("product_issue", "warranty") and act == "request_additional_info":
        if photo:
            return _escalate(con, tid, "Клиент прислал фото проблемы")
        if len(mine) == 1:
            _update(con, tid, order_id=mine[0]["id"])
            return _reply(con, tid, SORRY + f"Вижу ваш заказ №{mine[0]['number']} ({_items(con, mine[0])}). Опишите, пожалуйста, проблему и пришлите фото: мы проверим и предложим решение.", "waiting", "details")
        return _reply(con, tid, SORRY + "Пришлите, пожалуйста, номер заказа, описание проблемы и фото: мы проверим и предложим решение.", "waiting", "details")
    if cat == "payment" and act == "request_additional_info" and re.search(r"цен|корзин|дороже|сумм", t):
        return _reply(con, tid, SORRY + "Пришлите, пожалуйста, название товара и скриншот с ценой: мы проверим расхождение.", "waiting", "details")
    if cat == "account" and re.search(r"(забыл|не помн|сброс|восстанов|вылетел).{0,40}парол|парол.{0,40}(забыл|не помн|сброс|восстанов|вылетел)", t):
        return _reply(con, tid, rules.faq("account", "пароль"), action="provide_information")
    if cat == "account":
        return _reply(con, tid, SORRY + "Опишите, пожалуйста, что происходит при входе, и укажите e-mail или телефон аккаунта. Пароль и коды из SMS не присылайте.", "waiting", "details")
    if act == "request_additional_info":
        if cat == "payment" and not rules.TOPIC["payment"].search(t) and not re.search(r"заказ|чек|ошибк", t):
            cat = "other"
        if cat == "other" and m["sentiment"] == "negative":
            return _reply(con, tid, SORRY + "Расскажите, пожалуйста, что случилось: проблема с заказом, оплатой, возвратом или товаром? Если удобнее с человеком, напишите «позовите оператора».")
        act = {"delivery": "check_order_status", "payment": "check_payment_status", "refund": "initiate_refund", "cancellation": "cancel_order"}.get(cat)
        if not act:
            return _reply(con, tid, HI + "Уточните, пожалуйста, ваш вопрос: он о заказе, оплате, возврате или товаре?")
    if cat == "refund" and act in ("check_order_status", "initiate_refund") and re.search(r"(когда|где|\bне приш|не верн|нет|статус|пусто|провер|уточн|жду).{0,60}(деньг|возврат|перевод)|(деньг|возврат|перевод).{0,60}(когда|где|\bне приш|не верн|нет|статус|пусто|пока)", t):
        act = "refund_status"
    return _with_order(con, tid, act, customer, text)


def _same_topic(new, old):
    return new in (old, "other") or {new, old} <= {"product_issue", "warranty", "refund"}


def handle(con, chat_id, text, photo="", customer_id=None):
    """Обработать сообщение клиента. chat_id > 0 - Telegram, отрицательный - песочница."""
    original = text.strip()[:4096]
    text = rules.fix_typing(original)
    customer = con.execute("SELECT * FROM customers WHERE " + ("id=?" if customer_id else "telegram_id=?"), (customer_id or chat_id,)).fetchone()
    # продолжаем то обращение, где было последнее сообщение: оператор мог ответить и по более раннему
    last = con.execute("SELECT t.* FROM tickets t JOIN messages m ON m.ticket_id=t.id WHERE t.chat_id=? ORDER BY m.id DESC LIMIT 1", (chat_id,)).fetchone()
    waiting = last["waiting"] if last and last["status"] == "waiting" else ""

    # оператор уже ведёт диалог: просто передаём ему сообщение
    if last and last["status"] == "operator" and con.execute("SELECT 1 FROM messages WHERE ticket_id=? AND sender='operator'", (last["id"],)).fetchone():
        _message(con, last["id"], "customer", text, photo)
        return Answer(ticket_id=last["id"])
    # продолжение прошлого вопроса
    if waiting.startswith("order:") and rules.order_numbers(text) and len(text) < 40:
        first = con.execute("SELECT text FROM messages WHERE ticket_id=? ORDER BY id LIMIT 1", (last["id"],)).fetchone()["text"]
        _message(con, last["id"], "customer", text)
        # исходный вопрос нужен для смысла, номер берём только из нового сообщения
        question = re.sub(r"\d{4,}", "", first)
        return _with_order(con, last["id"], waiting.split(":")[1], customer, f"{question} №{rules.order_numbers(text)[0]}")
    # «о каком заказе речь?» - «рюкзак»
    if waiting.startswith("order:") and customer and len(text.split()) <= 5 and "?" not in text and not rules.TROUBLE.search(rules.norm(text)):
        chosen = _orders_by_product(con, customer, text)
        if len(chosen) == 1:
            first = con.execute("SELECT text FROM messages WHERE ticket_id=? ORDER BY id LIMIT 1", (last["id"],)).fetchone()["text"]
            _message(con, last["id"], "customer", original)
            return _do(con, last["id"], waiting.split(":")[1], chosen[0], first)
    if waiting.startswith("order:") and customer and re.fullmatch(r"\W*(все|про все|все сразу|все заказы|любой|обо всех)\W*", rules.norm(text)):
        _message(con, last["id"], "customer", original)
        return _reply(con, last["id"], "Ваши заказы:\n\n" + orders_list(con, customer))
    if customer and last and last["order_id"] and (rules.UNDO.fullmatch(rules.norm(text)) or waiting.startswith("confirm:cancel") and re.search(r"деньг", rules.norm(text)) and "?" in text):
        order = con.execute("SELECT * FROM orders WHERE id=? AND customer_id=?", (last["order_id"], customer["id"])).fetchone()
        if order and order["status"] == "cancelled" and last["action"] == "cancel_order":
            _message(con, last["id"], "customer", original)
            return _reply(con, last["id"], rules.NO_UNDO)
        if order and waiting and re.search(r"деньг", rules.norm(text)):
            money = "Да, деньги вернутся в течение 3–10 рабочих дней тем же способом." if order["payment_status"] == "paid" else "Этот заказ ещё не оплачен, поэтому возвращать нечего."
            _message(con, last["id"], "customer", original)
            return _reply(con, last["id"], f"{money} Отменить заказ №{order['number']}?", "waiting", waiting, [("Да, отменить", f"y:{last['id']}"), ("Нет", f"n:{last['id']}")])
    # возврат только что оформлен, и клиент спрашивает о деньгах: речь о том же заказе
    if customer and last and last["order_id"] and len(text) < 45 and rules.REFUND_WHEN.fullmatch(rules.norm(text)):
        order = con.execute("SELECT * FROM orders WHERE id=? AND customer_id=?", (last["order_id"], customer["id"])).fetchone()
        if order and last["status"] == "answered" and order["status"] in ("return_requested", "returned", "cancelled"):
            _message(con, last["id"], "customer", original)
            return _do(con, last["id"], "refund_status", order, text)
    if waiting == "promo" and re.fullmatch(r"\W*[A-Za-z0-9]{3,20}\W*", text):
        _message(con, last["id"], "customer", text)
        return _promo(con, last["id"], text)
    if waiting == "details" and photo:
        _message(con, last["id"], "customer", text or "[фото]", photo)
        return _escalate(con, last["id"], "Клиент прислал фото и описание")
    said = rules.norm(text).strip(" .!")
    if waiting.startswith("confirm:") and (rules.YES.fullmatch(said) or rules.says_no(text)):
        return press(con, chat_id, ("y" if rules.YES.fullmatch(said) else "n") + f":{last['id']}", customer_id)

    # модель вызываем до первой записи, чтобы не держать базу занятой
    crisis = bool(rules.CRISIS.search(rules.norm(text)))
    rule = ("Клиенту нужна срочная человеческая помощь", "other", "critical") if crisis else rules.must_escalate(text)
    model, raw, error, started = None, "", "", time.monotonic()
    summary = "" if rule or photo else rules.orders_question(text)
    simple = "summary" if summary else "greeting" if rules.is_greeting(text) else "photo" if photo and not text else "unsubscribe" if not rule and rules.is_unsubscribe(text) else "orders" if not rule and not photo and rules.asks_my_orders(text) else "talk" if not rule and not photo and rules.small_talk(text) else ""
    if not simple and not crisis:
        try:
            model, raw = llm.classify(_for_model(text))
        except llm.ModelError as e:
            error = str(e)
    seconds = round(time.monotonic() - started, 1)

    if waiting == "details" and model and not rule and (model["category"] in (last["category"], "other", "product_issue", "warranty")) and "?" not in text:
        _message(con, last["id"], "customer", text)
        return _escalate(con, last["id"], "Клиент прислал описание")

    # обращение уже ждёт оператора, и клиент дополняет его: не заводим новое
    if last and last["status"] == "operator" and not rule and "?" not in text and (
            simple == "photo" or model and _same_topic(model["category"], last["category"]) and model["sentiment"] != "positive" and model["action"] != "cancel_order"):
        _message(con, last["id"], "customer", text or "[фото]", photo)
        note = f"Добавил это к обращению №{last['id']}. Специалист увидит и ответит вам здесь."
        _message(con, last["id"], "bot", note)
        return Answer(note, ticket_id=last["id"])

    if last and last["status"] == "operator" and not rule and len(text) < 60 and rules.HURRY.search(rules.norm(text)) and not _orders_by_product(con, customer, text) and not re.search(r"заказ|посылк", rules.norm(text)):
        _message(con, last["id"], "customer", original, photo)
        note = f"Обращение №{last['id']} уже у специалиста, я передал, что вы ждёте. Он ответит вам здесь."
        _message(con, last["id"], "bot", note)
        return Answer(note, ticket_id=last["id"])

    m = model or dict(category="other", priority="medium", sentiment="neutral", action="", needs_human=False, response="")
    tid = con.execute("INSERT INTO tickets(chat_id, customer_id, status, category, priority, sentiment, action, model_raw, draft, seconds, created_at) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (chat_id, customer["id"] if customer else None, "answered", m["category"], m["priority"], m["sentiment"],
                                                        m["action"], raw, m["response"], seconds, db.now())).lastrowid
    _message(con, tid, "customer", original or "[фото]", photo)
    if customer:
        named = rules.order_numbers(text)
        order = next((o for o in db.customer_orders(con, customer["id"]) if o["number"].upper() in named), None)
        if order:
            _update(con, tid, order_id=order["id"])

    if crisis:
        return _reply(con, tid, rules.CRISIS_TEXT, "operator", needs_human=1, reason=rule[0], action="escalate_to_operator", category="other", priority="critical", sentiment="negative")
    if simple == "talk":
        return _reply(con, tid, rules.small_talk(text), priority="low", action="provide_information")
    if rule:
        why, cat, prio = rule
        extra = " Рекомендуем как можно скорее сменить пароль." if "взлом" in why else ""
        return _escalate(con, tid, "Правило: " + why, extra, category=cat or m["category"], priority=max(prio, m["priority"], key=["low", "medium", "high", "critical"].index))
    if simple == "greeting":
        return _reply(con, tid, HI + "Я помогу с заказом, доставкой, оплатой, возвратом, гарантией и промокодами. Что вас интересует?", priority="low")
    if simple == "summary":
        return _reply(con, tid, HI + orders_summary(con, customer, summary), category="payment", priority="low", action="check_payment_status")
    if simple == "orders":
        listed = orders_list(con, customer)
        return _reply(con, tid, HI + ("Ваши заказы:\n\n" if listed.startswith("№") else "") + listed, category="delivery", priority="low", action="check_order_status")
    if simple == "photo":
        return _reply(con, tid, "Получил фото. Опишите, пожалуйста, что случилось, и укажите номер заказа.", "waiting", "details", category="product_issue")
    if simple == "unsubscribe":
        return _reply(con, tid, rules.UNSUB, category="account", priority="low", action="provide_information")
    if error:
        return _escalate(con, tid, "Модель не ответила: " + error)
    return _route(con, tid, m, text, customer, photo)


def press(con, chat_id, data, customer_id=None):
    """Нажатие кнопки: o:<обращение>:<заказ>, y:<обращение>, n:<обращение>"""
    stale = Answer("Эта кнопка уже не действует. Напишите вопрос ещё раз, пожалуйста.")
    m = re.fullmatch(r"([oyn]):(\d+)(?::(\d+))?", data)
    t = m and con.execute("SELECT * FROM tickets WHERE id=? AND chat_id=?", (int(m[2]), chat_id)).fetchone()
    customer = con.execute("SELECT * FROM customers WHERE " + ("id=?" if customer_id else "telegram_id=?"), (customer_id or chat_id,)).fetchone()
    if not t or not customer or t["customer_id"] != customer["id"] or t["status"] != "waiting":
        return stale
    kind, _, act = t["waiting"].partition(":")
    if m[1] == "o" and kind == "order" and m[3]:
        order = con.execute("SELECT * FROM orders WHERE id=? AND customer_id=?", (int(m[3]), customer["id"])).fetchone()
        if not order:
            return stale
        first = con.execute("SELECT text FROM messages WHERE ticket_id=? ORDER BY id LIMIT 1", (t["id"],)).fetchone()["text"]
        _message(con, t["id"], "customer", f"Выбран заказ №{order['number']}")
        return _do(con, t["id"], act, order, first)
    if m[1] in "yn" and kind == "confirm":
        order = con.execute("SELECT * FROM orders WHERE id=? AND customer_id=?", (t["order_id"], customer["id"])).fetchone()
        _message(con, t["id"], "customer", "Да" if m[1] == "y" else "Нет")
        if m[1] == "n":
            return _reply(con, t["id"], "Хорошо, ничего не меняем.")
        # статус мог измениться, пока клиент думал
        if act == "cancel_order" and order["status"] in ("new", "assembling"):
            db.set_order_status(con, order["id"], "cancelled", "refund_pending" if order["payment_status"] == "paid" else None)
            money = " Деньги вернутся в течение 3–10 рабочих дней тем же способом, которым вы платили." if order["payment_status"] == "paid" else ""
            return _reply(con, t["id"], f"Заказ №{order['number']} отменён.{money}")
        if act == "initiate_refund" and order["status"] == "delivered":
            db.set_order_status(con, order["id"], "return_requested")
            return _reply(con, t["id"], f"Возврат по заказу №{order['number']} оформлен. Деньги вернутся в течение 3–10 рабочих дней после получения товара на склад.")
        return _do(con, t["id"], act, order, "")
    return stale


def operator_reply(con, ticket_id, text):
    """Ответ из админки. Бот увидит delivered=0 и отправит его в Telegram."""
    t = con.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
    _message(con, ticket_id, "operator", text, delivered=0 if t["chat_id"] > 0 else 1)
    _update(con, ticket_id, status="operator", waiting="", needs_human=1)
