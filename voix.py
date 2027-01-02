"""Voix humaine avec l'API Gemini (text-to-speech).

Contrairement à la voix du navigateur (robotique, « comme Siri »), Gemini
génère une vraie voix qui respire et fait des pauses naturelles.

Il faut la variable GEMINI_API_KEY dans Render (la même clé que le bot de
trading peut être réutilisée). C'est un service PAYANT, mais il existe un
quota gratuit limité. Sans la clé, le site garde la voix du navigateur.
"""
import os
import struct
import base64
import logging

import httpx

log = logging.getLogger("bot")

CLE = os.environ.get("GEMINI_API_KEY", "").strip()
MODELE = os.environ.get("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts").strip()
BASE = "https://generativelanguage.googleapis.com/v1beta"
MAX_CARS = 1800  # on limite pour maîtriser le coût

# Voix Gemini disponibles (nom -> description courte, en français).
VOIX = {
    "Charon": "Grave et posée",
    "Orus": "Grave et ferme",
    "Algenib": "Grave, un peu rauque",
    "Fenrir": "Énergique",
    "Kore": "Ferme et claire",
    "Puck": "Jeune et vive",
    "Aoede": "Douce",
    "Sadaltager": "Posée, sûre d'elle",
}
VOIX_DEFAUT = "Charon"

# Style de diction demandé (voix grave, fière, pauses naturelles).
STYLE = ("Lis ce texte d'une voix grave, posée et sûre de toi, avec des "
         "pauses naturelles et une respiration humaine, sans exagérer :\n")


def _en_wav(pcm: bytes, taux: int = 24000) -> bytes:
    """Ajoute l'en-tête WAV autour de l'audio PCM 16 bits mono renvoyé par Gemini."""
    octets = len(pcm)
    entete = b"RIFF" + struct.pack("<I", 36 + octets) + b"WAVEfmt " + struct.pack(
        "<IHHIIHH", 16, 1, 1, taux, taux * 2, 2, 16) + b"data" + struct.pack("<I", octets)
    return entete + pcm


def disponible() -> bool:
    return bool(CLE)


async def synthiser(texte: str, voix: str = VOIX_DEFAUT) -> bytes:
    """Renvoie un fichier WAV prêt à jouer, ou lève une erreur."""
    if not CLE:
        raise RuntimeError("pas de clé Gemini")
    voix = voix if voix in VOIX else VOIX_DEFAUT
    texte = (texte or "").strip()[:MAX_CARS]
    if not texte:
        raise RuntimeError("texte vide")
    corps = {
        "contents": [{"parts": [{"text": STYLE + texte}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voix}}},
        },
    }
    async with httpx.AsyncClient(timeout=60) as c:
        rep = await c.post(f"{BASE}/models/{MODELE}:generateContent",
                           headers={"x-goog-api-key": CLE, "Content-Type": "application/json"},
                           json=corps)
    if rep.status_code != 200:
        raise RuntimeError(f"Gemini TTS {rep.status_code}: {rep.text[:200]}")
    parts = rep.json()["candidates"][0]["content"]["parts"]
    for p in parts:
        donnee = p.get("inlineData") or p.get("inline_data")
        if donnee and donnee.get("data"):
            pcm = base64.b64decode(donnee["data"])
            taux = 24000
            mime = donnee.get("mimeType") or donnee.get("mime_type") or ""
            if "rate=" in mime:
                try:
                    taux = int(mime.split("rate=")[1].split(";")[0])
                except ValueError:
                    pass
            return _en_wav(pcm, taux)
    raise RuntimeError("aucun audio renvoyé par Gemini")
