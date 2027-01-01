"""
Connexions de B2K Agent à d'autres services, pour l'administrateur seulement.

Une variable Render par service, par exemple :
  CONNEXION_PYTHONANYWHERE = https://www.pythonanywhere.com/api/v0/user/MON_NOM | Token MA_CLE
À gauche : l'adresse de l'API. À droite : ce qui va dans l'en-tête « Authorization ».
L'IA connaît le nom du service et son adresse, jamais la clé. Elle ne peut pas sortir de cette adresse.
"""

import json
import os
import re

import httpx

from github_agent import SECRET, Refus, _outil

PREFIXE = "CONNEXION_"
SERVICES: dict[str, tuple[str, str]] = {}
for _nom, _valeur in os.environ.items():
    _adresse, _, _cle = (x.strip() for x in _valeur.partition("|"))
    if _nom.startswith(PREFIXE) and re.fullmatch(r"https://[\w.-]+(/[\w./-]*)?", _adresse) and ".." not in _adresse and _cle:
        SERVICES[_nom.removeprefix(PREFIXE).lower()] = (_adresse.rstrip("/"), _cle)

_LISTE = ", ".join(f"{n} ({a})" for n, (a, _) in SERVICES.items())
_SERVICE = f"Nom du service. Disponibles : {_LISTE}"
_CHEMIN = "Chemin après l'adresse du service, ex. /files/path/home/moi/app.py"
OUTILS = [
    _outil("api_lire", "Lit une information dans un service connecté. Cherche d'abord sa documentation sur le web si tu ne connais pas le chemin.",
           service=_SERVICE, chemin=_CHEMIN),
    _outil("api_modifier", "Crée, modifie ou supprime quelque chose dans un service connecté.",
           service=_SERVICE, methode="POST, PUT, PATCH ou DELETE", chemin=_CHEMIN, corps="Corps JSON de la demande, ou {} s'il n'y en a pas"),
] if SERVICES else []
NOMS = {"api_lire", "api_modifier"}


def titre(nom: str, a: dict) -> tuple[str, str, str]:
    ou = str(a.get("service", ""))[:40]
    if nom == "api_lire":
        return "page", f"Lecture dans {ou}", f"Lu dans {ou}"
    return "commande", f"Changement dans {ou} ({str(a.get('methode', ''))[:6].upper()})", f"Changement fait dans {ou}"


async def executer(nom: str, a: dict, controle) -> tuple[str, str]:
    """controle : fonction qui refuse les adresses internes."""
    service = SERVICES.get(str(a.get("service", "")).strip().lower())
    if not service:
        raise Refus("service non connecté")
    adresse, cle = service
    chemin = "/" + str(a.get("chemin", "")).strip().lstrip("/")
    if re.search(r"\.\.|//|\\|%2e|%2f|%5c|[\s#@]", chemin, re.I):
        raise Refus("chemin incorrect")
    methode = "GET" if nom == "api_lire" else str(a.get("methode", "")).strip().upper()
    if nom == "api_modifier" and methode not in ("POST", "PUT", "PATCH", "DELETE"):
        raise Refus("méthode incorrecte")
    corps = None
    if nom == "api_modifier" and str(a.get("corps", "")).strip() not in ("", "{}"):
        try:
            corps = json.loads(a["corps"]) if isinstance(a["corps"], str) else a["corps"]
        except ValueError:
            raise Refus("le corps n'est pas du JSON valable")
    # Pas de redirection : la clé ne doit pas partir vers une autre adresse
    async with httpx.AsyncClient(timeout=25, follow_redirects=False, event_hooks={"request": [controle]}) as client:
        res = await client.request(methode, adresse + chemin, json=corps, headers={"Authorization": cle, "Accept": "application/json"})
    texte = SECRET.sub("[clé cachée]", res.text.replace(cle, "[clé cachée]").replace(cle.split()[-1], "[clé cachée]"))[:12000]
    if not res.is_success:
        raise Refus(f"le service a répondu {res.status_code} : {texte[:80]}")
    return texte or "Fait.", f"Réponse {res.status_code}"
