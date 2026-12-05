# Notification privée par webhook GitHub

Ce module facultatif prévient le demandeur en MP Discord quand ton Dot ajoute un résultat à l’issue privée. Le MP **ne contient ni la réponse ni le texte de la demande** : la réponse reste accessible via `/dot-status` dans le salon d’origine. Un membre qui n’a plus le rôle autorisé n’est pas notifié. Si les MP sont fermés, rien n’est publié dans un salon.

1. Génère un secret aléatoire, par exemple avec `openssl rand -hex 32`. Stocke-le dans `GITHUB_WEBHOOK_SECRET` sur l’hébergeur et dans le champ **Secret** du webhook GitHub. Ne le mets pas dans le code ou dans le chat.
2. Expose le port du worker derrière une URL **HTTPS** que GitHub peut joindre. Le port interne est `PORT` (par défaut `8080`). Configure `GITHUB_WEBHOOK_STATE` vers un fichier SQLite sur un volume persistant et accessible en écriture au worker. Ne déploie qu’une instance.
3. Dans les réglages du **dépôt privé**, crée un webhook dont l’URL finit par `/webhooks/github`, sélectionne `application/json` et coche uniquement **Issue comments**. Conserve la validation TLS.
4. Fais un essai sur une demande inoffensive. Après le commentaire de résultat approuvé, confirme que le demandeur reçoit le MP et que `/dot-status` affiche la réponse. Vérifie aussi qu’une nouvelle livraison du même événement ne renvoie pas de MP.

Avec Docker Compose, l’option ci-dessous monte un volume et n’ouvre le port que sur la boucle locale. Il faut configurer ton propre proxy HTTPS vers ce port pour recevoir GitHub. Sur un hébergeur, utilise ses variables et son volume au lieu de cet exemple.

```sh
docker compose -f compose.yaml -f compose.webhook.yaml up --build -d
```

Le worker valide la signature HMAC, l’identité du dépôt et de l’auteur, puis relit le ticket et le commentaire exacts via l’API avant la notification. Il réserve au plus **un MP par demande** dans SQLite avant de l’envoyer. Un HTTP `202` signifie « événement accepté », pas « MP remis ». En cas de redémarrage avant la réservation, tu peux relivrer l’événement depuis GitHub. Après la réservation, un envoi ambigu n’est pas retenté pour éviter un doublon : utilise `/dot-status`. Conserver le volume garde cette protection après redémarrage.

La [documentation officielle GitHub](https://docs.github.com/fr/webhooks/using-webhooks/validating-webhook-deliveries) détaille la configuration et la validation de la signature. Ce webhook est le trajet **GitHub vers le bot**, pas un réveil du Dot et pas un webhook de publication publique.
