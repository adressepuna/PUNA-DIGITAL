# PUNA DIGITAL — prototype évolutif

Plateforme institutionnelle et administrative du Parti de l’Unité Nationale (PUNA), RDC.

## Démarrage local
1. Python 3.10+.
2. `python -m venv .venv` puis activer l’environnement.
3. `pip install -r requirements.txt`.
4. Définir `SECRET_KEY` dans l’environnement.
5. `python app.py`, puis ouvrir `http://127.0.0.1:5000`.

La base utilise SQLite par défaut en local. Pour PostgreSQL, définir `DATABASE_URL` avec l’URL fournie par l’hébergeur. Le schéma initial est créé au démarrage ; prévoir des migrations versionnées avant une exploitation durable.

## Parcours en ligne ajoutés
- `/adhesion` : fiche électronique alignée sur la fiche officielle (identité, études, fédération, déclaration, photo et signature manuscrite à l’écran). La signature et la photo sont conservées dans la base de données avec une référence unique ; les demandes restent « pending » jusqu’au visa du PUNA.
- `/cotisation` : demande de paiement réservée aux références d’adhésion validées ; les demandes sont enregistrées « pending ».
- Le formulaire d’adhésion comporte un consentement explicite, un contrôle de la photo (JPG/PNG/WEBP, 2 Mo maximum) et une signature obligatoire dessinée au doigt, au stylet ou à la souris.
- Une demande ne vaut pas admission et une demande de paiement ne vaut pas paiement confirmé.

## Limites à lever avant exploitation réelle
- Les passerelles M-Pesa, Airtel Money, Orange Money, banque et carte bancaire ne sont pas encore connectées. Les options affichées enregistrent une intention ; elles ne déclenchent aucun débit.
- Aucun espace d’administration authentifié, écran de consultation des signatures/photos, workflow de visa, PDF signé téléchargeable, rapprochement de paiement, carte de membre, reçu comptable ni audit complet n’est encore activé. Ne pas utiliser le prototype pour gérer des dossiers réels avant ces étapes.
- Ajouter authentification forte, permissions par rôle, protection CSRF, migrations, sauvegardes, chiffrement des données sensibles, journal d'audit et politique de conservation avant mise en production.
- Les portraits officiels du fondateur Jean Didier Bolikango et de l'Autorité morale Élysé Bokumwana Maposo restent à intégrer à partir des deux fichiers originaux validés ; ne pas remplacer par des visages extraits d'affiches ou des images trouvées sur Internet.
- Les montants et règles métier doivent être relus avec la version actuelle des textes et les décisions en vigueur du parti. Ne pas extrapoler les montants en francs congolais sans taux officiel approuvé.

## Sécurité
L'appartenance politique est une donnée personnelle particulièrement sensible. Collecter uniquement les informations strictement nécessaires, limiter les accès par fonction, protéger les données au repos et en transit, et définir une durée de conservation. Ne jamais versionner `.env`, mots de passe ou clés API.

Adresse institutionnelle prévue : `punamail@gmail.com` (boîte à créer et administrer par le parti).

## Tests
`pytest -q`
