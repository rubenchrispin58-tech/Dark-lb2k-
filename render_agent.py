"""
Outils Render de B2K Agent, pour l'administrateur seulement.

RENDER_API_KEY (variable Render) : clé créée dans Render > Account Settings > API Keys.
L'agent ne voit que l'espace de travail où tourne ce site. Chaque changement demande une autorisation.
Il n'y a pas de suppression de service : elle serait définitive. Les valeurs des variables ne passent jamais par l'IA.
"""

import os
import re

import httpx

from github_agent import CHEMIN_OK, SECRET, Refus, _outil

CLE = os.environ.get("RENDER_API_KEY", "").strip()
MOI = os.environ.get("RENDER_SERVICE_ID", "").strip()  # donné tout seul par Render
API = "https://api.render.com/v1"

SERVICE = "Nom exact du service Render"
OUTILS = [
    _outil("rd_services", "Liste les services Render de l'utilisateur, avec leur état et leur adresse."),
    _outil("rd_deploiements", "Montre les derniers déploiements d'un service.", service=SERVICE),
    _outil("rd_logs", "Lit les derniers messages (logs) d'un service, pour trouver une erreur.", service=SERVICE),
    _outil("rd_variables", "Liste les noms des variables d'environnement d'un service, sans leurs valeurs.", service=SERVICE),
    _outil("rd_variable", "Ajoute ou remplace une variable d'environnement. L'utilisateur tape lui-même la valeur : ne la demande jamais "
           "dans la discussion. Il faut ensuite redéployer.", service=SERVICE, nom="Nom de la variable, ex. BOT_TOKEN"),
    _outil("rd_deployer", "Redéploie un service avec le dernier code.", service=SERVICE),
    _outil("rd_creer", "Crée un service web gratuit à partir d'un dépôt GitHub de l'utilisateur.", nom="Nom du service",
           depot="Adresse du dépôt, ex. https://github.com/moi/mon-bot", langage="python ou node",
           construction="Commande de construction, ex. pip install -r requirements.txt", demarrage="Commande de démarrage, ex. python main.py"),
    _outil("rd_suspendre", "Met un service en pause. Il peut être relancé plus tard.", service=SERVICE),
    _outil("rd_relancer", "Relance un service en pause.", service=SERVICE),
]
NOMS = {o["function"]["name"] for o in OUTILS}


def titre(nom: str, a: dict) -> tuple[str, str, str]:
    ou = str(a.get("service") or a.get("nom") or "")[:60]
    pendant, fini = {
        "rd_services": ("Lecture de tes services Render", "Services Render lus"),
        "rd_deploiements": (f"Déploiements de {ou}", f"Déploiements lus : {ou}"),
        "rd_logs": (f"Lecture des logs de {ou}", f"Logs lus : {ou}"),
        "rd_variables": (f"Variables de {ou}", f"Variables listées : {ou}"),
        "rd_variable": (f"Variable {str(a.get('nom', ''))[:60]} dans {ou}", f"Variable enregistrée : {str(a.get('nom', ''))[:60]}"),
        "rd_deployer": (f"Déploiement de {ou}", f"Déploiement lancé : {ou}"),
        "rd_creer": (f"Création du service {ou}", f"Service créé : {ou}"),
        "rd_suspendre": (f"Mise en pause de {ou}", f"Service en pause : {ou}"),
        "rd_relancer": (f"Relance de {ou}", f"Service relancé : {ou}"),
    }[nom]
    return ("page" if nom in ("rd_services", "rd_deploiements", "rd_logs", "rd_variables") else "commande"), pendant, fini


class Render:
    def __init__(self) -> None:
        self.http = httpx.AsyncClient(base_url=API, timeout=25, headers={"Authorization": f"Bearer {CLE}", "Accept": "application/json"})
        self.proprio = ""

    async def fermer(self) -> None:
        await self.http.aclose()

    async def api(self, methode: str, chemin: str, **corps):
        res = await self.http.request(methode, chemin, json=corps or None)
        if res.is_success:
            return res.json() if res.text.strip() else {}
        try:
            detail = str(res.json().get("message", ""))[:200]
        except ValueError:
            detail = ""
        raise Refus({401: "Render refuse RENDER_API_KEY : elle est fausse ou supprimée", 404: "introuvable chez Render",
                     }.get(res.status_code, f"Render a répondu {res.status_code}") + (f" ({detail})" if detail else ""))

    async def services(self) -> list[dict]:
        if not self.proprio:
            if not MOI:
                raise Refus("RENDER_SERVICE_ID est absent")
            self.proprio = (await self.api("GET", f"/services/{MOI}"))["ownerId"]
        return [x["service"] for x in await self.api("GET", f"/services?ownerId={self.proprio}&limit=100")]

    async def trouver(self, nom: str) -> str:
        nom = str(nom).strip().lower()
        trouves = [s["id"] for s in await self.services() if nom in (s["name"].lower(), s["id"])]
        if len(trouves) != 1:
            raise Refus("service introuvable : utilise rd_services pour avoir le nom exact")
        return trouves[0]

    async def executer(self, nom: str, a: dict, valeur: str = "") -> tuple[str, str]:
        if nom == "rd_services":
            s = await self.services()
            return "\n".join(f"- {x['name']} ({x['type']}, {'en pause' if x.get('suspended') == 'suspended' else 'actif'}) "
                             f"{(x.get('serviceDetails') or {}).get('url') or ''} {x.get('repo') or ''}" for x in s) or "Aucun service.", f"{len(s)} services"
        if nom == "rd_creer":
            depot, langage = str(a.get("depot", "")).strip(), str(a.get("langage", "")).strip().lower()
            if not re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+", depot) or langage not in ("python", "node"):
                raise Refus("adresse du dépôt ou langage incorrect")
            await self.services()
            d = await self.api("POST", "/services", type="web_service", name=str(a.get("nom", ""))[:60], ownerId=self.proprio, repo=depot,
                               serviceDetails={"runtime": langage, "plan": "free", "envSpecificDetails": {
                                   "buildCommand": str(a.get("construction", "")), "startCommand": str(a.get("demarrage", ""))}})
            return f"Service créé : {(d['service'].get('serviceDetails') or {}).get('url', '')}", "Gratuit"

        s = await self.trouver(a.get("service", ""))
        if nom == "rd_deploiements":
            d = [x["deploy"] for x in await self.api("GET", f"/services/{s}/deploys?limit=5")]
            return "\n".join(f"- {x['createdAt']} {x['status']} : {(x.get('commit') or {}).get('message', '')[:80]}" for x in d) or "Aucun.", d[0]["status"] if d else ""
        if nom == "rd_logs":
            d = (await self.api("GET", f"/logs?ownerId={self.proprio}&resource={s}&limit=80&direction=backward")).get("logs") or []
            d.sort(key=lambda x: x["timestamp"])
            return SECRET.sub("[clé cachée]", "\n".join(x["message"][:400] for x in d))[-9000:] or "Aucun log récent.", f"{len(d)} lignes"
        if nom == "rd_variables":
            d = [x["envVar"]["key"] for x in await self.api("GET", f"/services/{s}/env-vars?limit=100")]
            return ", ".join(d) or "Aucune variable.", f"{len(d)} variables"
        if nom == "rd_variable":
            cle = str(a.get("nom", "")).strip()
            if not CHEMIN_OK.fullmatch(cle) or not valeur:
                raise Refus("nom de variable incorrect, ou valeur vide")
            await self.api("PUT", f"/services/{s}/env-vars/{cle}", value=valeur)
            return "Variable enregistrée. Redéploie le service pour l'appliquer.", ""
        if nom == "rd_deployer":
            await self.api("POST", f"/services/{s}/deploys", clearCache="do_not_clear")
            return "Déploiement lancé. Il prend une à trois minutes : vérifie ensuite avec rd_deploiements et rd_logs.", ""
        if nom == "rd_suspendre" and s == MOI:
            raise Refus("c'est ce site lui-même : il ne pourrait plus se relancer")
        await self.api("POST", f"/services/{s}/{'suspend' if nom == 'rd_suspendre' else 'resume'}")
        return "Fait.", ""
