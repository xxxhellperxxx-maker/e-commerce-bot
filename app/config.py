import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA = ROOT / "app" / "data"
DB_PATH = Path(os.getenv("SUPPORT_DB") or DATA / "support.sqlite3")
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()     # задан - работаем с PostgreSQL (так в Docker), пуст - с файлом SQLite
UPLOADS = DATA / "uploads"
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "ecommerce-support")
OLLAMA_THREADS = int(os.getenv("OLLAMA_THREADS") or 0)     # 0 - Ollama решает сама; в контейнере без видеокарты ставим 4
REPLY_MODE = os.getenv("REPLY_MODE", "templates")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
