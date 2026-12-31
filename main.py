"""
Service unique : interface web de chat (avec outils réels : recherche web,
lecture de page, compression de conversation) + bot Telegram (webhook),
tous deux branchés sur le même agent via OpenRouter.

Variables d'environnement :
  OPENROUTER_API_KEY        (obligatoire)
  TELEGRAM_BOT_TOKEN        (obligatoire pour la partie Telegram)
  TELEGRAM_WEBHOOK_SECRET   (recommandé : vérifie que les requêtes viennent bien de Telegram)
  MODEL_PRIMARY             (défaut : particle-ai/particle-1:free)
  MODEL_FALLBACK            (défaut : deepseek/deepseek-chat-v3-0324:free)
  APP_URL                   (URL publique du service, ex. https://mon-service.onrender.com ;
                             sert à configurer automatiquement le webhook Telegram au démarrage)
"""

import os
import json
import time
import socket
import asyncio
import ipaddress
import logging
from collections import OrderedDict
from contextlib import asynccontextmanager
from typing import Any

import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI, Request, HTTPException, Header, BackgroundTasks
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from prompts import (
    SYSTEM_PROMPT,
    TELEGRAM_WELCOME,
    TELEGRAM_RESET_REPLY,
    STATUS_SEARCHING,
    STATUS_READING,
    STATUS_COMPRESSING,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bot")

# ==================== CONFIGURATION ====================
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
MODEL_PRIMARY = os.environ.get("MODEL_PRIMARY", "particle-ai/particle-1:free")
MODEL_FALLBACK = os.environ.get("MODEL_FALLBACK", "deepseek/deepseek-chat-v3-0324:free")
APP_URL = os.environ.get("APP_URL") or os.environ.get("WEBHOOK_URL", "")

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}" if TELEGRAM_BOT_TOKEN else None

MAX_IMAGES_PER_MESSAGE = 5
TOOL_MAX_ITER = 3
COMPRESSION_TRIGGER = 20   # au-delà de ce nombre de messages, on compresse
COMPRESSION_KEEP = 8       # nombre de messages récents gardés tels quels

# Mémoire bornée côté Telegram (pas de disque : tout en RAM)
MAX_HISTORY_MESSAGES = 24
MAX_TRACKED_CHATS = 300
telegram_histories: "OrderedDict[int, list]" = OrderedDict()


def _remember(chat_id: int, role: str, content: Any) -> None:
    history = telegram_histories.setdefault(chat_id, [])
    history.append({"role": role, "content": content})
    if len(history) > MAX_HISTORY_MESSAGES:
        del history[: len(history) - MAX_HISTORY_MESSAGES]
    telegram_histories.move_to_end(chat_id)
    while len(telegram_histories) > MAX_TRACKED_CHATS:
        telegram_histories.popitem(last=False)


# ==================== OUTILS RÉELS (le bot les exécute vraiment) ====================
HTTP_UA = "Mozilla/5.0 (compatible; ChatBot/1.0)"

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Cherche sur le web et renvoie les meilleurs résultats (titre, extrait, lien).",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "La requête de recherche"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": "Récupère et lit le contenu texte d'une page web précise.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "L'URL complète à lire"}},
                "required": ["url"],
            },
        },
    },
]


async def tool_web_search(query: str) -> str:
    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": HTTP_UA}) as client:
        res = await client.get("https://html.duckduckgo.com/html/", params={"q": query})
    soup = BeautifulSoup(res.text, "html.parser")
    results = []
    for r in soup.select(".result")[:5]:
        title_el = r.select_one(".result__title")
        snippet_el = r.select_one(".result__snippet")
        link_el = r.select_one(".result__url")
        if not title_el:
            continue
        results.append(
            f"- {title_el.get_text(strip=True)} ({link_el.get_text(strip=True) if link_el else ''})\n"
            f"  {snippet_el.get_text(strip=True) if snippet_el else ''}"
        )
    return "\n".join(results) if results else "Aucun résultat trouvé."


async def verifier_adresse_publique(requete: httpx.Request) -> None:
    """Refuse les adresses internes (localhost, réseau privé), y compris après une redirection."""
    infos = await asyncio.to_thread(socket.getaddrinfo, requete.url.host, None)
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("adresse interne non autorisée")

async def tool_fetch_url(url: str) -> str:
    async with httpx.AsyncClient(
        timeout=15,
        headers={"User-Agent": HTTP_UA},
        follow_redirects=True,
        event_hooks={"request": [verifier_adresse_publique]},
    ) as client:
        res = await client.get(url)
    res.raise_for_status()
    soup = BeautifulSoup(res.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer"]):
        tag.decompose()
    text = " ".join(soup.get_text(separator=" ").split())
    return text[:4000]


async def run_tool(name: str, args: dict) -> str:
    try:
        if name == "web_search":
            return await tool_web_search(args.get("query", ""))
        if name == "fetch_url":
            return await tool_fetch_url(args.get("url", ""))
        return f"Outil inconnu : {name}"
    except Exception as e:
        return f"Erreur de l'outil {name} : {e}"


# ==================== VALIDATION DES MESSAGES (images oui, vidéos non) ====================
def validate_messages(messages: list[dict]) -> None:
    for m in messages:
        content = m.get("content")
        if not isinstance(content, list):
            continue
        image_count = 0
        for part in content:
            ptype = part.get("type")
            if ptype not in ("text", "image_url"):
                raise HTTPException(status_code=400, detail=f"Type de contenu non autorisé : {ptype}")
            if ptype == "image_url":
                image_count += 1
        if image_count > MAX_IMAGES_PER_MESSAGE:
            raise HTTPException(status_code=400, detail=f"Maximum {MAX_IMAGES_PER_MESSAGE} images par message.")


# ==================== APPEL OPENROUTER ====================
async def call_openrouter(messages: list[dict], model: str, use_tools: bool) -> dict:
    if not OPENROUTER_API_KEY:
        raise HTTPException(status_code=500, detail="OPENROUTER_API_KEY manquant côté serveur.")
    headers = {"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json"}
    payload = {"model": model, "messages": messages}
    if use_tools:
        payload["tools"] = TOOLS_SCHEMA
        payload["tool_choice"] = "auto"
    async with httpx.AsyncClient(timeout=60) as client:
        res = await client.post(OPENROUTER_URL, headers=headers, json=payload)
        res.raise_for_status()
        return res.json()


def sans_images(messages: list[dict]) -> list[dict]:
    """Remplace les images par « [image] » : leur contenu brut noierait le résumé."""
    propres = []
    for m in messages:
        contenu = m.get("content")
        if isinstance(contenu, list):
            contenu = " ".join(x.get("text", "") if x.get("type") == "text" else "[image]" for x in contenu)
        propres.append({"role": m.get("role"), "content": contenu})
    return propres

async def summarize(messages_to_compress: list[dict]) -> str:
    """Compresse une tranche d'historique en un court résumé, via le modèle lui-même."""
    prompt = [
        {"role": "system", "content": "Résume cette conversation en quelques phrases denses, en gardant les faits et décisions importantes, pas le style."},
        {"role": "user", "content": json.dumps(sans_images(messages_to_compress), ensure_ascii=False)[:40000]},
    ]
    data = await call_openrouter(prompt, MODEL_FALLBACK, use_tools=False)
    return data["choices"][0]["message"]["content"]


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def evenement_final(data: dict, model: str, debut: float) -> str:
    """Réponse finale, avec le modèle réellement utilisé, les tokens et la durée."""
    return sse("final", {
        "text": data["choices"][0]["message"].get("content") or "(réponse vide du modèle)",
        "model": model,
        "tokens": (data.get("usage") or {}).get("total_tokens"),
        "seconds": round(time.monotonic() - debut, 1),
    })

async def run_agent(messages: list[dict], choix: str = "primary"):
    """Générateur : produit des événements SSE (status, compressed, final, error)."""
    debut = time.monotonic()

    # Compression si l'historique devient trop lourd
    if len(messages) > COMPRESSION_TRIGGER:
        yield sse("status", {"text": STATUS_COMPRESSING})
        head, tail = messages[:-COMPRESSION_KEEP], messages[-COMPRESSION_KEEP:]
        try:
            summary = await summarize(head)
            messages = [{"role": "system", "content": f"[RÉSUMÉ DE LA CONVERSATION PRÉCÉDENTE] {summary}"}, *tail]
            yield sse("compressed", {"messages": messages})
        except Exception as e:
            log.warning("Compression échouée : %s", e)

    working = [{"role": "system", "content": SYSTEM_PROMPT}, *messages]

    # Le modèle choisi passe en premier, l'autre sert de secours
    premier, second = (MODEL_FALLBACK, MODEL_PRIMARY) if choix == "fallback" else (MODEL_PRIMARY, MODEL_FALLBACK)
    for model, use_tools in ((premier, True), (premier, False), (second, False)):
        try:
            for _ in range(TOOL_MAX_ITER):
                data = await call_openrouter(working, model, use_tools)
                choice = data["choices"][0]["message"]
                tool_calls = choice.get("tool_calls")

                if not tool_calls:
                    yield evenement_final(data, model, debut)
                    return

                working.append(choice)
                for call in tool_calls:
                    fn = call["function"]["name"]
                    try:
                        args = json.loads(call["function"].get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    if fn == "web_search":
                        yield sse("status", {"text": STATUS_SEARCHING.format(query=args.get("query", ""))})
                    elif fn == "fetch_url":
                        yield sse("status", {"text": STATUS_READING.format(url=args.get("url", ""))})
                    result = await run_tool(fn, args)
                    working.append({"role": "tool", "tool_call_id": call["id"], "content": result})
            # trop d'itérations d'outils : on redemande une réponse finale sans outils
            data = await call_openrouter(working, model, use_tools=False)
            yield evenement_final(data, model, debut)
            return
        except Exception as e:
            log.warning("Échec avec le modèle %s (tools=%s) : %s", model, use_tools, e)
            continue

    yield sse("error", {"text": "Tous les modèles ont échoué. Vérifiez OPENROUTER_API_KEY et les modèles configurés."})


# ==================== TELEGRAM ====================
async def tg_api(method: str, **payload) -> dict:
    payload = {cle: v for cle, v in payload.items() if v is not None}
    async with httpx.AsyncClient(timeout=20) as client:
        res = await client.post(f"{TELEGRAM_API}/{method}", json=payload)
        data = res.json()
    if not data.get("ok"):
        log.warning("Telegram a refusé %s : %s", method, data.get("description"))
    return data


def split_markdown_blocks(text: str) -> list[tuple[str, str]]:
    """Découpe en segments (type, contenu) : 'text' ou 'code'."""
    parts, buf, in_code, lang = [], [], False, ""
    lines = text.split("\n")
    code_lines = []
    text_lines = []
    for line in lines:
        if line.strip().startswith("```"):
            if not in_code:
                if text_lines:
                    parts.append(("text", "\n".join(text_lines).strip()))
                    text_lines = []
                in_code = True
                lang = line.strip()[3:]
                code_lines = []
            else:
                parts.append(("code", "\n".join(code_lines)))
                in_code = False
        elif in_code:
            code_lines.append(line)
        else:
            text_lines.append(line)
    if text_lines:
        parts.append(("text", "\n".join(text_lines).strip()))
    if in_code and code_lines:
        parts.append(("code", "\n".join(code_lines)))
    return [p for p in parts if p[1].strip()]


def escape_html(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def decouper(texte: str, taille: int = 4000) -> list[str]:
    """Telegram refuse les messages de plus de 4096 caractères : on coupe, si possible en fin de ligne."""
    morceaux = []
    while len(texte) > taille:
        coupe = texte.rfind("\n", 0, taille)
        if coupe <= 0:
            coupe = taille
        morceaux.append(texte[:coupe])
        texte = texte[coupe:].removeprefix("\n")
    morceaux.append(texte)
    return [m for m in morceaux if m.strip()]

async def send_telegram_reply(chat_id: int, text: str) -> None:
    """Envoie la réponse en plusieurs messages : le code à part, pour qu'un copier-coller
    sur un bloc de code ne récupère que le code, pas le texte autour."""
    for kind, content in split_markdown_blocks(text):
        for morceau in decouper(content):
            if kind == "code":
                await tg_api("sendMessage", chat_id=chat_id, text=f"<pre><code>{escape_html(morceau)}</code></pre>", parse_mode="HTML")
            else:
                await tg_api("sendMessage", chat_id=chat_id, text=morceau)

# ==================== CYCLE DE VIE ====================
@asynccontextmanager
async def lifespan(app: FastAPI):
    if TELEGRAM_API and APP_URL:
        try:
            await tg_api("setWebhook", url=f"{APP_URL}/telegram/webhook", secret_token=TELEGRAM_WEBHOOK_SECRET or None)
            log.info("Webhook Telegram configuré sur %s", APP_URL)
        except Exception as e:
            log.warning("Configuration automatique du webhook impossible : %s", e)
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/")
async def index():
    return FileResponse("webapp/index.html")


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/api/config")
async def config():
    """Noms des modèles, affichés dans le sélecteur de l'interface."""
    return {"primary": MODEL_PRIMARY, "fallback": MODEL_FALLBACK}

class ChatRequest(BaseModel):
    messages: list[dict]
    model: str = "primary"


@app.post("/api/chat/stream")
async def chat_stream(req: ChatRequest):
    validate_messages(req.messages)
    return StreamingResponse(run_agent(req.messages, req.model), media_type="text/event-stream")


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request, taches: BackgroundTasks, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    if TELEGRAM_WEBHOOK_SECRET and x_telegram_bot_api_secret_token != TELEGRAM_WEBHOOK_SECRET:
        raise HTTPException(status_code=401, detail="Jeton secret invalide.")

    update = await request.json()
    message = update.get("message") or update.get("edited_message")
    if not message:
        return {"ok": True}

    chat_id = message["chat"]["id"]
    text = message.get("text", "")

    if text == "/start":
        await tg_api("sendMessage", chat_id=chat_id, text=TELEGRAM_WELCOME)
        return {"ok": True}
    if text == "/reset":
        telegram_histories.pop(chat_id, None)
        await tg_api("sendMessage", chat_id=chat_id, text=TELEGRAM_RESET_REPLY)
        return {"ok": True}
    if not text:
        await tg_api("sendMessage", chat_id=chat_id, text="⚠️ Je ne lis que le texte sur Telegram pour l'instant.")
        return {"ok": True}

    # On répond tout de suite à Telegram et on traite ensuite : sinon, si le modèle
    # est lent, Telegram renvoie le même message et le bot répond deux fois.
    taches.add_task(repondre_telegram, chat_id, text)
    return {"ok": True}

async def repondre_telegram(chat_id: int, text: str) -> None:
    _remember(chat_id, "user", text)

    status_msg_id = None
    final_text = "❌ Une erreur est survenue."
    async for event_str in run_agent(telegram_histories[chat_id]):
        # format reçu : "event: X\ndata: {...}\n\n"
        lines = event_str.strip().split("\n")
        event = lines[0].split(": ", 1)[1]
        data = json.loads(lines[1].split(": ", 1)[1])

        if event == "status":
            if status_msg_id is None:
                sent = await tg_api("sendMessage", chat_id=chat_id, text=data["text"])
                status_msg_id = sent.get("result", {}).get("message_id")
            else:
                await tg_api("editMessageText", chat_id=chat_id, message_id=status_msg_id, text=data["text"])
        elif event == "compressed":
            telegram_histories[chat_id] = data["messages"]
        elif event == "final":
            final_text = data["text"]
        elif event == "error":
            final_text = f"❌ {data['text']}"

    if status_msg_id:
        try:
            await tg_api("deleteMessage", chat_id=chat_id, message_id=status_msg_id)
        except Exception:
            pass

    _remember(chat_id, "assistant", final_text)
    await send_telegram_reply(chat_id, final_text)


@app.get("/telegram/set_webhook")
async def telegram_set_webhook(url: str | None = None):
    target = url or APP_URL
    if not target:
        raise HTTPException(status_code=400, detail="Donnez ?url=https://votre-service.onrender.com ou définissez APP_URL.")
    if not TELEGRAM_API:
        raise HTTPException(status_code=500, detail="TELEGRAM_BOT_TOKEN manquant côté serveur.")
    return await tg_api("setWebhook", url=f"{target}/telegram/webhook", secret_token=TELEGRAM_WEBHOOK_SECRET or None)
