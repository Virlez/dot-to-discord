# Démarrage rapide : connecter ton Dot à Discord

Le bot transmet les demandes à ton Dot via des issues GitHub **privées**. Tu gardes le même Dot : le bot ne lance pas un autre assistant. Prévois un salon et un rôle dédiés.

## 1. Crée les deux éléments

1. **Discord** : dans le [portail développeur Discord](https://discord.com/developers/applications), crée une application avec un bot et installe-la sur ton serveur, avec les portées `bot` et `applications.commands`. Ne donne pas la permission Administrateur. Laisse les accès privilégiés désactivés. Crée un salon texte dédié et un rôle pour les personnes autorisées. Vérifie que le bot peut voir ce salon et que le rôle peut y utiliser les commandes d’application.
2. **GitHub** : crée un **autre dépôt, privé**, avec les issues activées. Crée un [token à droits limités](https://docs.github.com/fr/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens) pour ce seul dépôt : **Issues : lecture et écriture**, **Metadata : lecture**. Connecte ce même compte GitHub à ton Dot et vérifie que le Dot peut accéder au dépôt privé. Ne rends jamais ce dépôt public.

## 2. Remplis un seul fichier

Télécharge ou clone ce projet. Copie `.env.example` en `.env` dans le même dossier. Renseigne les huit valeurs :

| Variable | Où la trouver |
|---|---|
| `DISCORD_TOKEN` | Portail Discord, page **Bot** |
| `DISCORD_GUILD_ID` | ID de ton serveur Discord |
| `DISCORD_CHANNEL_ID` | ID du salon texte |
| `DISCORD_ROLE_ID` | ID du rôle autorisé, pas `@everyone` |
| `GITHUB_TOKEN` | Token GitHub limité au dépôt privé |
| `GITHUB_QUEUE` | Nom du dépôt privé au format `COMPTE/DEPOT` |
| `GITHUB_QUEUE_ID` | ID du dépôt : `gh api repos/COMPTE/DEPOT --jq .id` |
| `GITHUB_OWNER_ID` | ID du compte GitHub : `gh api user --jq .id` |

Sur Discord, active le **mode développeur** dans les paramètres avancés puis utilise **Copier l’identifiant** sur le serveur, le salon et le rôle. Les commandes `gh` nécessitent [GitHub CLI](https://cli.github.com/) connecté au bon compte. Tu peux aussi lire le champ `id` dans les réponses des mêmes routes de l’API GitHub, avec un accès authentifié pour le dépôt privé.

Garde `.env` sur ton poste. Ne le joins pas à un ticket, ne le pousse pas dans Git et ne colle pas les tokens dans le chat. Pour un hébergeur, utilise son gestionnaire de variables. Les variables de l’hébergeur sont prioritaires.

## 3. Démarre le bot

**Avec Docker Compose** :

```sh
docker compose up --build -d
docker compose logs -f bridge
```

**Avec Python 3.12** :

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python bot.py --check
python bot.py --check-github
python bot.py
```

Sous Windows, tu peux appeler directement `.\.venv\Scripts\python.exe` à la place de `python` après la création de l’environnement. Pour installer les dépendances, utilise alors `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.

`--check` ne contacte aucun service. `--check-github` vérifie uniquement que le token peut lire le dépôt privé attendu : il ne teste pas l’écriture et ne se connecte pas à Discord. Sur Railway, le Dockerfile suffit pour un service en arrière-plan, sans domaine public.

## 4. Fais un essai avant d’automatiser

1. Donne à ton Dot le [prompt d’installation](dot-setup.md), après avoir remplacé les exemples par tes propres identifiants. Le prompt ne contient aucun token.
2. Dans le salon autorisé, lance `/dot-task request:Peux-tu confirmer la réception de ce test ?` puis demande à ton Dot de relever la file et valide sa réponse.
3. Lance `/dot-status number:<numéro>` avec le même compte Discord. Vérifie qu’un autre membre ne peut pas récupérer la réponse. Les demandes ne déclenchent pas un réveil instantané du Dot.

**Commande absente ?** Vérifie que le bot est en ligne, installé sur le bon serveur et que ton rôle peut utiliser les commandes dans le salon. **Vérification GitHub en échec ?** Vérifie le nom, l’ID et la visibilité du dépôt, puis la portée et l’expiration du token. **Pas encore de réponse ?** Vérifie que ton Dot a bien relevé la file et écrit son résultat avec le marqueur prévu.

## Options après le premier essai

- [Recevoir un MP Discord à la fin d’une demande](webhook.md).
- [Réveiller le Dot automatiquement via un événement GitHub](reveil.md), si ton interface prend en charge ce déclencheur.
- [Publier dans un salon depuis un client compatible MCP](mcp-discord.md), avec un webhook Discord séparé et ta validation préalable.
