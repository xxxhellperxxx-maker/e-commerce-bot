"""Админка. Запуск: uv run uvicorn app.admin:app --port 8000   (только для этого компьютера)"""
import re
import secrets
from contextlib import asynccontextmanager
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import config, db, llm, support

PRIORITY = {"low": "Низкий", "medium": "Средний", "high": "Высокий", "critical": "Критический"}
SENTIMENT = {"positive": "Позитивный", "neutral": "Нейтральный", "negative": "Негативный"}
CATEGORY = {"delivery": "Доставка", "refund": "Возврат", "payment": "Оплата", "cancellation": "Отмена", "product_issue": "Товар", "warranty": "Гарантия",
            "promo_code": "Промокоды", "account": "Аккаунт", "other": "Другое", "off_topic": "Не о магазине"}
ACTION = {"provide_information": "Дать информацию", "check_order_status": "Проверить заказ", "check_payment_status": "Проверить оплату",
          "check_promo_code": "Проверить промокод", "initiate_refund": "Оформить возврат", "cancel_order": "Отменить заказ",
          "request_additional_info": "Запросить данные", "escalate_to_operator": "Передать оператору", "refuse_off_topic": "Вежливо отказать"}

basic = HTTPBasic(auto_error=False)


def guard(request: Request, cred: Annotated[HTTPBasicCredentials | None, Depends(basic)]):
    if config.ADMIN_PASSWORD:
        ok = cred and secrets.compare_digest(cred.username.encode(), b"admin") and secrets.compare_digest(cred.password.encode(), config.ADMIN_PASSWORD.encode())
        if not ok:
            raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})
    # чужой сайт, открытый в том же браузере, не должен отправлять формы в админку
    origin = request.headers.get("origin")
    if request.method == "POST" and origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Запрос с другого сайта")


@asynccontextmanager
async def lifespan(_):
    db.init()
    yield


app = FastAPI(title="Поддержка магазина", dependencies=[Depends(guard)], lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
templates = Jinja2Templates(directory=config.ROOT / "app" / "templates")
templates.env.globals.update(ORDER=db.ORDER_STATUS, PAYMENT=db.PAYMENT_STATUS, TICKET=db.TICKET_STATUS, PRIORITY=PRIORITY, SENTIMENT=SENTIMENT, CATEGORY=CATEGORY, ACTION=ACTION)
templates.env.filters["dt"] = lambda s: f"{s[8:10]}.{s[5:7]}.{s[:4]} {s[11:16]}" if s else ""
templates.env.filters["rub"] = lambda n: f"{n:,}".replace(",", " ") + " ₽"


def connection():
    with db.session() as con:
        yield con


Con = Annotated[object, Depends(connection, scope="function")]
Text = Annotated[str, Form()]


def page(request, name, **ctx):
    return templates.TemplateResponse(request, name, ctx)


def go(url):
    return RedirectResponse(url, 303)


def one(con, sql, *args):
    row = con.execute(sql, args).fetchone()
    if not row:
        raise HTTPException(404, "Не найдено")
    return row


# ---------- обращения ----------
@app.get("/")
def tickets(request: Request, con: Con, status: str = "", priority: str = ""):
    where, args = ["1=1"], []
    if status in db.TICKET_STATUS:
        where.append("t.status=?"); args.append(status)
    if priority in PRIORITY:
        where.append("t.priority=?"); args.append(priority)
    rows = con.execute(f"""SELECT t.*, c.name AS customer, (SELECT text FROM messages m WHERE m.ticket_id=t.id ORDER BY m.id LIMIT 1) AS text
        FROM tickets t LEFT JOIN customers c ON c.id=t.customer_id WHERE {' AND '.join(where)}
        ORDER BY t.status='operator' DESC, CASE WHEN t.status='operator' THEN CASE t.priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END END, t.id DESC LIMIT 200""", args).fetchall()
    stats = con.execute("SELECT COUNT(*) AS total, SUM(CASE WHEN status='operator' THEN 1 ELSE 0 END) AS operator, SUM(1-needs_human) AS auto, ROUND(CAST(AVG(NULLIF(seconds, 0)) AS NUMERIC), 1) AS seconds FROM tickets").fetchone()
    return page(request, "tickets.html", rows=rows, stats=stats, status=status, priority=priority, problem=llm.status())


@app.get("/tickets/{tid}")
def ticket(request: Request, con: Con, tid: int):
    t = one(con, "SELECT t.*, c.name AS customer, o.number, o.status AS order_status, o.payment_status FROM tickets t LEFT JOIN customers c ON c.id=t.customer_id LEFT JOIN orders o ON o.id=t.order_id WHERE t.id=?", tid)
    return page(request, "ticket.html", t=t, messages=con.execute("SELECT * FROM messages WHERE ticket_id=? ORDER BY id", (tid,)).fetchall())


@app.post("/tickets/{tid}/reply")
def ticket_reply(con: Con, tid: int, text: Text):
    t = one(con, "SELECT status FROM tickets WHERE id=?", tid)
    if t["status"] == "closed":
        raise HTTPException(409, "Обращение закрыто")
    if text.strip():
        support.operator_reply(con, tid, text.strip()[:3500])
    return go(f"/tickets/{tid}")


@app.post("/tickets/{tid}/close")
def ticket_close(con: Con, tid: int):
    con.execute("UPDATE tickets SET status='closed', waiting='' WHERE id=?", (tid,))
    return go("/")


@app.get("/uploads/{name}")
def upload(name: str):
    path = config.UPLOADS / name
    if not re.fullmatch(r"[0-9a-f]{24}\.jpg", name) or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg")


# ---------- клиенты и заказы ----------
@app.get("/customers")
def customers(request: Request, con: Con):
    return page(request, "customers.html", rows=con.execute("SELECT c.*, COUNT(o.id) AS orders FROM customers c LEFT JOIN orders o ON o.customer_id=c.id GROUP BY c.id ORDER BY c.id DESC").fetchall())


@app.post("/customers")
def customer_create(con: Con, name: Text, phone: Text = "", email: Text = ""):
    if not name.strip():
        raise HTTPException(422, "Укажите имя")
    return go(f"/customers/{db.add_customer(con, name.strip(), phone.strip(), email.strip())}")


@app.get("/customers/{cid}")
def customer(request: Request, con: Con, cid: int):
    c = one(con, "SELECT * FROM customers WHERE id=?", cid)
    orders = [(o, db.order_items(con, o["id"])) for o in db.customer_orders(con, cid)]
    path = config.DATA / "bot_username"
    bot = path.read_text().strip() if path.exists() else ""
    return page(request, "customer.html", c=c, orders=orders, products=con.execute("SELECT * FROM products ORDER BY name").fetchall(), bot=bot)


@app.post("/customers/{cid}/unlink")
def customer_unlink(con: Con, cid: int):
    con.execute("UPDATE customers SET telegram_id=NULL, link_code=? WHERE id=?", (db.new_code(), cid))
    return go(f"/customers/{cid}")


@app.post("/customers/{cid}/orders")
async def order_create(request: Request, con: Con, cid: int):
    form = await request.form()
    one(con, "SELECT id FROM customers WHERE id=?", cid)
    items = {int(k[4:]): int(v) for k, v in form.items() if re.fullmatch(r"qty_\d+", k) and re.fullmatch(r"\d{1,4}", str(v)) and int(v) > 0}
    status, payment = form.get("status"), form.get("payment_status")
    if not items or status not in db.ORDER_STATUS or payment not in db.PAYMENT_STATUS:
        raise HTTPException(422, "Выберите хотя бы один товар")
    for pid in items:
        one(con, "SELECT id FROM products WHERE id=?", pid)
    db.add_order(con, cid, items, status, payment, str(form.get("address", "")).strip()[:300])
    return go(f"/customers/{cid}")


@app.post("/orders/{oid}")
def order_update(con: Con, oid: int, status: Text, payment_status: Text):
    o = one(con, "SELECT customer_id FROM orders WHERE id=?", oid)
    if status not in db.ORDER_STATUS or payment_status not in db.PAYMENT_STATUS:
        raise HTTPException(422)
    db.set_order_status(con, oid, status, payment_status)
    return go(f"/customers/{o['customer_id']}")


# ---------- товары и промокоды ----------
@app.get("/products")
def products(request: Request, con: Con):
    return page(request, "products.html", rows=con.execute("SELECT * FROM products ORDER BY id DESC").fetchall())


@app.post("/products")
def product_save(con: Con, name: Text, price: Annotated[int, Form(ge=0)], stock: Annotated[int, Form(ge=0)] = 0,
                 warranty_months: Annotated[int, Form(ge=0)] = 12, pid: Annotated[int, Form()] = 0):
    if not name.strip():
        raise HTTPException(422, "Укажите название")
    if pid:
        con.execute("UPDATE products SET name=?, price=?, stock=?, warranty_months=? WHERE id=?", (name.strip(), price, stock, warranty_months, pid))
    else:
        con.execute("INSERT INTO products(name, price, stock, warranty_months) VALUES(?,?,?,?)", (name.strip(), price, stock, warranty_months))
    return go("/products")


@app.get("/promos")
def promos(request: Request, con: Con):
    return page(request, "promos.html", rows=con.execute("SELECT * FROM promo_codes ORDER BY code").fetchall())


@app.post("/promos")
def promo_create(con: Con, code: Text, discount: Annotated[int, Form(ge=1, le=100)], min_total: Annotated[int, Form(ge=0)] = 0, expires_at: Text = ""):
    code = code.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{4,20}", code) or not re.fullmatch(r"(\d{4}-\d\d-\d\d)?", expires_at):
        raise HTTPException(422, "Код: 4-20 латинских букв и цифр")
    con.execute("INSERT INTO promo_codes VALUES(?,?,?,?,1) ON CONFLICT(code) DO UPDATE SET discount=excluded.discount, min_total=excluded.min_total, expires_at=excluded.expires_at",
                (code, discount, min_total, expires_at or None))
    return go("/promos")


@app.post("/promos/{code}/toggle")
def promo_toggle(con: Con, code: str):
    con.execute("UPDATE promo_codes SET active=1-active WHERE code=?", (code,))
    return go("/promos")


# ---------- песочница: проверка без Telegram ----------
@app.get("/sandbox")
def sandbox(request: Request, con: Con, customer: int = 0):
    people = con.execute("SELECT * FROM customers ORDER BY id").fetchall()
    cid = customer or (people[0]["id"] if people else 0)
    messages = con.execute("SELECT * FROM (SELECT m.* FROM messages m JOIN tickets t ON t.id=m.ticket_id WHERE t.chat_id=? ORDER BY m.id DESC LIMIT 40) AS last_messages ORDER BY id", (-cid,)).fetchall()
    last = con.execute("SELECT * FROM tickets WHERE chat_id=? ORDER BY id DESC LIMIT 1", (-cid,)).fetchone()
    buttons = []
    if last and last["status"] == "waiting":
        if last["waiting"].startswith("order:"):
            buttons = support._order_buttons(con, last["id"], db.customer_orders(con, cid), last["waiting"][6:])
        elif last["waiting"].startswith("confirm:"):
            buttons = [("Да", f"y:{last['id']}"), ("Нет", f"n:{last['id']}")]
    return page(request, "sandbox.html", people=people, cid=cid, messages=messages, last=last, buttons=buttons, problem=llm.status())


@app.post("/sandbox/{cid}")
def sandbox_send(con: Con, cid: int, text: Text = "", button: Text = ""):
    one(con, "SELECT id FROM customers WHERE id=?", cid)
    if button:
        support.press(con, -cid, button, cid)
    elif text.strip():
        support.handle(con, -cid, text, customer_id=cid)
    return go(f"/sandbox?customer={cid}#end")
