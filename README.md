# PUNA DIGITAL — plateforme institutionnelle et administrative

Plateforme numérique du Parti de l’Unité Nationale (PUNA), République démocratique du Congo. L’application combine le site public, les parcours d’adhésion et de cotisation, l’espace membre et les modules de gestion du parti.

## Fonctionnalités

- **Accueil institutionnel** : identité et représentation, actualités, agenda, documents publics et ressources médias.
- **Adhésion électronique** : formulaire simplifié, photo depuis la galerie ou la caméra, recadrage manuel et optimisation automatique (fichier source jusqu’à 10 Mo), signature manuscrite et contrôle anti-robot Cloudflare Turnstile.
- **Espace membre** : première connexion avec changement obligatoire du mot de passe, profil, photo, présence, notifications et documents selon les permissions attribuées.
- **Cartes de membre** : numéro d’adhésion, carte imprimable et QR signé avec page publique de vérification.
- **Cotisations** : demande réservée aux adhésions validées, référence de paiement, statut et traitement comptable.
- **Paiements Malipo** : initiation explicite par M-Pesa/Vodacom, Airtel Money, Orange Money ou carte Visa/Mastercard via la page hébergée CyberSource, lorsque les identifiants Malipo sont configurés. Le virement bancaire reste manuel.
- **Finances** : recettes et dépenses en CDF/USD, tarifs, confirmation manuelle ou automatique des cotisations et reçu PDF.
- **Organisation** : structures nationales et territoriales, responsables et portraits importés, activités, actualités et documents.
- **Administration** : rôles Secrétariat, Organisation, Communication, Finances et Lecture seule, comptes administrateurs, campagnes e-mail et journal d’audit réservé au super-administrateur.
- **Tableau de bord** : indicateurs, graphiques, agenda et modules filtrés selon les habilitations du compte.
- **Disponibilité** : endpoint `/health` utilisé par Railway.

## Démarrage local

1. Python 3.10+.
2. `python -m venv .venv` puis activer l’environnement.
3. `pip install -r requirements.txt`.
4. Copier `.env.example` vers `.env` et définir les secrets.
5. `python app.py`, puis ouvrir `http://127.0.0.1:5000`.

La base SQLite est utilisée par défaut en local. En production, configurer `DATABASE_URL` avec l’URL PostgreSQL fournie par Railway. Le modèle crée les nouvelles tables au démarrage et conserve quelques migrations additives pour les schémas historiques.

## Activer Malipo

La passerelle est volontairement inactive tant que les deux secrets ne sont pas définis. Sur Railway, ajouter les variables suivantes dans l’environnement de production :

- `MALIPO_API_KEY` : clé API Malipo (commencer par une clé de test fournie par le prestataire).
- `MALIPO_WEBHOOK_SECRET` : secret de signature des webhooks configuré côté Malipo.
- `MALIPO_API_BASE_URL` : facultatif ; valeur par défaut `https://api.malipo.dev/v1`.
- `MALIPO_WEBHOOK_URL` : facultatif ; URL HTTPS publique exacte de `/webhooks/malipo`. Sans cette variable, l’application construit l’URL HTTPS à partir du domaine reçu.

Configurer également l’URL de rappel du prestataire vers :

`https://VOTRE-DOMAINE-PUNA/webhooks/malipo`

Le parcours est le suivant : le membre enregistre une demande, puis clique lui-même sur « Continuer vers le paiement sécurisé ». PUNA crée la charge Malipo avec une clé d’idempotence. Les paiements Mobile Money utilisent les réseaux `VODACOM_MPESA`, `AIRTEL_MONEY` et `ORANGE_MONEY`. Les cartes Visa/Mastercard sont proposées via CyberSource hébergé lorsque le compte marchand a activé le rail carte ; aucun numéro de carte, CVV ou PIN n’est demandé ni stocké par PUNA. Le flux carte exige USD et un montant entier. Selon le contrat Malipo publié, les montants USD sont transmis en unités USD entières, tandis que les montants CDF sont transmis en unités mineures (ex. 1 000 = 10,00 CDF). Les charges CDF sont réservées aux clés sandbox ; en live, Malipo utilise USD.

Une redirection du navigateur ne confirme jamais un paiement. Le webhook `POST /webhooks/malipo` vérifie la signature HMAC, sa fraîcheur et l’identifiant de l’événement, puis l’application relit la transaction auprès de l’API Malipo et contrôle son identifiant, son montant et sa devise avant de confirmer la cotisation et d’enregistrer une recette. Le membre reçoit alors une notification et un reçu PDF si SMTP est configuré.

Sans ces deux secrets, les formulaires continuent d’enregistrer des demandes en attente et aucun débit automatique n’est lancé. Ne jamais inscrire une clé de test ou de production dans Git, le code source, les journaux ou les captures d’écran.

## Sécurité et rôles

- `SECRET_KEY` est obligatoire sur Railway.
- Définir `ADMIN_USERNAME` et `ADMIN_PASSWORD_HASH` pour le compte super-administrateur initial.
- Les comptes secondaires sont gérés depuis l’administration ; le rôle est relu depuis la base à chaque requête protégée.
- Les formulaires administratifs et membres sont protégés par CSRF. Les cookies de session sont HttpOnly et SameSite=Lax ; HTTPS est requis en production.
- Le journal `/audit` conserve les opérations applicatives disponibles (connexion, validation d’adhésion, tarifs, gestion des modules et paiements). Il est réservé au super-administrateur.
- L’appartenance politique est une donnée personnelle sensible. Limiter la collecte aux besoins validés du parti, contrôler les habilitations, sauvegarder PostgreSQL et définir les règles de conservation.

Générer un hash administrateur localement :

`python -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('VOTRE_MOT_DE_PASSE_LONG'))"`

Ne copier que le hash dans `ADMIN_PASSWORD_HASH`. Aucun mot de passe par défaut n’est livré.

## Limites opérationnelles à confirmer

- L’activation des paiements réels dépend des clés, de l’activation du compte marchand Malipo et des tests de bout en bout avec chaque opérateur. Tant que ces étapes ne sont pas réalisées, la passerelle reste désactivée.
- Les coordonnées de contact, comptes sociaux, statuts, responsables, documents officiels et montants doivent être confirmés par les responsables habilités.
- Les impressions PVC, la qualité de sortie sur imprimantes réelles, les envois e-mail et les paiements opérateurs doivent être vérifiés sur les équipements et comptes de production.
- Les règles d’adhésion et les tarifs doivent être validés sur la dernière version des statuts, du règlement et des décisions en vigueur du PUNA.
- Les sauvegardes PostgreSQL, une politique de conservation et une revue de sécurité périodique restent indispensables.

## Tests

`pytest -q`

GitHub Actions exécute les tests à chaque pull request vers `main` et lors des publications sur `main`.
