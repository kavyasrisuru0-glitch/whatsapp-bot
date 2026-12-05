import os, sqlite3, httpx
from datetime import date
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Response
from anthropic import AsyncAnthropic

load_dotenv()
app = FastAPI()
claude = AsyncAnthropic()
MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")
WA_TOKEN = os.environ["WA_TOKEN"]
WA_PHONE_ID = os.environ["WA_PHONE_ID"]
VERIFY_TOKEN = os.environ["WA_VERIFY_TOKEN"]
FREE_DAILY = int(os.getenv("FREE_DAILY_MESSAGES", "20"))

SYSTEM = (
    "You are a friendly AI assistant on WhatsApp for everyone. "
    "Reply in the same language the user writes in (Telugu, Hindi or English). "
    "Keep answers short and clear. For medical, legal or money questions, "
    "give general info and suggest a professional."
)

db = sqlite3.connect("bot.db", check_same_thread=False)
db.executescript("""
CREATE TABLE IF NOT EXISTS users(
  phone TEXT PRIMARY KEY, status TEXT DEFAULT 'free',
  minutes_balance REAL DEFAULT 0, free_calls_used INTEGER DEFAULT 0,
  day TEXT, msgs_today INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT, role TEXT, content TEXT);
""")


def get_user(phone):
    db.execute("INSERT OR IGNORE INTO users(phone, day) VALUES(?, ?)", (phone, str(date.today())))
    row = db.execute("SELECT status, day, msgs_today FROM users WHERE phone=?", (phone,)).fetchone()
    status, day, n = row
    if day != str(date.today()):
        db.execute("UPDATE users SET day=?, msgs_today=0 WHERE phone=?", (str(date.today()), phone))
        n = 0
    db.commit()
    return status, n


def history(phone, limit=10):
    rows = db.execute(
        "SELECT role, content FROM messages WHERE phone=? ORDER BY id DESC LIMIT ?", (phone, limit)
    ).fetchall()
    return [{"role": r, "content": c} for r, c in reversed(rows)]


async def send_wa(to, text):
    async with httpx.AsyncClient() as c:
        await c.post(
            f"https://graph.facebook.com/v20.0/{WA_PHONE_ID}/messages",
            headers={"Authorization": f"Bearer {WA_TOKEN}"},
            json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}},
        )


@app.get("/webhook")
async def verify(request: Request):
    q = request.query_params
    if q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == VERIFY_TOKEN:
        return Response(q.get("hub.challenge"), media_type="text/plain")
    return Response(status_code=403)


@app.post("/webhook")
async def receive(request: Request):
    data = await request.json()
    try:
        msg = data["entry"][0]["changes"][0]["value"]["messages"][0]
    except (KeyError, IndexError):
        return {"ok": True}  # status updates etc.

    phone = msg["from"]
    if msg.get("type") != "text":
        await send_wa(phone, "Ippudu text matrame ardham chesukuntanu. Text pampandi 🙂")
        return {"ok": True}

    text = msg["text"]["body"]
    status, n = get_user(phone)

    if status == "blocked":
        return {"ok": True}
    if status == "free" and n >= FREE_DAILY:
        await send_wa(phone, "Ee roju free messages aipoyayi. Plan activate cheyyadaniki 'PLAN' ani pampandi.")
        return {"ok": True}

    db.execute("INSERT INTO messages(phone, role, content) VALUES(?,?,?)", (phone, "user", text))
    db.execute("UPDATE users SET msgs_today = msgs_today + 1 WHERE phone=?", (phone,))
    db.commit()

    try:
        r = await claude.messages.create(
            model=MODEL, max_tokens=500, system=SYSTEM, messages=history(phone)
        )
        reply = r.content[0].text
    except Exception:
        reply = "Konchem technical problem. Konchem sepu tarvata try cheyyandi."

    db.execute("INSERT INTO messages(phone, role, content) VALUES(?,?,?)", (phone, "assistant", reply))
    db.commit()
    await send_wa(phone, reply)
    return {"ok": True}
