"""Réglages admin persistants.

Sauvegardés dans un fichier JSON sur une branche GitHub séparée (« config »)
que Render NE déploie PAS : on peut donc changer l'IA, les prix ou le style
depuis Telegram sans redémarrer le site, et ça survit à un redémarrage.

Sans GITHUB_TOKEN, tout reste en mémoire (perdu au redémarrage) : c'est le
même comportement qu'avant, juste sans la sauvegarde permanente.
"""
import os
import json
import base64
import asyncio
import logging

import httpx
import github_agent

log = logging.getLogger("bot")

DEPOT = os.environ.get("DEPOT_CONFIG", "Dark-lb2k-").strip()
BRANCHE = "config"
FICHIER = "reglages_admin.json"

# État en mémoire. « presets » = tes versions d'IA nommées (DarkV4 -> id du modèle).
etat = {"ia": "", "ia_nom": "", "style": "", "htg_v3": "", "htg_v52": "", "presets": {}}

_proprio = ""
_sha = None  # sha du fichier distant, pour le remplacer sans conflit


def _entetes() -> dict:
    return {"Authorization": f"Bearer {github_agent.TOKEN}",
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


async def _depot() -> str:
    global _proprio
    if not _proprio:
        async with httpx.AsyncClient(base_url=github_agent.API, timeout=20, headers=_entetes()) as c:
            _proprio = (await c.get("/user")).raise_for_status().json()["login"]
    return f"/repos/{_proprio}/{DEPOT}"


def _appliquer(d: dict) -> None:
    for cle in ("ia", "ia_nom", "style", "htg_v3", "htg_v52"):
        if isinstance(d.get(cle), str):
            etat[cle] = d[cle]
    if isinstance(d.get("presets"), dict):
        etat["presets"] = {str(k): str(v) for k, v in d["presets"].items() if isinstance(v, str)}


async def charger() -> None:
    """Au démarrage : relit les réglages sauvegardés sur GitHub."""
    global _sha
    if not github_agent.TOKEN:
        return
    try:
        r = await _depot()
        async with httpx.AsyncClient(base_url=github_agent.API, timeout=20, headers=_entetes()) as c:
            rep = await c.get(f"{r}/contents/{FICHIER}", params={"ref": BRANCHE})
            if rep.status_code == 404:
                log.info("Réglages : aucun fichier sauvegardé pour l'instant.")
                return
            rep.raise_for_status()
            corps = rep.json()
            _sha = corps["sha"]
            _appliquer(json.loads(base64.b64decode(corps["content"]).decode()))
            log.info("Réglages chargés depuis GitHub (%d versions).", len(etat["presets"]))
    except Exception as e:
        log.warning("Réglages : lecture impossible (%s).", type(e).__name__)


async def _assurer_branche(c: httpx.AsyncClient, r: str) -> None:
    rep = await c.get(f"{r}/git/ref/heads/{BRANCHE}")
    if rep.status_code == 200:
        return
    info = (await c.get(r)).raise_for_status().json()
    tete = (await c.get(f"{r}/git/ref/heads/{info['default_branch']}")).raise_for_status().json()["object"]["sha"]
    await c.post(f"{r}/git/refs", json={"ref": f"refs/heads/{BRANCHE}", "sha": tete})


async def sauver() -> bool:
    """Écrit l'état sur GitHub (branche config, pas de redéploiement)."""
    global _sha
    if not github_agent.TOKEN:
        return False
    try:
        r = await _depot()
        contenu = base64.b64encode(json.dumps(etat, ensure_ascii=False, indent=2).encode()).decode()
        async with httpx.AsyncClient(base_url=github_agent.API, timeout=25, headers=_entetes()) as c:
            await _assurer_branche(c, r)
            corps = {"message": "maj réglages admin", "branch": BRANCHE, "content": contenu}
            if _sha:
                corps["sha"] = _sha
            rep = await c.put(f"{r}/contents/{FICHIER}", json=corps)
            if rep.status_code == 409 or (rep.status_code == 422 and _sha):
                # sha périmé : on relit le sha réel puis on réessaie
                actuel = await c.get(f"{r}/contents/{FICHIER}", params={"ref": BRANCHE})
                corps["sha"] = actuel.json().get("sha")
                rep = await c.put(f"{r}/contents/{FICHIER}", json=corps)
            rep.raise_for_status()
            _sha = rep.json()["content"]["sha"]
            return True
    except Exception as e:
        log.warning("Réglages : sauvegarde impossible (%s).", type(e).__name__)
        return False


def planifier_sauvegarde() -> None:
    """Sauvegarde en arrière-plan sans bloquer la réponse Telegram."""
    try:
        asyncio.get_running_loop().create_task(sauver())
    except RuntimeError:
        pass
