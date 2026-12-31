"""
Service unique : interface web de chat + bot Telegram (webhook), branchés sur
le même agent via OpenRouter. L'agent écrit sa réponse en direct et utilise de
vrais outils : recherche web, lecture de page, vérification de code.

Variables d'environnement :
  OPENROUTER_API_KEY        (obligatoire)
  TELEGRAM_BOT_TOKEN        (obligatoire pour la partie Telegram)
  APP_URL                   (URL publique du service ; configure le webhook Telegram au démarrage)
  TELEGRAM_WEBHOOK_SECRET   (facultatif, recommandé : refuse les faux messages Telegram)
  MODEL_PRIMARY             (facultatif)
  MODEL_FALLBACK            (facultatif)
"""

import os
import re
import sys
import json
import time
import shutil
import socket
import asyncio
import ipaddress
import logging
import tempfile
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI, Request, HTTPException, Header, BackgroundTasks
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from prompts import (
    SYSTEM_PROMPT,
    PROMPT_RESUME,
    PROMPT_CONTINUER,
    TELEGRAM_WELCOME,
    TELEGRAM_RESET_REPLY,
    TELEGRAM_TEXTE_SEUL,
)

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # sinon le token Telegram apparaît dans les logs
log = logging.getLogger("bot")

# ==================== CONFIGURATION ====================
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
MODEL_PRIMARY = os.environ.get("MODEL_PRIMARY", "particle-ai/particle-1:free").strip()
MODEL_FALLBACK = os.environ.get("MODEL_FALLBACK", "z-ai/glm-5.3:free").strip()
MODEL_DERNIER_RECOURS = "openrouter/free"  # OpenRouter choisit lui-même un modèle gratuit disponible
APP_URL = (os.environ.get("APP_URL") or os.environ.get("RENDER_EXTERNAL_URL", "")).strip().rstrip("/")

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}" if TELEGRAM_BOT_TOKEN else None

MAX_IMAGES_PER_MESSAGE = 5
MAX_TOURS_OUTILS = 6         # nombre maximum d'allers-retours avec les outils
MAX_CONTINUATIONS = 4        # si une réponse est coupée par le modèle, on la fait continuer
SILENCE_MAX = 90             # secondes sans rien recevoir du modèle avant de passer au suivant
COMPRESSION_SEUIL = 160_000  # taille (en caractères) à partir de laquelle on compresse
COMPRESSION_GARDE = 50_000   # taille des messages récents gardés mot pour mot

# Mémoire bornée côté Telegram (pas de disque : tout en RAM)
MAX_HISTORY_MESSAGES = 200
MAX_TRACKED_CHATS = 200
telegram_histories: "OrderedDict[int, list]" = OrderedDict()
telegram_verrous: dict[int, asyncio.Lock] = {}


def _remember(chat_id: int, role: str, content: Any) -> None:
    history = telegram_histories.setdefault(chat_id, [])
    history.append({"role": role, "content": content})
    if len(history) > MAX_HISTORY_MESSAGES:
        del history[: len(history) - MAX_HISTORY_MESSAGES]
    telegram_histories.move_to_end(chat_id)
    while len(telegram_histories) > MAX_TRACKED_CHATS:
        ancien, _ = telegram_histories.popitem(last=False)
        telegram_verrous.pop(ancien, None)


# ==================== OUTILS RÉELS (le bot les exécute vraiment) ====================
HTTP_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
MAX_PAGE_OCTETS = 3_000_000


def _outil(nom: str, description: str, proprietes: dict) -> dict:
    return {"type": "function", "function": {
        "name": nom,
        "description": description,
        "parameters": {"type": "object", "properties": proprietes, "required": list(proprietes)},
    }}


TOOLS_SCHEMA = [
    _outil("web_search", "Cherche sur le web et renvoie les meilleurs résultats (titre, lien, extrait).",
           {"query": {"type": "string", "description": "La requête de recherche"}}),
    _outil("fetch_url", "Lit le contenu texte d'une page web précise.",
           {"url": {"type": "string", "description": "L'URL complète à lire (https://...)"}}),
    _outil("verify_code", "Vérifie la syntaxe d'un fichier de code, sans l'exécuter.",
           {"language": {"type": "string", "enum": ["python", "javascript", "json", "bash"]},
            "filename": {"type": "string", "description": "Nom du fichier, ex. index.js"},
            "code": {"type": "string", "description": "Le contenu complet du fichier"}}),
]


def lien_reel(href: str) -> str:
    """DuckDuckGo cache la vraie adresse dans le paramètre « uddg »."""
    if href.startswith("//"):
        href = "https:" + href
    cible = parse_qs(urlparse(href).query).get("uddg")
    return cible[0] if cible else href


async def tool_web_search(query: str) -> tuple[str, str]:
    resultats = []
    async with httpx.AsyncClient(timeout=12, headers={"User-Agent": HTTP_UA}, follow_redirects=True) as client:
        try:
            res = await client.post("https://html.duckduckgo.com/html/", data={"q": query})
            for r in BeautifulSoup(res.text, "html.parser").select(".result:not(.result--ad)")[:6]:
                titre, extrait = r.select_one("a.result__a"), r.select_one(".result__snippet")
                if titre:
                    resultats.append((titre.get_text(strip=True), lien_reel(titre.get("href", "")),
                                      extrait.get_text(" ", strip=True) if extrait else ""))
        except httpx.HTTPError as e:
            log.warning("DuckDuckGo indisponible : %s", type(e).__name__)
        source = "web"
        if not resultats:  # DuckDuckGo bloque parfois les serveurs : on se rabat sur Wikipédia
            source = "Wikipédia"
            res = await client.get("https://fr.wikipedia.org/w/api.php", params={
                "action": "query", "list": "search", "srsearch": query, "srlimit": 5, "format": "json"})
            res.raise_for_status()
            for r in res.json().get("query", {}).get("search", []):
                resultats.append((r["title"], "https://fr.wikipedia.org/wiki/" + quote(r["title"].replace(" ", "_")),
                                  BeautifulSoup(r["snippet"], "html.parser").get_text()))
    if not resultats:
        return "Aucun résultat trouvé.", "Aucun résultat"
    texte = "\n".join(f"- {t}\n  {u}\n  {x}" for t, u, x in resultats)
    if source == "Wikipédia":
        texte = "(La recherche web générale n'a rien renvoyé ; résultats de Wikipédia seulement.)\n" + texte
    return texte, f"{len(resultats)} résultats ({source})"


async def verifier_adresse_publique(requete: httpx.Request) -> None:
    """Refuse les adresses internes (localhost, réseau privé), y compris après une redirection."""
    infos = await asyncio.to_thread(socket.getaddrinfo, requete.url.host, None)
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("adresse interne non autorisée")


async def tool_fetch_url(url: str) -> tuple[str, str]:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    corps = b""
    async with httpx.AsyncClient(
        timeout=15,
        headers={"User-Agent": HTTP_UA},
        follow_redirects=True,
        event_hooks={"request": [verifier_adresse_publique]},
    ) as client:
        async with client.stream("GET", url) as res:
            res.raise_for_status()
            type_contenu = res.headers.get("content-type", "")
            if not any(t in type_contenu for t in ("text", "json", "xml", "javascript")):
                raise ValueError(f"contenu non lisible ({type_contenu or 'type inconnu'})")
            async for bout in res.aiter_bytes():
                corps += bout
                if len(corps) > MAX_PAGE_OCTETS:
                    break
            encodage = res.encoding or "utf-8"
    brut = corps.decode(encodage, errors="replace")
    if "html" not in type_contenu:
        return brut[:12000], f"{min(len(brut), 12000)} caractères lus"
    soup = BeautifulSoup(brut, "html.parser")
    titre = soup.title.get_text(strip=True) if soup.title else urlparse(url).netloc
    for tag in soup(["script", "style", "nav", "footer", "noscript", "svg"]):
        tag.decompose()
    lignes = (" ".join(x.split()) for x in soup.get_text("\n").splitlines())
    texte = "\n".join(x for x in lignes if x)
    return f"Titre : {titre}\n\n{texte[:12000]}", titre[:80]


def commande_verification(langage: str, code: str) -> tuple[list[str], str] | None:
    """Commande qui contrôle la syntaxe SANS exécuter le code, et extension du fichier."""
    if langage == "python":
        return [sys.executable, "-I", "-c", "import ast,sys; ast.parse(open(sys.argv[1], encoding='utf-8').read())"], ".py"
    if langage == "json":
        return [sys.executable, "-I", "-c", "import json,sys; json.load(open(sys.argv[1], encoding='utf-8'))"], ".json"
    if langage == "javascript" and shutil.which("node"):
        module = re.search(r"^\s*(import\s[^(]|export\s)", code, re.M)
        return [shutil.which("node"), "--check"], ".mjs" if module else ".cjs"
    if langage == "bash" and shutil.which("bash"):
        return [shutil.which("bash"), "-n"], ".sh"
    return None


async def tool_verify_code(langage: str, code: str) -> tuple[str, str]:
    trouve = commande_verification(langage, code)
    if not trouve:
        return f"Vérification impossible pour {langage} sur ce serveur. Ne dis pas que le code est vérifié.", "Non disponible"
    commande, extension = trouve
    with tempfile.TemporaryDirectory() as dossier:
        chemin = os.path.join(dossier, "code" + extension)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(code)
        # Environnement vide : les clés du serveur ne sont jamais transmises
        proc = await asyncio.create_subprocess_exec(
            *commande, chemin, cwd=dossier, env={"PATH": os.environ.get("PATH", "")},
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            _, erreurs = await asyncio.wait_for(proc.communicate(), 15)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return "Vérification trop longue, abandonnée.", "Abandonnée"
    if proc.returncode == 0:
        return "Syntaxe valide.", "Syntaxe valide"
    return "Erreur de syntaxe :\n" + erreurs.decode(errors="replace").replace(dossier, "")[-1500:], "Erreur de syntaxe trouvée"


def titre_etape(nom: str, args: dict) -> tuple[str, str, str]:
    """(icône, texte pendant, texte une fois terminé)"""
    if nom == "web_search":
        q = str(args.get("query", ""))[:100]
        return "recherche", f"Recherche sur le web : {q}", f"Recherche terminée : {q}"
    if nom == "fetch_url":
        u = str(args.get("url", ""))
        u = (urlparse(u).netloc or u)[:80]
        return "page", f"Lecture de la page : {u}", f"Page lue : {u}"
    if nom == "verify_code":
        f = str(args.get("filename") or args.get("language", "code"))[:60]
        return "commande", f"Exécution d'une commande : vérification de {f}", f"Commande exécutée : vérification de {f}"
    return "commande", nom, nom


async def run_tool(nom: str, args: dict) -> tuple[bool, str, str]:
    """Renvoie (réussite, texte pour le modèle, court détail affiché à l'utilisateur)."""
    try:
        if nom == "web_search":
            return True, *await tool_web_search(str(args.get("query", "")))
        if nom == "fetch_url":
            return True, *await tool_fetch_url(str(args.get("url", "")))
        if nom == "verify_code":
            return True, *await tool_verify_code(str(args.get("language", "")), str(args.get("code", "")))
        return False, f"Outil inconnu : {nom}", "Outil inconnu"
    except httpx.HTTPStatusError as e:
        detail = f"le site a répondu {e.response.status_code}"
    except httpx.HTTPError:
        detail = "site injoignable"
    except Exception as e:
        detail = str(e)[:120] or type(e).__name__
    return False, f"Échec de l'outil {nom} : {detail}", f"Échec : {detail}"


# ==================== VALIDATION DES MESSAGES (images oui, vidéos non) ====================
def validate_messages(messages: list[dict]) -> None:
    if not messages:
        raise HTTPException(status_code=400, detail="Aucun message.")
    for m in messages:
        if m.get("role") not in ("user", "assistant", "system"):
            raise HTTPException(status_code=400, detail="Rôle de message non autorisé.")
        content = m.get("content")
        if isinstance(content, str):
            continue
        if not isinstance(content, list):
            raise HTTPException(status_code=400, detail="Message invalide.")
        image_count = 0
        for part in content:
            ptype = part.get("type") if isinstance(part, dict) else None
            if ptype not in ("text", "image_url"):
                raise HTTPException(status_code=400, detail=f"Type de contenu non autorisé : {ptype}")
            if ptype == "image_url":
                image_count += 1
                if not str((part.get("image_url") or {}).get("url", "")).startswith("data:image/"):
                    raise HTTPException(status_code=400, detail="Seules les photos sont acceptées.")
        if image_count > MAX_IMAGES_PER_MESSAGE:
            raise HTTPException(status_code=400, detail=f"Maximum {MAX_IMAGES_PER_MESSAGE} images par message.")


# ==================== APPEL OPENROUTER (en direct) ====================
class ErreurModele(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def expliquer(code: int, detail: str = "") -> str:
    """Transforme une erreur OpenRouter en phrase claire."""
    connues = {
        401: "clé OPENROUTER_API_KEY absente ou invalide",
        402: "crédits OpenRouter insuffisants",
        403: "accès refusé par OpenRouter",
        404: "modèle introuvable ou incompatible avec la demande (photo ou outils)",
        408: "le modèle met trop de temps à répondre",
        413: "conversation trop longue pour ce modèle",
        429: "limite de messages gratuits atteinte, ou modèle surchargé",
        502: "modèle en panne", 503: "aucun serveur disponible pour ce modèle",
    }
    return connues.get(code) or f"erreur {code} {detail[:120]}".strip()


async def flux_openrouter(messages: list[dict], model: str, outils: bool):
    """Lit la réponse au fil de l'eau : ("reflexion", texte), ("texte", texte), puis ("fin", infos)."""
    if not OPENROUTER_API_KEY:
        raise ErreurModele(401, "clé absente")
    payload = {"model": model, "messages": messages, "stream": True, "usage": {"include": True}}
    if outils:
        payload["tools"] = TOOLS_SCHEMA
    entetes = {"Authorization": f"Bearer {OPENROUTER_API_KEY}"}
    appels: dict[int, dict] = {}
    fin = {"raison": None, "tokens": 0, "modele": model, "reflexion": ""}
    dernier = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(SILENCE_MAX, connect=15)) as client:
            async with client.stream("POST", OPENROUTER_URL, headers=entetes, json=payload) as res:
                if res.status_code != 200:
                    corps = (await res.aread()).decode(errors="replace")
                    raise ErreurModele(res.status_code, corps[:300])
                async for ligne in res.aiter_lines():
                    # OpenRouter envoie des lignes « : PROCESSING » : la connexion vit, mais rien n'avance
                    if time.monotonic() - dernier > SILENCE_MAX:
                        raise ErreurModele(408, "silence")
                    if not ligne.startswith("data:"):
                        continue
                    brut = ligne[5:].strip()
                    if brut == "[DONE]":
                        break
                    try:
                        data = json.loads(brut)
                    except json.JSONDecodeError:
                        continue
                    if data.get("error"):
                        err = data["error"]
                        code = err.get("code")
                        raise ErreurModele(code if isinstance(code, int) else 502, str(err.get("message", "")))
                    dernier = time.monotonic()
                    fin["modele"] = data.get("model") or fin["modele"]
                    if data.get("usage"):
                        fin["tokens"] = data["usage"].get("total_tokens") or 0
                    for choix in data.get("choices") or []:
                        delta = choix.get("delta") or {}
                        fin["raison"] = choix.get("finish_reason") or fin["raison"]
                        pensee = delta.get("reasoning") or delta.get("reasoning_content")
                        if pensee:
                            fin["reflexion"] += pensee
                            yield "reflexion", pensee
                        if delta.get("content"):
                            yield "texte", delta["content"]
                        for a in delta.get("tool_calls") or []:
                            nouveau = a.get("index", 0) not in appels
                            c = appels.setdefault(a.get("index", 0), {"id": "", "nom": "", "args": ""})
                            c["id"] = a.get("id") or c["id"]
                            f = a.get("function") or {}
                            c["nom"] = c["nom"] or f.get("name") or ""
                            c["args"] += f.get("arguments") or ""
                            if nouveau:
                                yield "outil", c["nom"]
    except httpx.TimeoutException:
        raise ErreurModele(408, "délai dépassé")
    except httpx.HTTPError as e:
        raise ErreurModele(502, type(e).__name__)
    if fin["raison"] is None and not appels:
        raise ErreurModele(502, "flux coupé avant la fin")
    if fin["raison"] == "error":
        raise ErreurModele(502, "erreur du fournisseur")
    fin["appels"] = [
        {"id": c["id"] or f"appel_{i}", "type": "function",
         "function": {"name": c["nom"], "arguments": c["args"] or "{}"}}
        for i, c in sorted(appels.items())
    ]
    yield "fin", fin


# ==================== COMPRESSION DE LA CONVERSATION ====================
MARQUE_RESUME = "[RÉSUMÉ DE LA CONVERSATION PRÉCÉDENTE]"


def texte_seul(contenu: Any) -> str:
    """Texte d'un message ; les photos deviennent « [photo] »."""
    if isinstance(contenu, list):
        return " ".join(x.get("text", "") if x.get("type") == "text" else "[photo]" for x in contenu)
    return contenu or ""


def taille(messages: list[dict]) -> int:
    return sum(len(texte_seul(m.get("content"))) for m in messages)


def point_de_coupe(messages: list[dict]) -> int:
    """Indice à partir duquel on garde les messages mot pour mot (toujours au début d'une question)."""
    dernier = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=0)
    coupe = dernier
    for i in range(dernier - 1, 0, -1):
        if taille(messages[i:]) > COMPRESSION_GARDE:
            break
        if messages[i]["role"] == "user":
            coupe = i
    return coupe


async def resumer(messages: list[dict]) -> str:
    dialogue = "\n\n".join(f"### {m['role']}\n{texte_seul(m.get('content'))}" for m in messages)
    demande = [{"role": "system", "content": PROMPT_RESUME}, {"role": "user", "content": dialogue[-600_000:]}]
    for model in dict.fromkeys((MODEL_PRIMARY, MODEL_FALLBACK, MODEL_DERNIER_RECOURS)):
        try:
            morceaux = [t async for genre, t in flux_openrouter(demande, model, False) if genre == "texte"]
            if "".join(morceaux).strip():
                return "".join(morceaux).strip()
        except ErreurModele as e:
            log.warning("Résumé échoué avec %s : %s %s", model, e.code, e.message)
    raise RuntimeError("aucun modèle disponible pour le résumé")


# ==================== AGENT ====================
def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def sans_outils(messages: list[dict]) -> list[dict]:
    """Réécrit les échanges d'outils en texte simple, pour un modèle appelé sans outils."""
    propres = []
    for m in messages:
        if m["role"] == "tool":
            propres.append({"role": "user", "content": f"[Résultat d'un outil déjà exécuté]\n{m['content']}"})
        elif not m.get("tool_calls"):
            propres.append(m)
    return propres


async def run_agent(messages: list[dict], choix: str = "primary"):
    """Générateur d'événements SSE :
    etape (début/fin d'une action réelle), reflexion, texte, effacer, compressed, final, error."""
    debut = time.monotonic()
    compteur = 0

    if taille(messages) > COMPRESSION_SEUIL:
        coupe = point_de_coupe(messages)
        if coupe > 0:
            compteur += 1
            yield sse("etape", {"id": compteur, "etat": "en_cours", "icone": "compression",
                                "texte": "Compression de la conversation pour continuer à discuter"})
            try:
                resume = f"{MARQUE_RESUME}\n{await resumer(messages[:coupe])}"
                gardes = messages[coupe:]
                messages = [{"role": "system", "content": resume}, *gardes]
                yield sse("compressed", {"resume": resume, "gardes": len(gardes)})
                yield sse("etape", {"id": compteur, "etat": "ok", "icone": "compression", "texte": "Conversation compressée"})
            except Exception as e:
                log.warning("Compression échouée : %s", e)
                yield sse("etape", {"id": compteur, "etat": "echec", "icone": "compression",
                                    "texte": "Compression impossible, je continue sans"})

    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    working = [{"role": "system", "content": f"{SYSTEM_PROMPT}\n\nDate du jour : {date}."}, *messages]

    premier, second = (MODEL_FALLBACK, MODEL_PRIMARY) if choix == "fallback" else (MODEL_PRIMARY, MODEL_FALLBACK)
    modeles = list(dict.fromkeys((premier, second, MODEL_DERNIER_RECOURS)))
    echecs: list[tuple[str, int, str]] = []
    tokens = 0
    tours = 0

    for rang, model in enumerate(modeles):
        outils = True
        while True:
            reponse = ""          # texte déjà montré à l'utilisateur
            continuations = 0
            try:
                while True:
                    avec_outils = outils and tours < MAX_TOURS_OUTILS and not reponse
                    envoi = working if avec_outils else sans_outils(working)
                    if reponse:
                        envoi = [*envoi, {"role": "assistant", "content": reponse}, {"role": "user", "content": PROMPT_CONTINUER}]
                    # Si on reprend au milieu d'un bloc de code, on retire un éventuel ``` rouvert par erreur
                    en_attente = "" if reponse.count("```") % 2 else None
                    fin = None
                    async for genre, valeur in flux_openrouter(envoi, model, avec_outils):
                        if genre == "reflexion":
                            yield sse("reflexion", {"texte": valeur})
                        elif genre == "outil":
                            if valeur == "verify_code":
                                yield sse("activite", {"texte": "Écriture du code à vérifier"})
                        elif genre == "texte":
                            if en_attente is not None:
                                en_attente += valeur
                                if "\n" not in en_attente:
                                    continue
                                valeur, en_attente = re.sub(r"^```[^\n]*\n", "", en_attente), None
                            reponse += valeur
                            yield sse("texte", {"texte": valeur})
                        else:
                            fin = valeur
                    if en_attente:
                        reponse += en_attente
                        yield sse("texte", {"texte": en_attente})
                    tokens += fin["tokens"]

                    if fin["appels"] and avec_outils:
                        tours += 1
                        if reponse:
                            yield sse("effacer", {})
                        message = {"role": "assistant", "content": reponse or None, "tool_calls": fin["appels"]}
                        if fin["reflexion"]:
                            message["reasoning"] = fin["reflexion"]
                        reponse = ""
                        nouveaux = [message]
                        for appel in fin["appels"]:
                            nom = appel["function"]["name"]
                            try:
                                args = json.loads(appel["function"]["arguments"])
                                if not isinstance(args, dict):
                                    raise ValueError
                            except ValueError:
                                args = {}
                                appel["function"]["arguments"] = "{}"
                            icone, pendant, termine = titre_etape(nom, args)
                            compteur += 1
                            yield sse("etape", {"id": compteur, "etat": "en_cours", "icone": icone, "texte": pendant})
                            reussi, resultat, detail = await run_tool(nom, args)
                            yield sse("etape", {"id": compteur, "etat": "ok" if reussi else "echec", "icone": icone,
                                                "texte": termine if reussi else pendant, "detail": detail})
                            nouveaux.append({"role": "tool", "tool_call_id": appel["id"], "content": resultat})
                        working.extend(nouveaux)
                        continue

                    if fin["raison"] == "length" and reponse and continuations < MAX_CONTINUATIONS:
                        continuations += 1
                        continue
                    if not reponse.strip():
                        raise ErreurModele(502, "réponse vide")
                    yield sse("final", {"text": reponse, "model": fin["modele"], "tokens": tokens or None,
                                        "seconds": round(time.monotonic() - debut, 1)})
                    return
            except ErreurModele as e:
                log.warning("Échec avec %s (outils=%s) : %s %s", model, outils, e.code, e.message)
                if reponse:
                    yield sse("effacer", {})
                if outils and e.code in (400, 404, 422):
                    outils = False  # ce modèle n'accepte peut-être pas les outils : on réessaie sans
                    continue
                echecs.append((model, e.code, e.message))
                break
        if echecs[-1][1] == 401:
            break
        if rang + 1 < len(modeles):
            compteur += 1
            yield sse("etape", {"id": compteur, "etat": "echec", "icone": "modele",
                                "texte": f"{model} n'a pas répondu, j'essaie {modeles[rang + 1]}",
                                "detail": expliquer(echecs[-1][1])})

    lignes = [f"- {m} : {expliquer(c, d)}" for m, c, d in echecs]
    yield sse("error", {"text": "Aucune IA n'a pu répondre.\n" + "\n".join(lignes)})


async def avec_battements(source, intervalle: float = 10):
    """Envoie un signe de vie régulier pour que la connexion ne soit pas coupée pendant les attentes."""
    suivant = asyncio.ensure_future(anext(source))
    try:
        while True:
            faits, _ = await asyncio.wait({suivant}, timeout=intervalle)
            if not faits:
                yield ": attente\n\n"
                continue
            try:
                yield suivant.result()
            except StopAsyncIteration:
                return
            except Exception:
                log.exception("Erreur inattendue de l'agent")
                yield sse("error", {"text": "Erreur inattendue du serveur."})
                return
            suivant = asyncio.ensure_future(anext(source))
    finally:
        suivant.cancel()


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
    parts, in_code = [], False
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


def html_telegram(texte: str) -> str:
    """Titres, gras et code en ligne, au format accepté par Telegram."""
    t = escape_html(texte)
    t = re.sub(r"^#{1,6}\s+(.+)$", lambda m: "**" + m[1].replace("**", "") + "**", t, flags=re.M)
    morceaux = re.split(r"(`[^`\n]+`)", t)
    for k, x in enumerate(morceaux):
        if k % 2:
            morceaux[k] = f"<code>{x[1:-1]}</code>"
        else:
            morceaux[k] = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", x)
    return "".join(morceaux)


async def send_telegram_reply(chat_id: int, text: str) -> None:
    """Envoie la réponse en plusieurs messages : le code à part, pour qu'un copier-coller
    sur un bloc de code ne récupère que le code, pas le texte autour."""
    for kind, content in split_markdown_blocks(text):
        for morceau in decouper(content):
            if kind == "code":
                await tg_api("sendMessage", chat_id=chat_id, text=f"<pre><code>{escape_html(morceau)}</code></pre>", parse_mode="HTML")
            else:
                envoi = await tg_api("sendMessage", chat_id=chat_id, text=html_telegram(morceau), parse_mode="HTML")
                if not envoi.get("ok"):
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
    return StreamingResponse(
        avec_battements(run_agent(req.messages, req.model)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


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
        await tg_api("sendMessage", chat_id=chat_id, text=TELEGRAM_TEXTE_SEUL)
        return {"ok": True}

    # On répond tout de suite à Telegram et on traite ensuite : sinon, si le modèle
    # est lent, Telegram renvoie le même message et le bot répond deux fois.
    taches.add_task(repondre_telegram, chat_id, text)
    return {"ok": True}

async def repondre_telegram(chat_id: int, text: str) -> None:
    # Un seul message traité à la fois par discussion, dans l'ordre
    async with telegram_verrous.setdefault(chat_id, asyncio.Lock()):
        _remember(chat_id, "user", text)
        historique = telegram_histories[chat_id]
        envoi = await tg_api("sendMessage", chat_id=chat_id, text="💭 Réflexion…")
        statut_id = envoi.get("result", {}).get("message_id")
        etapes: OrderedDict[int, str] = OrderedDict()
        affiche, derniere_maj, redige = "", 0.0, False
        final_text, reussi = "Une erreur est survenue. Réessaie.", False

        async for event_str in avec_battements(run_agent(list(historique)), 4):
            if event_str.startswith(":"):
                await tg_api("sendChatAction", chat_id=chat_id, action="typing")
                continue
            entete, corps = event_str.strip().split("\n", 1)
            event, data = entete.removeprefix("event: "), json.loads(corps.removeprefix("data: "))

            if event == "etape":
                signe = {"en_cours": "⏳", "ok": "✅", "echec": "⚠️"}[data["etat"]]
                etapes[data["id"]] = f"{signe} {data['texte']}" + (f" — {data['detail']}" if data.get("detail") else "")
            elif event == "texte":
                redige = True
            elif event == "effacer":
                redige = False
            elif event == "compressed":
                historique[:] = [{"role": "system", "content": data["resume"]}, *historique[-data["gardes"]:]]
            elif event == "final":
                final_text, reussi = data["text"], True
            elif event == "error":
                final_text = data["text"]

            statut = "\n".join([*etapes.values(), "✍️ Rédaction de la réponse…" if redige else "💭 Réflexion…"])[-3500:]
            if statut_id and statut != affiche and event in ("etape", "texte") and time.monotonic() - derniere_maj > 1:
                affiche, derniere_maj = statut, time.monotonic()
                await tg_api("editMessageText", chat_id=chat_id, message_id=statut_id, text=statut)

        if statut_id:
            await tg_api("deleteMessage", chat_id=chat_id, message_id=statut_id)
        if reussi:
            _remember(chat_id, "assistant", final_text)
            await send_telegram_reply(chat_id, final_text)
        else:
            historique.pop()  # la question n'a pas eu de réponse : on ne la garde pas en mémoire
            await tg_api("sendMessage", chat_id=chat_id, text=f"❌ {final_text}\n\nRenvoie ton message pour réessayer.")


@app.get("/telegram/set_webhook")
async def telegram_set_webhook():
    # L'adresse vient toujours du serveur : sinon n'importe qui pourrait détourner le bot
    if not APP_URL:
        raise HTTPException(status_code=400, detail="Définissez APP_URL dans Render.")
    if not TELEGRAM_API:
        raise HTTPException(status_code=500, detail="TELEGRAM_BOT_TOKEN manquant côté serveur.")
    return await tg_api("setWebhook", url=f"{APP_URL}/telegram/webhook", secret_token=TELEGRAM_WEBHOOK_SECRET or None)
