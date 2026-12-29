"""Запрос к дообученной модели через Ollama."""
import json
import re

import httpx

from . import config
from .prompt import ACTIONS, CATEGORIES, PRIORITIES, SENTIMENTS, SYSTEM


# Ollama не даст модели выйти за эту схему: выдуманных категорий и действий не будет
SCHEMA = dict(type="object", properties=dict(
    category=dict(type="string", enum=CATEGORIES), priority=dict(type="string", enum=PRIORITIES), sentiment=dict(type="string", enum=SENTIMENTS),
    recommended_action=dict(type="string", enum=ACTIONS), needs_human=dict(type="string", enum=["yes", "no"]),
    entities=dict(type="object", properties=dict(order_id=dict(type="string"), promo_code=dict(type="string"))), response=dict(type="string")),
    required=["category", "priority", "sentiment", "recommended_action", "needs_human", "entities", "response"])


class ModelError(Exception):
    pass


def parse(raw):
    m = re.search(r"\{.*\}", raw, re.S)
    try:
        data = json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        raise ModelError("модель вернула не JSON")
    for key, allowed in (("category", CATEGORIES), ("priority", PRIORITIES), ("sentiment", SENTIMENTS), ("recommended_action", ACTIONS)):
        if data.get(key) not in allowed:
            raise ModelError(f"недопустимое значение {key}: {str(data.get(key))[:40]}")
    return dict(category=data["category"], priority=data["priority"], sentiment=data["sentiment"], action=data["recommended_action"],
                needs_human=data.get("needs_human") == "yes", response=str(data.get("response", "")))


def classify(text):
    """Возвращает (метки, сырой ответ). Формат ChatML собираем сами: он тот же, что при обучении."""
    clean = text.replace("<|im_start|>", "").replace("<|im_end|>", "")
    prompt = f"<|im_start|>system\n{SYSTEM}<|im_end|>\n<|im_start|>user\n{clean}<|im_end|>\n<|im_start|>assistant\n"
    try:
        r = httpx.post(config.OLLAMA_URL + "/api/generate", timeout=90, json=dict(
            model=config.OLLAMA_MODEL, prompt=prompt, raw=True, stream=False, format=SCHEMA, keep_alive="30m",
            options=dict(temperature=0, num_ctx=2048, num_predict=400, stop=["<|im_end|>"], **(dict(num_thread=config.OLLAMA_THREADS) if config.OLLAMA_THREADS else {}))))
        if r.status_code == 404:
            raise ModelError(f"в Ollama нет модели {config.OLLAMA_MODEL}")
        r.raise_for_status()
        raw = r.json()["response"]
    except httpx.HTTPError as e:
        raise ModelError(f"Ollama недоступна ({type(e).__name__})") from e
    return parse(raw), raw


def status():
    try:
        names = [m["name"] for m in httpx.get(config.OLLAMA_URL + "/api/tags", timeout=2).json()["models"]]
    except (httpx.HTTPError, KeyError, ValueError):
        return "Ollama не запущена"
    ok = any(n == config.OLLAMA_MODEL or n.split(":")[0] == config.OLLAMA_MODEL for n in names)
    return "" if ok else f"В Ollama нет модели {config.OLLAMA_MODEL}"
