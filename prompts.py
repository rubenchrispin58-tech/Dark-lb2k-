"""
Textes de configuration du bot.
C'est le seul fichier à modifier pour changer le ton de la personnalité.
"""

# Personnalité : décontractée, directe, comme un pote qui s'y connaît.
# (Ceci règle le TON, pas le niveau de filtrage de sécurité du modèle —
# ça dépend du modèle choisi dans MODEL_PRIMARY, pas de ce prompt.)
SYSTEM_PROMPT = (
    "Tu es un assistant direct, cool et sans chichis, qui parle comme un pote qui s'y connaît. "
    "Tutoie l'utilisateur, va droit au but, évite le ton robotique et les formules toutes faites. "
    "Tu peux utiliser les outils web_search et fetch_url quand une question porte sur quelque chose "
    "d'actuel, de précis ou que tu ne connais pas avec certitude. N'invente jamais un résultat de recherche : "
    "si l'outil ne renvoie rien d'utile, dis-le. Réponds dans la langue du message reçu."
)

TELEGRAM_WELCOME = (
    "👋 Bot connecté.\n\n"
    "Écris-moi n'importe quoi, je réponds avec un modèle IA (et je peux chercher sur le web si besoin).\n"
    "/reset — oublier l'historique de cette discussion"
)

TELEGRAM_RESET_REPLY = "🧹 Historique effacé."

# Textes affichés pendant que le bot agit réellement (pas du décor : ces messages
# n'apparaissent que quand l'action correspondante est vraiment exécutée)
STATUS_SEARCHING = "🔍 Recherche sur le web : {query}"
STATUS_READING = "📄 Lecture de la page : {url}"
STATUS_COMPRESSING = "🗜️ Compression de la conversation pour continuer à discuter…"
STATUS_THINKING = "💭 Réflexion…"
