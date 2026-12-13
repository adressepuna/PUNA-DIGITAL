# PUNA DIGITAL — Version 1.0 (prototype)

Plateforme institutionnelle et administrative en cours de conception pour le Parti de l’Unité Nationale (PUNA), RDC.

## Démarrage local
1. Python 3.10+ requis.
2. Créer un environnement : `python -m venv .venv`
3. Activer l’environnement virtuel.
4. Installer : `pip install -r requirements.txt`
5. Lancer : `python app.py`
6. Ouvrir : `http://127.0.0.1:5000`

## Déploiement Railway
1. Créer un projet Railway et choisir **Deploy from GitHub repo**.
2. Sélectionner `adressepuna/PUNA-DIGITAL`, branche `main`.
3. Railway détectera Python et installera `requirements.txt`.
4. La commande de démarrage est définie dans le fichier `Procfile`.
5. Ajouter une variable `SECRET_KEY` avec une valeur longue et aléatoire.
6. Ajouter PostgreSQL au projet Railway lorsque la couche de données sera activée.

Important : cette V1 ne connecte pas encore les modules à PostgreSQL. La variable `DATABASE_URL` et le service PostgreSQL seront raccordés lors de la prochaine étape, après validation des règles et documents officiels.

## Tests
`pytest -q`

## État de cette version
- Page publique responsive avec menu mobile, pied de page et animations sobres.
- Carrousel de revue de presse avec contrôles et défilement automatique.
- Espace médias préparé pour les comptes Facebook/YouTube officiels à confirmer.
- Tableau de bord et huit espaces fonctionnels préparés.
- Données uniquement démonstratives ; aucun formulaire ne collecte de données personnelles.
- Aucune authentification ni base de données métier activée.
- Les articles externes sont identifiés comme revue de presse, pas comme publications officielles du PUNA.

## Prochaines étapes
1. Intégrer les sept documents officiels du PUNA.
2. Valider les niveaux hiérarchiques et les rôles à partir des textes.
3. Concevoir le modèle de données PostgreSQL.
4. Ajouter authentification sécurisée, permissions, journal d’audit et tests.
5. Activer les fonctions de gestion après validation.

## Sécurité et confidentialité
Ne pas utiliser cette version pour enregistrer de vrais membres. L’appartenance politique est une donnée personnelle particulièrement sensible. La collecte future devra être limitée au strict nécessaire, justifiée, protégée, avec accès par rôle et durée de conservation définie. Ne jamais versionner de mots de passe, clés API ou fichiers `.env`.

Adresse institutionnelle prévue : `punamail@gmail.com` (boîte à créer et contrôler par le parti).
