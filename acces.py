"""
Essais gratuits, abonnements d'un mois, anciens codes à vie et administrateur, sans base de données.

ADMIN_CODE (variable Render, 12 caractères ou plus) sert de code secret à l'administrateur
et signe les codes d'accès : un code reste donc valable même après un redémarrage.
Le changer annule tous les codes déjà vendus. Sans ADMIN_CODE, il n'y a aucune limite.
USDT_ADRESSE et USDT_RESEAU (facultatifs) : paiement en USDT, caché tant que les deux ne sont pas remplis.
PRIX_V52_HTG (facultatif) : prix de B2K V5.2 Max en gourdes, ex. 800 HTG.
CODES_BLOQUES (facultatif) : identifiants à bloquer, séparés par des virgules.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from collections import OrderedDict

ESSAIS = 10
JOURS = 31  # durée d'un abonnement
FORMULES = {
    "v3": {"nom": "B2K V3", "prix": "3 $", "htg": "500 HTG"},
    "v52": {"nom": "B2K V5.2 Max", "prix": "5 $", "htg": os.environ.get("PRIX_V52_HTG", "").strip()},
}
USDT_ADRESSE = os.environ.get("USDT_ADRESSE", "").strip()
USDT_RESEAU = os.environ.get("USDT_RESEAU", "").strip()
WHATSAPP = "50943528461"
NATCASH_NUMERO = "+509 43 52 84 61"
NATCASH_NOM = "Lucson Poutoute"

ADMIN_CODE = os.environ.get("ADMIN_CODE", "").strip()
ACTIF = len(ADMIN_CODE) >= 12
BLOQUES = {x.strip().upper() for x in os.environ.get("CODES_BLOQUES", "").split(",") if x.strip()}
# Calcul volontairement lent : on ne peut pas deviner ADMIN_CODE à partir d'un code vendu
CLE = hashlib.scrypt(ADMIN_CODE.encode(), salt=b"dark-b2k", n=2**14, r=8, p=1) if ACTIF else secrets.token_bytes(32)

COOKIE = "b2k"
MAX_SUIVIS = 5000
NOUVEAUX_PAR_IP = 20       # nouveaux utilisateurs par jour et par connexion (les réseaux mobiles partagent une adresse)
TENTATIVES_PAR_HEURE = 10  # codes essayés par connexion

usages: "OrderedDict[str, int]" = OrderedDict()   # identifiant -> essais utilisés
_compteurs: "OrderedDict[str, tuple[float, int]]" = OrderedDict()


def _signer(texte: str, taille: int = 16) -> str:
    return base64.b32encode(hmac.new(CLE, texte.encode(), hashlib.sha256).digest()).decode()[:taille]


def _depasse(cle: str, maximum: int, duree: float) -> bool:
    """Compte un événement ; vrai si la limite est dépassée pendant la durée donnée."""
    maintenant = time.monotonic()
    fin, n = _compteurs.get(cle, (0.0, 0))
    if maintenant > fin:
        fin, n = maintenant + duree, 0
    _compteurs[cle] = (fin, n + 1)
    _compteurs.move_to_end(cle)
    while len(_compteurs) > MAX_SUIVIS:
        _compteurs.popitem(last=False)
    return n + 1 > maximum


# ---------- codes ----------
def nettoyer_id(texte: str) -> str:
    ident = re.sub(r"\s", "", texte or "").upper()
    return ident if re.fullmatch(r"[A-Z0-9]{4,24}", ident) else ""


def code_a_vie(ident: str) -> str:
    s = _signer("vie:" + ident)
    return "-".join((ident, s[:4], s[4:8], s[8:12], s[12:]))


def aujourdhui() -> int:
    return int(time.time() // 86400)


def code_abonnement(ident: str, formule: str) -> str:
    """Code d'un mois : identifiant, formule et dernier jour sont signés ensemble."""
    fin = aujourdhui() + JOURS
    s = _signer(f"mois:{ident}:{formule}:{fin}")
    return "-".join((ident, f"{formule.upper()}J{fin}", s[:4], s[4:8], s[8:12], s[12:]))


def verifier_abonnement(code: str) -> dict | None:
    """Renvoie {"id", "role", "fin"} si l'abonnement est valable et pas terminé."""
    m = re.fullmatch(r"([A-Z0-9]{4,24})-(V3|V52)J(\d{5,6})-([A-Z2-7-]{19})", re.sub(r"\s", "", code or "").upper())
    if not m or m[1] in BLOQUES:
        return None
    ident, formule, fin = m[1], m[2].lower(), int(m[3])
    if not hmac.compare_digest(m[4].replace("-", ""), _signer(f"mois:{ident}:{formule}:{fin}")) or fin < aujourdhui():
        return None
    return {"id": ident, "role": formule, "fin": fin}


def verifier_code(code: str) -> str:
    """Renvoie l'identifiant si le code à vie est valable, sinon une chaîne vide."""
    ident, _, signature = re.sub(r"\s", "", code or "").upper().partition("-")
    ident = nettoyer_id(ident)
    if not ident or ident in BLOQUES or not signature.isascii():
        return ""
    return ident if hmac.compare_digest(signature.replace("-", ""), _signer("vie:" + ident)) else ""


def est_admin(code: str) -> bool:
    return ACTIF and hmac.compare_digest((code or "").strip().encode(), ADMIN_CODE.encode())


def trop_de_tentatives(ip: str) -> bool:
    return _depasse("code:" + ip, TENTATIVES_PAR_HEURE, 3600) | _depasse("code:tous", 300, 3600)


# ---------- essais ----------
def utilises(ident: str, connu: int = 0) -> int:
    """Le compteur en mémoire fait foi ; après un redémarrage, on repart de celui du cookie."""
    return usages.get(ident, connu)


def compter(ident: str, connu: int = 0, combien: int = 1) -> int:
    n = max(0, utilises(ident, connu) + combien)
    usages[ident] = n
    usages.move_to_end(ident)
    while len(usages) > MAX_SUIVIS:
        usages.popitem(last=False)
    return n


# ---------- cookie signé (site) ----------
def creer_cookie(compte: dict) -> str:
    corps = base64.urlsafe_b64encode(json.dumps(compte, separators=(",", ":")).encode()).decode().rstrip("=")
    return f"{corps}.{_signer('cookie:' + corps, 32)}"


def lire_cookie(valeur: str | None) -> dict | None:
    corps, _, signature = (valeur or "").partition(".")
    if not corps or not signature.isascii() or not hmac.compare_digest(signature, _signer("cookie:" + corps, 32)):
        return None
    try:
        compte = json.loads(base64.urlsafe_b64decode(corps + "=" * (-len(corps) % 4)))
    except ValueError:
        return None
    bloque = compte["role"] in ("vie", *FORMULES) and compte["id"] in BLOQUES
    if bloque or (compte["role"] in FORMULES and compte.get("fin", 0) < aujourdhui()):
        compte["role"] = "essai"
        compte["n"] = ESSAIS
    return compte


def nouveau_compte(ip: str) -> dict:
    trop = _depasse("nouveau:" + ip, NOUVEAUX_PAR_IP, 86400)
    ident = base64.b32encode(secrets.token_bytes(5)).decode()
    return {"id": ident, "role": "essai", "n": ESSAIS if trop else 0}


def restants(compte: dict) -> int:
    return max(0, ESSAIS - utilises(compte["id"], compte["n"]))


def resume(compte: dict) -> dict:
    return {"actif": ACTIF, "id": compte["id"], "role": compte["role"], "agent": compte["role"] == "admin" and bool(os.environ.get("GITHUB_TOKEN", "").strip()), "essais": ESSAIS,
            "restants": restants(compte), "whatsapp": WHATSAPP, "formules": FORMULES,
            "jours": max(0, compte["fin"] - aujourdhui()) if compte["role"] in FORMULES else None,
            "usdt": {"adresse": USDT_ADRESSE, "reseau": USDT_RESEAU} if USDT_ADRESSE and USDT_RESEAU else None,
            "natcash": {"numero": NATCASH_NUMERO, "nom": NATCASH_NOM}}


# ---------- Telegram : la preuve d'accès est gardée dans un message épinglé de la discussion ----------
def id_telegram(chat_id: int) -> str:
    return f"TG{chat_id}".replace("-", "G")


def preuve_admin(chat_id: int) -> str:
    return "ADMIN-" + _signer(f"admin:{chat_id}")


def role_dans_texte(texte: str, chat_id: int) -> str:
    for mot in (texte or "").split():
        if mot == preuve_admin(chat_id):
            return "admin"
        if abonnement := verifier_abonnement(mot):
            return abonnement["role"]
        if mot.count("-") == 4 and verifier_code(mot):
            return "vie"
    return ""
