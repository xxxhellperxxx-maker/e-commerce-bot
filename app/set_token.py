"""Спрашивает токен бота, не показывая его на экране, и сохраняет в .env. Запуск: uv run python -m app.set_token"""
import re
import sys
from getpass import getpass

from .config import ROOT

token = getpass("Вставьте токен от @BotFather и нажмите Enter (символы не видны): ").strip()
if not re.fullmatch(r"\d{6,}:[\w-]{30,}", token):
    sys.exit("Это не похоже на токен. Запустите команду ещё раз.")
env = ROOT / ".env"
lines = [l for l in env.read_text(encoding="utf-8").splitlines() if not l.startswith("TELEGRAM_BOT_TOKEN=")] if env.exists() else []
env.write_text("\n".join([*lines, f"TELEGRAM_BOT_TOKEN={token}"]) + "\n", encoding="utf-8")
env.chmod(0o600)
print("Токен сохранён в .env")
