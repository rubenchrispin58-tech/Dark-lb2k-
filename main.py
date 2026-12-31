"""
Service unique : interface web de chat + bot Telegram (webhook), tous deux
branchés sur le même appel au modèle via OpenRouter.

Variables d'environnement nécessaires :
  OPENROUTER_API_KEY   (obligatoire)
  TELEGRAM_BOT_TOKEN    (obligatoire pour la partie Telegram)
  OPENROUTER_MODEL      (optionnel, modèle principal, voir défaut ci-dessous)
  OPENROUTER_MODEL_FALLBACK (optionnel, modèle de secours si le premier échoue)
  WEBHOOK_URL           (optionnel : URL publique du service, ex. https://mon-service.onrender.com
                         Si absent, /telegram/set_webhook demande l'URL en paramètre.)
"""

import os
import logging
from collections import OrderedDict
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from prompts import SYSTEM_PROMPT, TELEGRAM_WELCOME, TELEGRAM_RESET_REPLY

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bot")

# ==================== CONFIGURATION ====================
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
OPENROUTER_MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/auto")
OPENROUTER_MODEL_FALLBACK = os.environ.get("OPENROUTER_MODEL_FALLBACK", "meta-llama/llama-3.1-8b-instruct:free")
WEBHOOK_URL = os.environ.get("WEBHOOK_URL", "")

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}" if TELEGRAM_BOT_TOKEN else None

# Mémoire bornée : historique par discussion Telegram (pas de disque, tout en RAM)
MAX_HISTORY_MESSAGES = 16   # nombre de messages gardés par discussion
MAX_TRACKED_CHATS = 300     # nombre de discussions gardées en mémoire au total
telegram_histories: "OrderedDict[int, list]" = OrderedDict()


def _remember(chat_id: int, role: str, content: str) -> None:
    history = telegram_histories.setdefault(chat_id, [])
    history.append({"role": role, "content": content})
    if len(history) > MAX_HISTORY_MESSAGES:
        del history[: len(history) - MAX_HISTORY_MESSAGES]
    telegram_histories.move_to_end(chat_id)
    while len(telegram_histories) > MAX_TRACKED_CHATS:
        telegram_histories.popitem(last=False)


# ==================== APPEL AU MODÈLE (OpenRouter) ====================
async def call_model(messages: list[dict]) -> str:
    if not OPENROUTER_API_KEY:
        raise HTTPException(status_code=500, detail="OPENROUTER_API_KEY manquant côté serveur.")

    payload_messages = [{"role": "system", "content": SYSTEM_PROMPT}, *messages]
    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=30) as client:
        for model in (OPENROUTER_MODEL, OPENROUTER_MODEL_FALLBACK):
            if not model:
                continue
            try:
                res = await client.post(
                    OPENROUTER_URL,
                    headers=headers,
                    json={"model": model, "messages": payload_messages},
                )
                res.raise_for_status()
                data = res.json()
                return data["choices"][0]["message"]["content"]
            except Exception as e:  # on tente le modèle de secours avant d'abandonner
                log.warning("Échec du modèle %s : %s", model, e)
                continue

    raise HTTPException(status_code=502, detail="Tous les modèles ont échoué. Vérifiez OPENROUTER_API_KEY et les modèles configurés.")


# ==================== TELEGRAM ====================
async def tg_send_message(chat_id: int, text: str) -> None:
    if not TELEGRAM_API:
        return
    async with httpx.AsyncClient(timeout=15) as client:
        await client.post(f"{TELEGRAM_API}/sendMessage", json={"chat_id": chat_id, "text": text})


# ==================== CYCLE DE VIE ====================
@asynccontextmanager
async def lifespan(app: FastAPI):
    if TELEGRAM_API and WEBHOOK_URL:
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                await client.post(f"{TELEGRAM_API}/setWebhook", json={"url": f"{WEBHOOK_URL}/telegram/webhook"})
            log.info("Webhook Telegram configuré automatiquement sur %s", WEBHOOK_URL)
        except Exception as e:
            log.warning("Configuration automatique du webhook impossible : %s", e)
    yield


app = FastAPI(lifespan=lifespan)


# ==================== ROUTES WEB ====================
@app.get("/")
async def index():
    return FileResponse("webapp/index.html")


@app.get("/health")
async def health():
    return {"status": "ok"}


class ChatRequest(BaseModel):
    messages: list[dict]  # [{role: "user"|"assistant", content: "..."}]


@app.post("/api/chat")
async def chat(req: ChatRequest):
    # borne défensive : on ne renvoie jamais plus de MAX_HISTORY_MESSAGES vers le modèle
    trimmed = req.messages[-MAX_HISTORY_MESSAGES:]
    reply = await call_model(trimmed)
    return JSONResponse({"reply": reply})


# ==================== ROUTES TELEGRAM ====================
@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    update = await request.json()
    message = update.get("message") or update.get("edited_message")
    if not message:
        return {"ok": True}

    chat_id = message["chat"]["id"]
    text = message.get("text", "")

    if text == "/start":
        await tg_send_message(chat_id, TELEGRAM_WELCOME)
        return {"ok": True}

    if text == "/reset":
        telegram_histories.pop(chat_id, None)
        await tg_send_message(chat_id, TELEGRAM_RESET_REPLY)
        return {"ok": True}

    if not text:
        await tg_send_message(chat_id, "⚠️ Je ne lis que le texte pour l'instant.")
        return {"ok": True}

    _remember(chat_id, "user", text)
    try:
        reply = await call_model(telegram_histories[chat_id])
    except HTTPException as e:
        reply = f"❌ Erreur : {e.detail}"
    _remember(chat_id, "assistant", reply)

    await tg_send_message(chat_id, reply)
    return {"ok": True}


@app.get("/telegram/set_webhook")
async def telegram_set_webhook(url: str | None = None):
    target = url or WEBHOOK_URL
    if not target:
        raise HTTPException(status_code=400, detail="Donnez ?url=https://votre-service.onrender.com ou définissez WEBHOOK_URL.")
    if not TELEGRAM_API:
        raise HTTPException(status_code=500, detail="TELEGRAM_BOT_TOKEN manquant côté serveur.")

    async with httpx.AsyncClient(timeout=15) as client:
        res = await client.post(f"{TELEGRAM_API}/setWebhook", json={"url": f"{target}/telegram/webhook"})
    return res.json()
