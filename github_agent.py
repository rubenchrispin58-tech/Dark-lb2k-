"""
Mode agent : l'IA travaille sur le GitHub de l'administrateur, et de lui seul.

GITHUB_TOKEN (variable Render) : jeton « fine-grained » avec les droits
Contents, Pull requests, Workflows et Administration en écriture, Actions en lecture.

Sécurité : l'agent n'écrit jamais sur la branche principale. Il travaille sur la branche
« b2k-agent » et ouvre une proposition. gh_publier l'applique, après l'autorisation de l'administrateur.
Les programmes sont lancés dans GitHub Actions, jamais sur ce serveur (qui contient les clés).
"""

import asyncio
import base64
import json
import os
import re
import time
from urllib.parse import quote

import httpx

TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
API = "https://api.github.com"
BRANCHE = "b2k-agent"
WORKFLOW = ".github/workflows/b2k-agent.yml"
MAX_LECTURE = 40_000
ATTENTE_TEST = 240  # secondes

SECRET = re.compile(r"gh[pousr]_\w{30,}|github_pat_\w{30,}|gsk_\w{30,}|sk-or-v1-\w{30,}|\b\d{8,10}:AA[\w-]{30,}|AIza[\w-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY")


CHEMIN_OK = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,99}")  # nom de variable d'environnement


class Refus(Exception):
    """Erreur claire, montrée à l'IA et à l'utilisateur."""


def _outil(nom: str, description: str, /, **proprietes: str) -> dict:
    return {"type": "function", "function": {"name": nom, "description": description, "parameters": {
        "type": "object", "properties": {k: {"type": "string", "description": v} for k, v in proprietes.items()},
        "required": list(proprietes)}}}


DEPOT = "Nom du dépôt, ex. mon-bot"
CHEMIN = "Chemin du fichier, ex. src/main.py"
OUTILS = [
    _outil("gh_depots", "Liste les dépôts GitHub de l'utilisateur."),
    _outil("gh_fichiers", "Liste les fichiers d'un dépôt.", depot=DEPOT),
    _outil("gh_lire", "Lit un fichier d'un dépôt.", depot=DEPOT, chemin=CHEMIN),
    _outil("gh_ecrire", "Crée un fichier, ou le remplace en entier.", depot=DEPOT, chemin=CHEMIN,
           contenu="Contenu complet du fichier"),
    _outil("gh_modifier", "Remplace un passage exact et unique dans un fichier. À préférer pour une petite correction.",
           depot=DEPOT, chemin=CHEMIN, ancien="Texte exact à remplacer, présent une seule fois", nouveau="Nouveau texte"),
    _outil("gh_supprimer", "Supprime un fichier.", depot=DEPOT, chemin=CHEMIN),
    _outil("gh_creer_depot", "Crée un nouveau dépôt privé.", nom="Nom du dépôt", description="Une phrase"),
    _outil("gh_publier", "Applique les changements préparés à la branche principale. Render redéploie souvent tout seul ensuite.", depot=DEPOT),
    _outil("gh_tester", "Exécute vraiment des commandes Linux sur les fichiers du dépôt, dans une machine jetable de GitHub "
           "(Python et Node installés), et renvoie le résultat. Aucune clé n'y est disponible.",
           depot=DEPOT, commandes="Commandes bash, ex. pip install -r requirements.txt && python -m pytest"),
]
NOMS = {o["function"]["name"] for o in OUTILS}


def titre(nom: str, a: dict) -> tuple[str, str, str]:
    ou = str(a.get("chemin") or a.get("depot") or a.get("nom") or "")[:70]
    pendant, fini = {
        "gh_depots": ("Lecture de tes dépôts GitHub", "Dépôts GitHub lus"),
        "gh_fichiers": (f"Liste des fichiers : {ou}", f"Fichiers listés : {ou}"),
        "gh_lire": (f"Lecture de {ou}", f"Fichier lu : {ou}"),
        "gh_ecrire": (f"Écriture de {ou}", f"Fichier écrit : {ou}"),
        "gh_modifier": (f"Modification de {ou}", f"Fichier modifié : {ou}"),
        "gh_supprimer": (f"Suppression de {ou}", f"Fichier supprimé : {ou}"),
        "gh_creer_depot": (f"Création du dépôt {ou}", f"Dépôt créé : {ou}"),
        "gh_publier": (f"Publication des changements de {ou}", f"Changements publiés : {ou}"),
        "gh_tester": (f"Test réel de {ou} sur GitHub (1 à 4 minutes)", f"Test terminé : {ou}"),
    }[nom]
    return ("page" if nom in ("gh_depots", "gh_fichiers", "gh_lire") else "commande"), pendant, fini


class Agent:
    """Une demande de l'administrateur. Retient les dépôts modifiés pour proposer les changements à la fin."""

    def __init__(self) -> None:
        self.http = httpx.AsyncClient(base_url=API, timeout=25, follow_redirects=True, headers={
            "Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        self.moi = ""
        self.principales: dict[str, str] = {}  # dépôt -> branche principale
        self.modifies: set[str] = set()

    async def fermer(self) -> None:
        await self.http.aclose()

    async def api(self, methode: str, chemin: str, ok: tuple = (), **corps):
        res = await self.http.request(methode, chemin, json=corps or None)
        if res.is_success or res.status_code in ok:
            return res
        try:
            detail = res.json().get("message", "")
        except ValueError:
            detail = ""
        raise Refus({401: "GitHub refuse GITHUB_TOKEN : il est faux ou expiré",
                     403: "le jeton GitHub n'a pas ce droit",
                     404: "introuvable, ou le jeton n'a pas accès à ce dépôt",
                     }.get(res.status_code, f"GitHub a répondu {res.status_code}") + (f" ({detail[:150]})" if detail else ""))

    async def base(self, depot: str) -> str:
        """Adresse du dépôt. Seuls les dépôts de l'utilisateur sont acceptés."""
        if not self.moi:
            self.moi = (await self.api("GET", "/user")).json()["login"]
        proprio, _, nom = str(depot).strip().rpartition("/")
        if (proprio and proprio.lower() != self.moi.lower()) or not re.fullmatch(r"[\w.-]{1,100}", nom) or set(nom) == {"."}:
            raise Refus("ce dépôt n'est pas à toi, ou son nom est incorrect")
        chemin = f"/repos/{self.moi}/{nom}"
        if chemin not in self.principales:
            self.principales[chemin] = (await self.api("GET", chemin)).json()["default_branch"]
        return chemin

    @staticmethod
    def chemin(c: str) -> str:
        c = str(c).strip().lstrip("/")
        if not c or any(p in ("", ".", "..", ".git") for p in c.split("/")):
            raise Refus("chemin de fichier incorrect")
        return quote(c)

    async def branche(self, r: str, creer: bool) -> str:
        """Branche où lire ou écrire : celle de l'agent si elle contient un travail en cours."""
        principale = self.principales[r]
        ref = await self.api("GET", f"{r}/git/ref/heads/{BRANCHE}", ok=(404,))
        if ref.status_code == 404:
            if not creer:
                return principale
            tete = (await self.api("GET", f"{r}/git/ref/heads/{quote(principale)}")).json()["object"]["sha"]
            await self.api("POST", f"{r}/git/refs", ref=f"refs/heads/{BRANCHE}", sha=tete)
            return BRANCHE
        if r in self.modifies:
            return BRANCHE
        sha = ref.json()["object"]["sha"]
        avance = (await self.api("GET", f"{r}/compare/{quote(principale)}...{BRANCHE}")).json()["ahead_by"]
        if avance:  # déjà accepté sous une autre forme (« squash ») : ce travail est terminé lui aussi
            vieux = (await self.api("GET", f"{r}/pulls?state=closed&per_page=1&head={self.moi}:{BRANCHE}")).json()
            avance = not (vieux and vieux[0].get("merged_at") and vieux[0]["head"]["sha"] == sha)
        if avance:
            return BRANCHE
        if creer:
            tete = (await self.api("GET", f"{r}/git/ref/heads/{quote(principale)}")).json()["object"]["sha"]
            await self.api("PATCH", f"{r}/git/refs/heads/{BRANCHE}", sha=tete, force=True)
            return BRANCHE
        return principale

    async def contenu(self, r: str, chemin: str, branche: str) -> tuple[str, str] | None:
        """(texte, sha) ou None si le fichier n'existe pas."""
        res = await self.api("GET", f"{r}/contents/{chemin}?ref={quote(branche)}", ok=(404,))
        if res.status_code == 404:
            return None
        d = res.json()
        if not isinstance(d, dict) or d.get("type") != "file":
            raise Refus("ce n'est pas un fichier")
        if d.get("encoding") != "base64":
            raise Refus("fichier trop gros")
        try:
            return base64.b64decode(d["content"]).decode("utf-8"), d["sha"]
        except UnicodeDecodeError:
            raise Refus("ce fichier n'est pas du texte (image ou programme)")

    async def poser(self, r: str, chemin: str, texte: str, sha: str | None, message: str) -> str:
        if SECRET.search(texte):
            raise Refus("ce fichier contient une clé ou un token : mets-le dans une variable d'environnement")
        corps = {"message": message, "branch": BRANCHE, "content": base64.b64encode(texte.encode()).decode()}
        if sha:
            corps["sha"] = sha
        res = (await self.api("PUT", f"{r}/contents/{chemin}", **corps)).json()
        if chemin != WORKFLOW:
            self.modifies.add(r)
        return res["commit"]["sha"]

    # ---------- outils ----------
    async def executer(self, nom: str, a: dict) -> tuple[str, str]:
        """Renvoie (texte pour l'IA, court détail affiché)."""
        if nom == "gh_depots":
            d = (await self.api("GET", "/user/repos?affiliation=owner&sort=pushed&per_page=50")).json()
            return "\n".join(f"- {x['name']} ({'privé' if x['private'] else 'public'}) {x.get('description') or ''}" for x in d) or "Aucun dépôt.", f"{len(d)} dépôts"
        if nom == "gh_creer_depot":
            nouveau = str(a.get("nom", "")).strip()
            if not re.fullmatch(r"[\w.-]{1,100}", nouveau):
                raise Refus("nom de dépôt incorrect")
            d = (await self.api("POST", "/user/repos", name=nouveau, description=str(a.get("description", ""))[:200],
                                private=True, auto_init=True)).json()
            return f"Dépôt privé créé : {d['html_url']}", "Privé"

        r = await self.base(a.get("depot", ""))
        if nom == "gh_fichiers":
            b = await self.branche(r, False)
            d = (await self.api("GET", f"{r}/git/trees/{quote(b)}?recursive=1")).json()
            f = [f"{x['path']} ({x.get('size', 0)} octets)" for x in d["tree"] if x["type"] == "blob"]
            return "\n".join(f[:400]) or "Dépôt vide.", f"{len(f)} fichiers"
        if nom == "gh_publier":
            pr = await self.preparer(r)
            await self.api("PUT", f"{r}/pulls/{pr['number']}/merge", merge_method="squash")
            self.modifies.discard(r)
            return "Changements appliqués à la branche principale.", ""
        if nom == "gh_tester":
            return await self.tester(r, str(a.get("commandes", "")))

        c = self.chemin(a.get("chemin", ""))
        if nom == "gh_lire":
            trouve = await self.contenu(r, c, await self.branche(r, False))
            if not trouve:
                raise Refus("ce fichier n'existe pas")
            texte = trouve[0]
            fin = f"\n[… coupé : {len(texte)} caractères en tout]" if len(texte) > MAX_LECTURE else ""
            return texte[:MAX_LECTURE] + fin, f"{len(texte)} caractères"

        if c.startswith(".github/workflows/"):
            raise Refus("les fichiers de .github/workflows sont protégés")
        b = await self.branche(r, True)
        trouve = await self.contenu(r, c, b)
        if nom == "gh_ecrire":
            texte = str(a.get("contenu", ""))
            await self.poser(r, c, texte, trouve and trouve[1], f"{'Modifie' if trouve else 'Ajoute'} {a['chemin']}"[:100])
            return "Fichier enregistré.", f"{len(texte.splitlines())} lignes"
        if not trouve:
            raise Refus("ce fichier n'existe pas")
        if nom == "gh_modifier":
            ancien, n = str(a.get("ancien", "")), 0
            if ancien:
                n = trouve[0].count(ancien)
            if n != 1:
                raise Refus(f"le passage à remplacer est présent {n} fois : relis le fichier et donne un passage exact et unique")
            await self.poser(r, c, trouve[0].replace(ancien, str(a.get("nouveau", ""))), trouve[1], f"Modifie {a['chemin']}"[:100])
            return "Fichier modifié.", ""
        await self.api("DELETE", f"{r}/contents/{c}", message=f"Supprime {a['chemin']}"[:100], branch=BRANCHE, sha=trouve[1])
        self.modifies.add(r)
        return "Fichier supprimé.", ""

    async def tester(self, r: str, commandes: str) -> tuple[str, str]:
        if not commandes.strip():
            raise Refus("aucune commande")
        # Le JSON est du YAML valable ; « ${{ » serait interprété par GitHub
        etapes = [{"uses": "actions/checkout@v4", "with": {"persist-credentials": False}},
                  {"uses": "actions/setup-python@v5", "with": {"python-version": "3.12"}},
                  {"name": "Test", "shell": "bash", "run": commandes.replace("${{", "$ {{")}]
        fichier = json.dumps({"name": "Test B2K Agent", "on": {"push": {"branches": [BRANCHE], "paths": [WORKFLOW]}},
                              "permissions": {"contents": "read"},
                              "jobs": {"test": {"runs-on": "ubuntu-latest", "timeout-minutes": 5, "steps": etapes}}},
                             indent=1, ensure_ascii=False)
        fichier = f"# Essai {time.time_ns()}\n" + fichier
        b = await self.branche(r, True)
        trouve = await self.contenu(r, WORKFLOW, b)
        commit = await self.poser(r, WORKFLOW, fichier, trouve and trouve[1], "Lance un test")
        limite, lance = time.monotonic() + ATTENTE_TEST, None
        while time.monotonic() < limite:
            await asyncio.sleep(6)
            d = (await self.api("GET", f"{r}/actions/runs?head_sha={commit}&per_page=1")).json()["workflow_runs"]
            lance = d[0] if d else None
            if lance and lance["status"] == "completed":
                break
        if not lance:
            raise Refus("GitHub n'a pas lancé le test : vérifie que les Actions sont activées dans ce dépôt")
        if lance["status"] != "completed":
            raise Refus(f"test trop long, pas encore fini : {lance['html_url']}")
        travail = (await self.api("GET", f"{r}/actions/runs/{lance['id']}/jobs")).json()["jobs"][0]
        reussi = lance["conclusion"] == "success"
        # Le journal est sur un autre domaine : httpx retire tout seul le jeton en changeant d'adresse
        journal = (await self.api("GET", f"{r}/actions/jobs/{travail['id']}/logs")).text
        journal = re.sub(r"^\ufeff?\d{4}-\S+Z ", "", journal, flags=re.M)
        return f"{'RÉUSSI' if reussi else 'ÉCHEC'}\nFin du journal :\n{journal[-7000:]}", "Réussi" if reussi else "Le programme a échoué"

    async def preparer(self, r: str) -> dict:
        """Ouvre ou retrouve la proposition d'un dépôt."""
        essai = await self.contenu(r, WORKFLOW, BRANCHE)
        if essai:  # le fichier de test n'a rien à faire dans le projet
            await self.api("DELETE", f"{r}/contents/{WORKFLOW}", message="Retire le test", branch=BRANCHE, sha=essai[1])
        ouvertes = (await self.api("GET", f"{r}/pulls?state=open&head={self.moi}:{BRANCHE}")).json()
        return ouvertes[0] if ouvertes else (await self.api(
            "POST", f"{r}/pulls", title="Changements de B2K Agent", head=BRANCHE, base=self.principales[r],
            body="Changements préparés par B2K Agent. Relis-les avant d'accepter.")).json()

    async def proposer(self) -> str:
        """Ouvre (ou retrouve) la proposition de chaque dépôt modifié et renvoie le texte à montrer."""
        lignes = []
        for r in sorted(self.modifies):
            nom, principale = r.rsplit("/", 1)[1], self.principales[r]
            lien = f"https://github.com/{self.moi}/{nom}/compare/{quote(principale)}...{BRANCHE}?expand=1"
            try:
                lien = (await self.preparer(r))["html_url"]
            except (Refus, httpx.HTTPError):
                pass  # le lien de comparaison permet de faire la même chose à la main
            lignes.append(f"- [{nom}]({lien})")
        if not lignes:
            return ""
        return ("\n\n**Rien n'est encore appliqué.** Écris « publie » pour appliquer, ou relis d'abord ici :\n" + "\n".join(lignes))
