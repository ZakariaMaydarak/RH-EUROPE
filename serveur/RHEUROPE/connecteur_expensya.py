"""
Client de l'API Expensya « Management » (portail développeur Expensya / Medius :
https://developer.expensya.com/, API « Expensya Management », lue le 18/12/2026).

- Hôte : https://api-front.expensya.com/Manage
- En-têtes obligatoires :
    Ocp-Apim-Subscription-Key : clé d'abonnement au produit « Expensya Management APIs »
                                (portail développeur ; 500 appels / minute) ;
    Expensya-Token            : jeton d'un administrateur Expensya (valable 180 jours).
- Utilisateurs :
    GET   /api/v2/users?mail=…                     recherche (réponse { List: [...] }) ;
    POST  /api/v2/user                             invitation (création) → { Id, ResultCode, Message } ;
    PATCH /api/user/{id}?shouldUpdateValidators=…  mise à jour partielle (champs absents inchangés) ;
    PUT   /api/v2/users/state                      [{UserId, Operation}] : Activate = 3, Deactivate = 4.
  Création : LastName, FirstName, Mail, Language, UserType (Employee = 1), UserRole obligatoires.
  Valideurs : ReviewerMail = 1er valideur (ici le manager), ManagerMail = 2e valideur (non utilisé).

Identifiants (App Settings, jamais dans Git ni dans le front) :
  RHEUROPE_EXPENSYA_SUBSCRIPTION_KEY, RHEUROPE_EXPENSYA_TOKEN,
  RHEUROPE_EXPENSYA_BASE_URL (défaut https://api-front.expensya.com/Manage).
"""

import os
import time

from . import referentiels as R
from .synchro_base import DEVISE_PAR_PAYS, LANGUE_PAR_PAYS, deja_a_jour, empreinte, resultat

NOM = "Expensya (Medius)"
BASE_DEFAUT = "https://api-front.expensya.com/Manage"
VARIABLES = ["RHEUROPE_EXPENSYA_SUBSCRIPTION_KEY", "RHEUROPE_EXPENSYA_TOKEN"]
DELAI = 20
EMPLOYE = 1                  # UserType : Employee
ACTIVER, DESACTIVER = 3, 4   # Operation de PUT /api/v2/users/state


class ErreurExpensya(Exception):
    def __init__(self, message, statut=None):
        super().__init__(message)
        self.statut = statut


def configuration():
    return {"variables": [{"nom": v, "present": bool(os.environ.get(v))} for v in VARIABLES],
            "base_url": os.environ.get("RHEUROPE_EXPENSYA_BASE_URL") or BASE_DEFAUT}


def est_configure():
    return all(os.environ.get(v) for v in VARIABLES)


def client():
    return ClientExpensya()


class ClientExpensya:
    def __init__(self, session=None):
        import requests
        self.session = session or requests.Session()
        self.base = (os.environ.get("RHEUROPE_EXPENSYA_BASE_URL") or BASE_DEFAUT).rstrip("/")

    def _appel(self, methode, chemin, json=None, params=None):
        for essai in range(3):
            r = self.session.request(methode, self.base + chemin, json=json, params=params, timeout=DELAI, headers={
                "Ocp-Apim-Subscription-Key": os.environ.get("RHEUROPE_EXPENSYA_SUBSCRIPTION_KEY", ""),
                "Expensya-Token": os.environ.get("RHEUROPE_EXPENSYA_TOKEN", ""),
                "Accept": "application/json"})
            if r.status_code == 429 and essai < 2:
                time.sleep(min(int(r.headers.get("Retry-After") or 2), 10))
                continue
            corps = None
            try:
                corps = r.json() if r.content else None
            except ValueError:
                pass
            if r.status_code >= 400:
                message = corps.get("Message") if isinstance(corps, dict) else None
                raise ErreurExpensya(f"Expensya : {methode} {chemin.split('?')[0]} → HTTP {r.status_code}"
                                     + (f" ({message})" if message else ""), r.status_code)
            # Les réponses portent un ResultCode : 0 = succès.
            if isinstance(corps, dict) and corps.get("ResultCode") not in (None, 0):
                raise ErreurExpensya(f"Expensya : {corps.get('Message') or 'refus'} (code {corps.get('ResultCode')})")
            return corps
        raise ErreurExpensya("Expensya : trop de tentatives.", 429)

    def tester(self):
        self._appel("GET", "/api/v2/users", params={"pageSize": 1})
        return True

    def chercher_par_mail(self, mail):
        res = self._appel("GET", "/api/v2/users", params={"mail": mail, "pageSize": 5}) or {}
        for u in res.get("List") or []:
            if (u.get("Mail") or "").lower() == mail.lower():
                return u
        return None

    def creer(self, donnees):
        res = self._appel("POST", "/api/v2/user", json=donnees) or {}
        if not res.get("Id"):
            raise ErreurExpensya("Réponse Expensya sans identifiant d'utilisateur.")
        return res["Id"]

    def modifier(self, uid, donnees):
        self._appel("PATCH", f"/api/user/{uid}", json=donnees,
                    params={"shouldUpdateValidators": "true" if "ReviewerMail" in donnees else "false"})

    def changer_etat(self, uid, operation):
        self._appel("PUT", "/api/v2/users/state", json=[{"UserId": uid, "Operation": operation}])


# --------------------------------------------------------------------------- #
# Synchronisation d'une fiche
# --------------------------------------------------------------------------- #
def reference_manager(etat_manager, manager=None):
    """Valideur : l'e-mail du manager, seulement s'il a déjà un compte Expensya actif."""
    e = etat_manager or {}
    if manager and e.get("id_externe") and not e.get("supprime") and manager.get("statut") == "actif":
        return manager.get("email")
    return None


def corps(fiche, idx, valideur):
    etab = idx["etablissements"].get(fiche.get("etablissement")) or {}
    pays = etab.get("pays") or ""
    donnees = {
        "LastName": fiche["nom"], "FirstName": fiche["prenom"], "Mail": fiche["email"],
        "PayId": fiche.get("matricule") or None,
        "Language": LANGUE_PAR_PAYS.get(pays, "en").upper(),
        "LocalCountry": pays or None, "LocalCurrency": DEVISE_PAR_PAYS.get(pays, "EUR"),
        "JobTitle": R.libelle(idx, "postes", fiche.get("poste"), base=True),
    }
    if valideur:
        donnees["ReviewerMail"] = valideur
    return donnees


def traiter(cli, fiche, e, valideur, idx, simulation, invitation):
    donnees = corps(fiche, idx, valideur)
    actif = fiche.get("statut") == "actif"
    emp = empreinte(donnees, actif)
    if deja_a_jour(e, emp):
        return {**e, "a_traiter": False}, []
    uid, actions = e.get("id_externe"), []

    if not actif:
        if uid and not e.get("supprime"):
            actions.append({"action": "suppression", "detail": f"PUT /api/v2/users/state (désactivation de {uid})"})
            if not simulation:
                cli.changer_etat(uid, DESACTIVER)
        nouveau = {"supprime": bool(uid)}
    else:
        if not uid and not simulation:
            trouve = cli.chercher_par_mail(donnees["Mail"])
            if trouve and trouve.get("Id"):
                uid = trouve["Id"]
                actions.append({"action": "liaison", "detail": f"compte existant {uid} (même e-mail)"})
        if uid and e.get("supprime"):
            actions.append({"action": "restauration", "detail": f"PUT /api/v2/users/state (activation de {uid})"})
            if not simulation:
                cli.changer_etat(uid, ACTIVER)
        if not uid:
            creation = {**donnees, "UserType": EMPLOYE, "UserRole": 0,
                        # Sans e-mail d'invitation : compte validé directement (connexion par SSO).
                        "ShouldValidateUser": not invitation}
            actions.append({"action": "creation", "detail": "POST /api/v2/user", "donnees": creation})
            if not simulation:
                uid = cli.creer(creation)
        else:
            actions.append({"action": "mise_a_jour", "detail": f"PATCH /api/user/{uid}", "donnees": donnees})
            if not simulation:
                cli.modifier(uid, donnees)
        nouveau = {"supprime": False}
    return resultat(e, actions, simulation, nouveau, uid, emp)
