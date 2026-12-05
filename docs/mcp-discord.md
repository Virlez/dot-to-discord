# Publication Discord via MCP (facultatif)

Ce petit serveur MCP local expose **une seule action** : publier un texte dans
le salon associé à un webhook entrant Discord. Il est prévu pour un client
qui peut lancer un serveur MCP en mode `stdio`, comme Codex. Il ne connecte
pas automatiquement un Dot ChatGPT à Discord, ne réveille pas le Dot et ne
remplace ni la file GitHub privée ni les commandes du bot. Il ne lit aucun
message, ne gère aucun salon et n’envoie pas de MP.

## Installation

1. Dans Discord, crée un [webhook entrant dédié](https://support.discord.com/hc/fr/articles/228383668-Intro-aux-webhooks)
   dans le **salon texte** voulu. Essaie d’abord dans un salon privé de test.
   Garde son URL secrète : toute personne qui la détient peut y publier.
2. Sur le poste qui exécute ton client MCP, installe la dépendance facultative :
   `python -m pip install -r requirements-mcp.txt` (Python 3.12 recommandé,
   dans un environnement virtuel dédié). L’installation du bot ne nécessite
   pas cette dépendance.
3. Fournis l’URL via la variable d’environnement `DISCORD_POST_WEBHOOK_URL`
   au processus qui lance le client MCP, en utilisant ton gestionnaire de
   secrets. Ne colle pas l’URL dans le chat, dans Git, dans le fichier TOML ou
   dans des arguments de commande. Le serveur lit uniquement son environnement.
4. Redémarre le client et vérifie que seul `send_discord_message` apparaît.

Pour [Codex](https://developers.openai.com/codex/mcp), ajoute une configuration
dans ton fichier utilisateur `~/.codex/config.toml`, avec des chemins absolus
sur le poste exécutant le serveur :

```toml
[mcp_servers.discord_publish]
command = "/absolute/path/to/virtualenv/bin/python"
args = ["/absolute/path/to/dot-to-discord/discord_mcp.py"]
env_vars = ["DISCORD_POST_WEBHOOK_URL"]
enabled_tools = ["send_discord_message"]
default_tools_approval_mode = "prompt"
```

Sous Windows, le chemin du Python de l’environnement virtuel se termine par
`Scripts/python.exe`. Utilise les chemins locaux de ton propre poste. Si ton
client ne prend pas en charge les approbations par outil, n'active pas l'envoi
autonome : relis le texte, vérifie le salon et autorise explicitement le message
avant l’appel. Un serveur MCP local n’est pas à lui seul un connecteur natif
dans une conversation Dot.

## Limites et essai

- Le webhook choisit le salon. Aucun paramètre de destination, fil ou mention
  n’est exposé au client MCP. Les mentions et aperçus sont désactivés.
- Seul un texte de 1 800 unités UTF-16 au plus est accepté. Le serveur attend
  que Discord lui renvoie un identifiant de message. Si l’envoi n’est pas
  confirmé, vérifie le salon avant toute nouvelle tentative.
- Le serveur ne suit pas les redirections et ne renvoie pas l’URL secrète ni
  le corps des erreurs HTTP. Il n’ouvre pas de port local.
- Pour un essai réel, valide un message inoffensif dans le salon de test.
  Contrôle ensuite qu’il n’a été publié qu’une fois et au bon endroit.
- Pour désactiver l’accès, retire la configuration MCP et révoque le webhook
  dans Discord. Révoque-le immédiatement si son URL a été exposée.
