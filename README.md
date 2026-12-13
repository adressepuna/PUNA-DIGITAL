# PUNA DIGITAL — prototype évolutif

Plateforme institutionnelle et administrative du Parti de l’Unité Nationale (PUNA), RDC.

## Démarrage local
1. Python 3.10+.
2. `python -m venv .venv` puis activer l’environnement.
3. `pip install -r requirements.txt`.
4. Définir `SECRET_KEY` dans l’environnement.
5. Configurer `ADMIN_USERNAME` et `ADMIN_PASSWORD_HASH` (voir Sécurité).
6. `python app.py`, puis ouvrir `http://127.0.0.1:5000`.

La base utilise SQLite par défaut en local. Pour PostgreSQL, définir `DATABASE_URL` avec l’URL fournie par l’hébergeur. Le schéma initial est créé au démarrage ; prévoir des migrations versionnées avant une exploitation durable.

## Parcours en ligne ajoutés
- `/adhesion` : fiche électronique alignée sur la fiche officielle (identité, études, fédération, déclaration, photo et signature manuscrite à l’écran). La signature et la photo sont conservées dans la base de données avec une référence unique ; les demandes restent « pending » jusqu’au visa du PUNA.
- `/cotisation` : demande de cotisation réservée aux références d’adhésion validées ; les demandes sont enregistrées « pending » et ne déclenchent aucun débit.
- `/suivi` : consultation du statut d’une demande par référence et numéro de téléphone.
- `/membres` : espace protégé de revue des candidatures, validation/rejet avec motif et attribution d’un numéro de membre.
- `/membres/<référence>/carte` : aperçu imprimable de la carte pour un membre validé ; impression format PVC prévue, à contrôler sur imprimante réelle.
- `/health` : contrôle de disponibilité utilisé par Railway.
- Le formulaire d’adhésion comporte un consentement explicite, un contrôle de la photo (JPG/PNG/WEBP, 2 Mo maximum) et une signature obligatoire dessinée au doigt, au stylet ou à la souris.
- Une demande ne vaut pas admission et une demande de paiement ne vaut pas paiement confirmé.

## Limites à lever avant exploitation réelle
- Les passerelles M-Pesa, Airtel Money, Orange Money, banque et carte bancaire ne sont pas encore connectées. Les options affichées enregistrent une intention ; elles ne déclenchent aucun débit.
- Le tableau de bord reste à compléter par des rôles distincts (administrateur, secrétariat, finances, fédérations), un audit horodaté et des règles de validation à deux niveaux.
- Le parcours de carte est un premier aperçu imprimable, pas encore une carte sécurisée avec QR de vérification public, recto-verso PVC ni signature/cachet approuvés.
- Les structures provinciales, responsables, activités, actualités et documents sont encore des modules de préparation : leurs formulaires CRUD et leurs permissions ne sont pas tous opérationnels.
- Les tests automatisés doivent réussir sur GitHub Actions et une vérification manuelle sur Railway reste nécessaire avant l’utilisation de données réelles.
- Ajouter authentification forte, permissions par rôle, protection CSRF, migrations, sauvegardes, chiffrement des données sensibles, journal d'audit et politique de conservation avant mise en production.
- Les portraits officiels du fondateur Jean Didier Bolikango et de l'Autorité morale Élysé Bokumwana Maposo restent à intégrer à partir des deux fichiers originaux validés ; ne pas remplacer par des visages extraits d'affiches ou des images trouvées sur Internet.
- Les montants et règles métier doivent être relus avec la version actuelle des textes et les décisions en vigueur du parti. Ne pas extrapoler les montants en francs congolais sans taux officiel approuvé.

## Sécurité
L'appartenance politique est une donnée personnelle particulièrement sensible. Collecter uniquement les informations strictement nécessaires, limiter les accès par fonction, protéger les données au repos et en transit, et définir une durée de conservation. Ne jamais versionner `.env`, mots de passe ou clés API.

Les coordonnées de contact et les comptes sociaux doivent être confirmés par les responsables habilités avant publication.

## Tests
`pytest -q`


### Connexion administrateur
- Page de connexion : /connexion. Les pages /gestion et tous les modules internes redirigent vers la connexion sans session valide.
- Déconnexion par formulaire POST protégé CSRF (/deconnexion). Les cookies sont HttpOnly et SameSite=Lax ; activer COOKIE_SECURE=1 uniquement avec HTTPS.
- Aucun compte ou mot de passe par défaut n’est livré. Définir ADMIN_USERNAME et ADMIN_PASSWORD_HASH dans les variables secrètes de l’hébergeur.
- En environnement Railway, SECRET_KEY est obligatoire ; l’application refuse de démarrer si elle est absente. Le point /health permet à Railway de vérifier que le service répond. Générer le hash localement avec : python -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('VOTRE_MOT_DE_PASSE_LONG'))" puis copier uniquement le hash dans ADMIN_PASSWORD_HASH. Ne jamais publier le mot de passe ou le hash dans Git.
- La connexion est désactivée tant que ces variables ne sont pas configurées. Prévoir une limitation des tentatives côté infrastructure avant exposition publique.
- Cette version gère un seul compte administrateur configuré par environnement ; multi-comptes, rôles fins, récupération sécurisée et journal d’audit restent à développer.


## Modules administratifs ajoutés dans la refonte

- **Structures** : création et répertoire des unités nationales, provinciales, fédérations, sections et cellules, avec rattachement hiérarchique.
- **Responsabilités & représentation** : enregistrement des titulaires, fonction, rattachement, portrait et dates de mandat.
- **Activités** : planification des réunions et événements avec date, lieu et description.
- **Actualités** : rédaction de publications, brouillons et publication sur l'accueil public.
- **Documents** : dépôt de fichiers PDF, Word et images, classement par catégorie et choix de visibilité publique.
- **Finances** : registre des recettes et dépenses en CDF/USD, synthèse séparée par devise et accès au suivi des demandes de cotisation. Les entrées comptables ne confirment pas les paiements opérateurs.
- **Administration** : comptes secondaires avec rôles Secrétariat, Organisation, Communication, Finances et Lecture seule ; journal d'audit des principales opérations.
- **Tableau de bord** : indicateurs réels, courbe des demandes d'adhésion, synthèse de trésorerie, agenda et publications récentes.
- **Accueil public** : affichage dynamique des actualités, événements et documents publiés depuis l'administration ; navigation latérale sur mobile et section Responsabilités & Représentation.

## Précautions de mise en production

Les nouveaux modules créent leurs tables automatiquement au démarrage (db.create_all). Les documents officiels du parti doivent être déposés par un administrateur habilité avant d'être présentés comme références. Les liens Facebook/YouTube officiels doivent être confirmés avant intégration d'un flux social ou d'un lecteur externe. Les passerelles de paiement restent à connecter et à tester avec les opérateurs ; aucun paiement n'est réputé encaissé par la seule création d'une demande ou d'une ligne de trésorerie.

Les comptes secondaires ne remplacent pas un dispositif complet d'authentification forte. Prévoir sauvegardes PostgreSQL, migrations versionnées, politique de conservation des données, revue de sécurité et tests sur environnement de préproduction avant ouverture générale.
