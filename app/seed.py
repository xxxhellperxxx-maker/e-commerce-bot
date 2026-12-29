"""Демо-данные: uv run python -m app.seed"""
from . import db

db.init()
print("Демо-данные добавлены" if db.seed() else "В базе уже есть клиенты, ничего не менял")
