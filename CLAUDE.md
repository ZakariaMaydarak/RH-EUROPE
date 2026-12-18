# Application RHEUROPE — Portail Apps Adagio

Ce dépôt = **une seule application** du Portail Apps Adagio (portail Flask sur Azure
App Service, connexion Microsoft Entra ID par Easy Auth). Lire aussi `README.md`.

## Architecture (à respecter)

- `front/` : SPA React + Vite. `vite.config.js` garde **`base: '/RHEUROPE/'`** ; les appels
  API se construisent avec `import.meta.env.BASE_URL + 'api/…'` (jamais d'URL en dur).
- `serveur/RHEUROPE/` : partie serveur, **tout** le code serveur de l'app est ici.
  - `routes.py` expose `bp` (Blueprint Flask) et `APP_METADATA` (`name`, `description`,
    `icon`, `category` existante, `version`, `required_role` = `App.RHEUROPE`,
    `role_schema` optionnel). Le portail le monte sur `/RHEUROPE/`.
  - Les routes d'API sont sous `/RHEUROPE/api/…` et répondent en JSON.
  - Modules internes : `from . import mon_module` (imports relatifs).
  - Du portail, on n'utilise QUE : `shared.auth.get_authenticated_user`,
    `shared.role_store` (rôles internes + `DATA_DIR`). Rien d'autre du portail,
    jamais le code d'une autre application.
  - **Données persistantes** : sous `os.path.join(role_store.DATA_DIR, "RHEUROPE")`
    (= /home/data/portail/RHEUROPE en prod). JAMAIS dans `serveur/RHEUROPE/` : ce dossier
    est remplacé à chaque déploiement. Écritures atomiques (fichier .tmp puis os.replace).
  - Dépendances Python absentes du portail : `serveur/RHEUROPE/requirements.txt`
    (installées à part au déploiement). Pas de bibliothèque déjà fournie par le portail.
  - Tâches de fond / planifiées : jamais au chargement si
    `PORTAIL_VALIDATION_DEPLOIEMENT=1` (contrôle à blanc d'un déploiement) ; si une
    tâche ne doit pas être coupée, `deploiement_occupe()` renvoie un message.
  - Secrets (clés d'API, mots de passe) : JAMAIS dans Git ni dans le front. Ils se
    demandent à l'administrateur du portail (paramètres de l'App Service) et se
    lisent par `os.environ`.
- Interface en **français**, couleurs de la charte Adagio (magenta `#FF0050`).

## HR EUROPE — fonctionnement (v1.2.0, déc. 2026)

Référentiel unique des collaborateurs des hôtels Adagio en Europe (Employee Master Data).

- **Rôles internes** (`role_schema`, champ de périmètre `sites`) : `admin` (Europe entière,
  référentiels, paramètres, utilisateurs, exports, qualité), `dop` (directeur des
  opérations : tous les établissements qui lui sont rattachés, un ou plusieurs), `gm`
  (directeur d'hôtel : SON établissement, exactement un, contrôlé à l'enregistrement),
  `aucun`. DOP et GM ont les mêmes actions sur leur périmètre (fiches, sorties,
  réactivations, historique) ; exports et administration restent à l'admin
  (`routes.PROFILS`, `PROFILS_TERRAIN`). 1re connexion (`routes.regle_defaut`) : App.Admin → admin ; `hXXXX@…` → gm sur
  HXXXX ; sinon aucun. Gérés aussi dans l'app (page Utilisateurs, via `shared.role_store`).
  Dev local : `RHEUROPE_DEV_ROLE` / `RHEUROPE_DEV_SITES` simulent un profil.
- **Modules** (`serveur/RHEUROPE/`) : `store.py` (JSON atomiques + historique JSON Lines),
  `referentiels.py` (listes par défaut, contrôle des listes), `validation.py` (contrôles
  bloquants + alertes), `service.py` (règles métier, historique),
  `indicateurs.py` (tableau de bord, qualité), `export.py` (Excel / CSV standardisés),
  `routes.py` (API, droits, planificateur). `validation`, `service`, `indicateurs`,
  `export` ne dépendent ni de Flask ni du portail.
- **Données** (DATA_DIR/RHEUROPE) : `collaborateurs.json`, `referentiels.json`,
  `parametres.json`, `automatisation.json`, `historique.jsonl` (audit : qui, quand, quoi,
  avant → après).
- **Contrôles bloquants** : complétude (date de fin seulement si le type de contrat
  l'exige ; manager facultatif pour un poste `sans_manager`), unicité Europe du matricule
  et de l'e-mail, format + domaine (`parametres.domaines_email`, sous-domaines acceptés)
  + adresse nominative, valeurs des référentiels actives, périmètre du GM, cohérence des
  dates (âge 14-80 ans au début, fin ≥ début, naissance non future), manager actif sans
  boucle. **Doublon potentiel** (nom + prénom + date de naissance, sans accents) : 409 tant
  que `confirmer_doublon` n'est pas envoyé.
- **Statut** : désactivation manuelle par une fenêtre qui exige la **date de fin de
  contrat** (+ motif) : elle remplace la date de fin de la fiche ; date future = sortie
  programmée, réactivation (nouvelle date de fin ≥ aujourd'hui
  ou aucune), désactivation automatique quotidienne (APScheduler, 01:05 Europe/Paris,
  `RHEUROPE_AUTOMATISATION_HEURE/MINUTE`, `RHEUROPE_AUTOMATISATION=0` pour couper,
  rattrapage 45 s après le démarrage) quand date de fin < aujourd'hui. **Pas d'effacement définitif** dans l'application
  (retiré en v1.2.0 : la désactivation conserve l'historique).
- **Matricule** : saisi (premier champ de la fiche), unique en Europe ; plus de génération
  automatique (retirée en v1.2.0). Fiche de création : établissement prérempli avec celui
  du GM connecté (ou l'unique site du profil), modifiable dans son périmètre.
- **Exports** (admin) : `GET /api/export?format=xlsx|csv&pays=&etablissement=&service=&type_contrat=&statut=`
  (listes séparées par des virgules), 27 colonnes fixes (`export.COLONNES`), tracés.
- Tests : `python serveur/RHEUROPE/tests/test_rheurope.py` (portail simulé, aussi en CI).

### Synchronisation des outils (v1.3.0)

HR EUROPE est la source de vérité : les fiches alimentent les outils Adagio.
- **Moteur** : `serveur/RHEUROPE/synchro.py` (générique) ; un module par outil
  (`connecteur_360.py`, `connecteur_expensya.py`) exposant `NOM`, `configuration()`,
  `est_configure()`, `client()`, `reference_manager()`, `traiter()` ; outils communs dans
  `synchro_base.py`. Déclarer un outil = l'ajouter à `synchro.OUTILS`. Chaque création / modification / sortie /
  réactivation (routes + désactivation automatique) appelle `SY.signaler` ; un cycle
  (APScheduler toutes les `RHEUROPE_SYNCHRO_MINUTES`, déf. 5, + contrôle complet à 02:30)
  envoie les fiches « à traiter ». Fiche incomplète ou en erreur de validation = jamais
  envoyée (statut `incomplet`, champs listés). Empreinte des données envoyées : aucun appel
  si rien n'a changé. Erreur = réessayée au cycle suivant. Un seul cycle à la fois
  (`deploiement_occupe()` refuse un rechargement pendant un cycle).
- **Modes par outil** (page Synchronisations, admin) : `desactive`, `simulation` (défaut :
  plan d'appels affiché, rien n'est envoyé), `pilote` (seuls les matricules listés), `actif`.
  Changer de mode réexamine toutes les fiches.
- **360Learning** (`connecteur_360.py`, API v2 publique) : OAuth client credentials,
  recherche par e-mail (`mail[eq]`) avant création pour relier un compte existant, création
  (groupe `RHEUROPE_360_GROUP_ID`, rôle learner, invitation optionnelle), PATCH, manager
  (lien vers l'identifiant 360 du manager, managers traités en premier), sortie = DELETE
  (suppression réversible), retour = recréation + activation. Données envoyées : e-mail,
  prénom, nom, poste et établissement (libellés français), langue selon le pays.
  App Settings : `RHEUROPE_360_CLIENT_ID`, `RHEUROPE_360_CLIENT_SECRET`,
  `RHEUROPE_360_GROUP_ID`, `RHEUROPE_360_BASE_URL` (déf. `https://app.360learning.com`).
- **Expensya (Medius)** (`connecteur_expensya.py`, API « Expensya Management » du portail
  https://developer.expensya.com/, accès avec compte) : hôte `https://api-front.expensya.com/Manage`,
  en-têtes `Ocp-Apim-Subscription-Key` (abonnement au produit « Expensya Management APIs »,
  500 appels/min) + `Expensya-Token` (jeton administrateur, **valable 180 jours** : à
  renouveler). Recherche `GET /api/v2/users?mail=`, création `POST /api/v2/user`
  (UserType Employee = 1, UserRole 0, `ShouldValidateUser` = pas d'invitation), mise à jour
  `PATCH /api/user/{id}` (champs absents inchangés), sortie / retour
  `PUT /api/v2/users/state` (Deactivate = 4, Activate = 3). Valideur = `ReviewerMail` =
  e-mail du manager s'il a déjà un compte Expensya actif. Envoyés : nom, prénom, e-mail,
  matricule (`PayId`), poste (`JobTitle`), langue, pays, devise. Une réponse avec
  `ResultCode` ≠ 0 est une erreur. App Settings : `RHEUROPE_EXPENSYA_SUBSCRIPTION_KEY`,
  `RHEUROPE_EXPENSYA_TOKEN`, `RHEUROPE_EXPENSYA_BASE_URL`.
- **Annuaire Adagio** (`connecteur_entra.py`, Microsoft Graph v1.0, tenant 100 % cloud).
  Choix Adagio (18/12/2026) : tous les actifs ; compte **invité B2B** identifié par l'adresse
  `@accor.com` (accor.com n'est pas un domaine du tenant) ; **aucun e-mail d'invitation**
  (`sendInvitationMessage=false`) ; ajout à un **groupe commun** ; au départ compte
  **désactivé** (`accountEnabled=false`) **et retiré du groupe**, réactivé et remis au retour.
  Profil tenu à jour : nom affiché, prénom, nom, poste, service, établissement
  (`officeLocation`), matricule (`employeeId`, si ≤ 16 caractères), société « Adagio », pays,
  `usageLocation`, manager (`manager/$ref`, s'il a un compte). Recherche d'un compte existant
  par `mail eq` avant invitation. Inscription d'application dédiée, autorisations Graph de
  type Application : `User.Invite.All`, `User.ReadWrite.All`, `GroupMember.ReadWrite.All`
  (consentement administrateur). App Settings : `RHEUROPE_ENTRA_TENANT_ID`,
  `RHEUROPE_ENTRA_CLIENT_ID`, `RHEUROPE_ENTRA_CLIENT_SECRET` (**date d'expiration à suivre**),
  `RHEUROPE_ENTRA_GROUP_ID`. Test de connexion = lecture du groupe.
- Données : `synchro_config.json`, `synchro_etat.json` (par fiche et par outil : statut,
  identifiant externe, plan, erreur), `synchro_cycles.json` (50 derniers passages) ; chaque
  envoi réel est tracé dans l'historique (action `synchronisation`).
- Tests : faux clients 360, Expensya et Graph dans `tests/test_rheurope.py` (`TestSynchro`,
  `TestSynchroExpensya`, `TestSynchroEntra`) ; `SY.cycle(store, clients={code: faux})`.

### Langue (v1.1.0)

- 5 langues : fr (référence), en, de, es, it. Sélecteur dans la barre du haut (toutes les
  pages, y compris « aucun droit » et chargement), pour tous les profils. Choix gardé dans
  le navigateur (`localStorage` `rheurope.langue`) ET côté serveur
  (`DATA_DIR/RHEUROPE/preferences.json`, `PUT /api/me/langue`) : il suit l'utilisateur
  d'un poste à l'autre. 1re visite : langue du navigateur si disponible, sinon français.
- **Front** : `front/src/i18n.js` (contexte `useT()` : `t`, `tn` pour les pluriels, `ref` /
  `nomRef` pour les libellés de référentiels, `date`, `dateHeure`, `nombre` selon la langue)
  + `front/src/traductions.js` (clé = texte français, valeur = [en, de, es, it]). Tout texte
  visible passe par `t('…')` ; une traduction absente affiche le français.
- **Serveur** : `serveur/RHEUROPE/i18n.py` (`_()` + `CATALOGUE`, même principe). Langue de la
  requête = en-tête `X-Langue` (ou `?langue=`), sinon préférence enregistrée, sinon fr.
  Messages d'erreur, contrôles, indicateurs et qualité sont traduits.
- **Référentiels** : chaque élément a `traductions` {en, de, es, it} (valeurs par défaut dans
  `referentiels.TRADUCTIONS_DEFAUT`, modifiables page Référentiels ; `{}` = vidées
  volontairement). `R.libelle(..., base=True)` = libellé français de référence.
- **Restent en français** (données de référence pour les systèmes internes) : historique
  enregistré (valeurs avant / après), exports Excel / CSV, noms d'établissements.
- Ajout d'un texte : l'écrire en français dans `t('…')` / `_("…")` puis ajouter sa ligne dans
  `traductions.js` / `i18n.CATALOGUE`. Contrôle du front : `python outils/verifier-traductions.py`
  (textes sans traduction et traductions inutilisées ; code 1 s'il en manque).

## Ce qu'on ne fait JAMAIS depuis ce dépôt

- Modifier le dépôt `portail-apps` (le portail), ses fichiers `shared/`, ses
  templates ou une autre application. Un besoin côté portail (nouvelle fonction
  partagée, rôle, paramètre Azure) se **demande** à l'administrateur du portail.
- Déployer par Kudu / ZipDeploy (réservé au portail lui-même).
- Pousser directement sur `main`.

## Flux Git

`feature/<sujet>` (depuis `dev`) → PR vers `dev` → PR `dev` → `main`. Messages de
commit en français. Seul `main` se déploie.

## Tester

- Local : `.\outils\lancer-en-local.ps1` (portail local + cette app, rôle App.Admin simulé ;
  `-Roles App.RHEUROPE` pour tester comme un utilisateur). Front à chaud : `npm run dev`
  dans `front/` en plus.
- Vérifier le parcours dans le navigateur avant toute PR.
- **Proxy d'entreprise (Netskope)** : en local, les appels vers les API externes (Graph,
  360Learning, Expensya) échouent en `CERTIFICATE_VERIFY_FAILED … self-signed certificate`
  car Netskope remplace les certificats. Ne JAMAIS désactiver la vérification : pointer
  `$env:REQUESTS_CA_BUNDLE` vers un fichier PEM = autorités de `certifi` + racine Netskope
  (`CN=caadmin.netskope.com`) + intermédiaire (`CN=ca.groupepvcp.eu.goskope.com`), exportées
  du magasin Windows (fichier hors dépôt, ex. `%USERPROFILE%\.certificats\ca-entreprise.pem`).
  Inutile en production (App Service, pas de proxy).

## Déployer

1. `main` à jour et propre : `git checkout main ; git pull`.
2. `.\deploiement\construire.ps1` → `deploiement\sortie\RHEUROPE.zip`.
3. Portail → **Déploiements** → carte RHEUROPE → Nouveau ZIP → Déployer → attendre
   « Terminé » → tester `/RHEUROPE/`. En cas de problème : *Revenir à cette version*.
