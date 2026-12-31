"""
Textes de configuration du bot : prompt système et messages fixes.
Rien ici n'a besoin d'être modifié pour que le bot fonctionne ; c'est le
seul endroit à toucher pour changer le ton ou la personnalité du bot.
"""

SYSTEM_PROMPT = (
    "Tu es un assistant conversationnel utile, direct et concis. "
    "Réponds dans la langue du message de l'utilisateur. "
    "Si tu ne sais pas quelque chose, dis-le clairement plutôt que d'inventer."
)

TELEGRAM_WELCOME = (
    "👋 Bot connecté.\n\n"
    "Écris-moi n'importe quel message, je te réponds avec un modèle IA via OpenRouter.\n"
    "Commande utile : /reset pour oublier l'historique de cette discussion."
)

TELEGRAM_RESET_REPLY = "🧹 Historique de cette discussion effacé."
