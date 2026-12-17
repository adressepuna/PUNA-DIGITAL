# Audit technique — PUNA DIGITAL

Date de l'audit : 17 décembre 2026  
Branche de travail : `feature/puna-access-and-media-improvements`  
Branche de référence : `main`  
Commit de référence : `340cb0fb126030ab7ffca9d0d0e6a22cfbce13a0`

## 1. État général observé

- Application Flask monolithique dans `app.py` (environ 4 563 lignes au moment de l'audit).
- SQLAlchemy avec configuration SQLite locale et PostgreSQL via `DATABASE_URL`.
- Initialisation du schéma par `db.create_all()`, suivie de migrations SQL additives exécutées au démarrage.
- Protection CSRF globale via Flask-WTF.
- Tests automatisés présents dans `tests/test_app.py`.
- Les fonctionnalités existantes comprennent notamment les adhésions, comptes membres, structures, responsables, activités, actualités, documents, finances, comptes administrateurs, corbeille et journal d'audit.

## 2. Constatations par besoin

### 2.1 Rôles et autorisations

Le modèle `AdminUser` contient actuellement un seul champ `role` (chaîne de 32 caractères). La liste `ADMIN_ROLES` est codée en dur : administrateur général, secrétariat, organisation, communication, finances et consultation seule.

Les contrôles sont répartis entre :
- `admin_required` : authentification et compte actif ;
- `role_required(*roles)` : comparaison avec une liste fixe de rôles ;
- `_module_access(section)` : matrice de modules codée en dur.

L'administration actuelle permet de créer un compte et de lui attribuer un rôle unique. Elle ne permet pas de créer librement des rôles, d'attribuer plusieurs fonctions, ni de gérer des permissions granulaires indépendamment du rôle.

**Conséquence :** les rôles Secrétaire permanent, Intendant, Présidence nationale et Informaticien ne peuvent pas être configurés proprement sans évolution du modèle et des contrôles côté serveur.

### 2.2 Adhésion et photo

Le formulaire partagé par l'adhésion publique et l'enregistrement local utilise le même composant photo. Il permet déjà l'import depuis le téléphone/ordinateur, la capture caméra, l'aperçu, le zoom et le recadrage.

Le champ photo est obligatoire et il n'existe pas de commande explicite « Supprimer / Reprendre » pour effacer la sélection et revenir à l'état initial. Le serveur vérifie le type, la taille et la lisibilité de l'image avant optimisation.

**Conséquence :** ajouter un contrôle de réinitialisation côté interface, en révoquant l'URL temporaire et en vidant réellement le champ fichier. Le comportement doit être testé sur le formulaire public et le formulaire local.

### 2.3 Navigation d'administration

La navigation principale est actuellement rendue dans une barre latérale. La barre supérieure contient le fil d'Ariane, l'historique de navigation, la langue et le profil. Le JavaScript existant transforme le menu en tiroir sur mobile.

**Conséquence :** l'absence de menus dans la barre supérieure sur ordinateur est due à l'architecture actuelle, pas à un défaut de chargement. Une navigation horizontale sous l'en-tête nécessitera une adaptation coordonnée du template, des styles et des règles d'accès. Le tiroir mobile doit être conservé.

### 2.4 Photos et vidéos

Le dépôt contient une section publique de présentation des médias, mais l'inventaire des templates ne montre pas de véritable module d'administration de galerie avec albums, fichiers média, miniatures et consultation intégrée.

**Conséquence :** créer un module média dédié (métadonnées, stockage, albums, publication, archivage et contrôle d'accès) plutôt que détourner le module actualités ou documents.

## 3. Architecture cible recommandée

1. **AdminRole** : clé stable, nom affiché, description, statut actif.
2. **AdminPermission** : permission indépendante, avec module et action (consulter, créer, modifier, valider, publier, archiver, supprimer, gérer).
3. **AdminUserRole** : relation plusieurs-à-plusieurs entre comptes et rôles, avec traçabilité de l'attribution.
4. **AdminUserPermission** : exceptions individuelles (autorisation ou refus explicite), sans modifier les permissions partagées du rôle.
5. **Périmètre d'accès** : national, province, fédération ou structure ; à appliquer côté serveur à chaque requête métier.
6. **Journal d'audit** : journaliser création/modification/suppression des rôles, permissions et affectations.

Les rôles initiaux seront fournis comme modèles modifiables : Administrateur général, Présidence nationale, Secrétaire général, Secrétaire permanent, Intendant, Informaticien, Finances, Communication, Organisation et Membre. L'intendance ne recevra aucune permission financière par défaut.

## 4. Plan de réalisation sécurisé

### Phase 1 — Autorisations (priorité)
- Ajouter les tables RBAC sans supprimer ni renommer les champs historiques.
- Initialiser les rôles historiques et leurs permissions équivalentes.
- Migrer les comptes existants vers les relations de rôles sans interrompre les sessions ni retirer leurs accès.
- Centraliser les contrôles serveur et distinguer lecture, création, modification, validation, publication, archivage et suppression.
- Ajouter l'interface d'administration des rôles, permissions et affectations multiples.
- Ajouter des tests d'accès positif et négatif, y compris l'étanchéité entre Intendance et Finances.

### Phase 2 — Navigation
- Barre de navigation horizontale sur ordinateur, sous l'en-tête.
- Menus déroulants filtrés par permissions effectives.
- Tiroir mobile existant conservé et amélioré pour l'accessibilité.

### Phase 3 — Adhésion
- Actions « Changer », « Supprimer » et « Reprendre la photo ».
- Réinitialisation réelle du fichier sélectionné et de l'aperçu.
- Tests local/en ligne et validation serveur inchangée.

### Phase 4 — Espaces métiers et médias
- Espaces Présidence nationale, Secrétariat permanent, Intendance et Informatique.
- Inventaire des biens distinct du registre financier.
- Galerie photos/vidéos avec albums, miniatures, lecteur intégré et modération.
- Puis courriers, réunions, rapports et statistiques.

## 5. Précautions de déploiement

- Ne pas remplacer la base de données ni réinitialiser les comptes existants.
- Migrations additives et compatibles SQLite/PostgreSQL.
- Ne pas modifier les permissions en se fiant uniquement à l'affichage des menus : chaque route doit vérifier l'autorisation côté serveur.
- Ne pas attribuer automatiquement un accès financier à l'Intendance.
- Conserver `main` intacte pendant le développement ; fusionner seulement après tests et revue des différences.
- La présence d'un commit sur GitHub ne prouve pas le déploiement Railway. La production devra être vérifiée séparément après fusion/déploiement.

## 6. Limites de cet audit

Cet audit est fondé sur les fichiers du dépôt accessibles au moment indiqué. Il ne constitue pas une validation de la production Railway, ni un test d'exécution complet de l'application. Les tests existants ont été inspectés, mais leur exécution sur une base de test n'a pas encore été réalisée dans cet environnement.


## 7. Réalisation sur la branche de travail

Les éléments suivants ont été ajoutés après l'audit :

- Tables RBAC additives : rôles, permissions, liaisons rôle-permission, affectations multiples compte-rôle et exceptions individuelles autoriser/refuser.
- Rôles initiaux : Présidence nationale, Secrétaire permanent, Intendance et Informaticien, en plus des rôles historiques.
- Les permissions par défaut sont initialisées une seule fois. Les réglages personnalisés ne sont pas réappliqués à chaque redémarrage.
- Les contrôles des modules et des routes sensibles utilisent les permissions effectives côté serveur.
- L'Intendance est créée sans droits financiers ; le cumul des rôles Intendance et Finances et les dérogations financières individuelles à un compte Intendance sont bloqués.
- L'administration permet de créer/modifier/désactiver des rôles, de gérer leurs permissions, d'attribuer plusieurs fonctions à un compte et d'ajouter une exception individuelle.
- La navigation horizontale sur ordinateur est ajoutée. Les menus ordinateur et téléphone sont filtrés à partir des permissions effectives ; le tiroir mobile existant est conservé.
- Le formulaire photo d'adhésion permet de supprimer la photo choisie et de recommencer.

### Validation automatisée

Une exécution GitHub Actions a réussi sur le commit `0b7f821a629f9bc73bceb31b9d08f954cf2c9481` : **46 tests réussis**. Cette exécution précède les dernières retouches de navigation et de présentation RBAC ; la validation du commit final doit donc être confirmée séparément.

### Éléments encore non livrés

- Portée des permissions par province, fédération ou structure, avec contrôle d'accès aux enregistrements individuels.
- Module de galerie photos/vidéos avec albums et lecteur intégré.
- Module d'inventaire/intendance et espaces métiers dédiés.
- Tests de migration sur une copie PostgreSQL représentative et revue visuelle sur téléphone et ordinateur.


## 8. Galerie médias et Intendance

### Galerie photos et vidéos
- Nouveau registre `PartyMedia` : titre, description, album, type de média, fichier, miniature, statut public/brouillon et archivage.
- Téléversement direct de photos JPG/PNG/WEBP (10 Mo maximum) et vidéos MP4/WEBM (50 Mo maximum).
- Les photos sont optimisées et disposent d'une miniature générée automatiquement ; une couverture facultative est proposée pour les vidéos.
- Les nouveaux médias restent en brouillon. La publication et l'archivage sont des actions distinctes.
- Les médias non publiés ou archivés ne sont pas accessibles par les routes publiques.
- Le site public affiche une galerie responsive de miniatures ; un clic ouvre l'image ou le lecteur vidéo du navigateur.
- Les permissions médias sont ajoutées de manière additive aux rôles Communication (gestion) et Secrétariat (consultation).

### Patrimoine et inventaire
- Nouveau registre `InventoryItem` : numéro d'inventaire, désignation, catégorie, quantité, état, localisation, province, responsable de garde, date d'acquisition et observations.
- Historique `InventoryMovement` : affectation, transfert, réparation, retour, contrôle d'inventaire et sortie du service.
- Les changements de localisation et de quantité sont consignés. Les sorties ne peuvent pas dépasser la quantité inventoriée.
- Archivage non destructif : le bien et son historique restent conservés.
- Le rôle Intendance reçoit les permissions du module Inventaire uniquement. Le module ne contient aucun champ de trésorerie, de recette, de dépense ou de paiement.
- Le verrou d'accès financier du compte Intendance demeure appliqué indépendamment des permissions individuelles et des autres rôles.

### Validation automatisée
Sur le commit `d1fe3eb2c6d42c96866953c1272e0c5b6de16b89`, GitHub Actions confirme **48 tests réussis**.

## 9. Travaux restant à réaliser avant mise en production

- Ajouter les périmètres géographiques et organisationnels (national, province, fédération, structure) et appliquer les filtres à chaque consultation et modification de fiche.
- Créer les espaces métier plus complets pour la Présidence nationale et le Secrétariat permanent, au-delà des rôles et permissions déjà initialisés.
- Effectuer une revue de sécurité et des essais de migration sur une copie représentative de PostgreSQL.
- Réaliser une revue visuelle sur téléphone et ordinateur, puis fusionner et vérifier le déploiement Railway seulement après validation.
