"""
Client de l'API 360Learning v2 (documentation publique : https://360learning.readme.io/).

- Jeton : OAuth2 « client credentials », POST {base}/api/v2/oauth2/token, valable 1 h.
- En-têtes : authorization: Bearer <jeton>, 360-api-version: v2.0.
- Utilisateurs : POST /api/v2/users (création, `membership` obligatoire),
  GET /api/v2/users?mail[eq]=… (recherche), PATCH /api/v2/users/{id} (modification),
  DELETE /api/v2/users/{id} (suppression RÉVERSIBLE : recréer puis activer),
  PUT /api/v2/users/{id}/activate, POST|DELETE /api/v2/users/{id}/managers/{managerId}.
- Limites : 10 écritures / s ; 429 + Retry-After.

Identifiants (App Settings, jamais dans Git ni dans le front) :
  RHEUROPE_360_CLIENT_ID, RHEUROPE_360_CLIENT_SECRET, RHEUROPE_360_GROUP_ID (groupe
  d'appartenance obligatoire à la création), RHEUROPE_360_BASE_URL (défaut : hôte Europe).
"""

import os
import time

from . import referentiels as R
from .synchro_base import LANGUE_PAR_PAYS, deja_a_jour, empreinte, resultat

BASE_DEFAUT = "https://app.360learning.com"
VERSION = "v2.0"
DELAI = 20   # secondes par appel


class Erreur360(Exception):
    def __init__(self, message, statut=None, code=None):
        super().__init__(message)
        self.statut, self.code = statut, code


NOM = "360Learning"
VARIABLES = ["RHEUROPE_360_CLIENT_ID", "RHEUROPE_360_CLIENT_SECRET", "RHEUROPE_360_GROUP_ID"]


def configuration():
    """Ce qui est configuré, SANS jamais renvoyer la valeur d'un secret."""
    return {"variables": [{"nom": v, "present": bool(os.environ.get(v))} for v in VARIABLES],
            "base_url": os.environ.get("RHEUROPE_360_BASE_URL") or BASE_DEFAUT}


def est_configure():
    return all(os.environ.get(v) for v in VARIABLES)


def client():
    return Client360()


class Client360:
    def __init__(self, session=None):
        import requests
        self.session = session or requests.Session()
        self.base = (os.environ.get("RHEUROPE_360_BASE_URL") or BASE_DEFAUT).rstrip("/")
        self.groupe = os.environ.get("RHEUROPE_360_GROUP_ID", "")
        self._jeton, self._expire = None, 0

    # ------------------------------------------------------------- jeton
    def _jeton_valide(self, forcer=False):
        if self._jeton and not forcer and time.time() < self._expire - 120:
            return self._jeton
        r = self.session.post(self.base + "/api/v2/oauth2/token", timeout=DELAI, json={
            "grant_type": "client_credentials",
            "client_id": os.environ.get("RHEUROPE_360_CLIENT_ID", ""),
            "client_secret": os.environ.get("RHEUROPE_360_CLIENT_SECRET", ""),
        })
        if r.status_code != 200:
            raise Erreur360(f"Authentification 360Learning refusée (HTTP {r.status_code}).", r.status_code,
                            _code(r))
        corps = r.json()
        self._jeton = corps.get("access_token")
        self._expire = time.time() + int(corps.get("expires_in") or 3600)
        return self._jeton

    def tester(self):
        self._jeton_valide(forcer=True)
        return True

    # ------------------------------------------------------------- appels
    def _appel(self, methode, chemin, json=None, params=None):
        renouveler = False
        for essai in range(3):
            r = self.session.request(methode, self.base + chemin, json=json, params=params, timeout=DELAI, headers={
                "authorization": "Bearer " + self._jeton_valide(forcer=renouveler),
                "360-api-version": VERSION, "accept": "application/json"})
            _code_dernier = _code(r)
            renouveler = False
            if r.status_code == 401 and _code_dernier == "invalid_token" and essai == 0:
                renouveler = True                          # jeton expiré : on le renouvelle une fois
                continue
            if r.status_code == 429 and essai < 2:
                time.sleep(min(int(r.headers.get("Retry-After") or 1), 10))
                continue
            if r.status_code >= 400:
                raise Erreur360(f"360Learning : {methode} {chemin.split('?')[0]} → HTTP {r.status_code}"
                                + (f" ({_code_dernier})" if _code_dernier else ""), r.status_code, _code_dernier)
            if r.status_code == 204 or not r.content:
                return None
            return r.json()
        raise Erreur360("360Learning : trop de tentatives.", 429, "tooManyRequests")

    # ------------------------------------------------------------- utilisateurs
    def chercher_par_mail(self, mail):
        res = self._appel("GET", "/api/v2/users", params={"mail[eq]": mail})
        return (res or [None])[0] if isinstance(res, list) else None

    def creer(self, corps, invitation=False):
        donnees = {**corps, "membership": {"groupId": self.groupe, "role": "learner"}}
        return self._appel("POST", "/api/v2/users", json=donnees,
                           params={"sendInvitationEmail": "true" if invitation else "false"})

    def modifier(self, uid, corps):
        return self._appel("PATCH", f"/api/v2/users/{uid}", json=corps)

    def supprimer(self, uid):
        try:
            self._appel("DELETE", f"/api/v2/users/{uid}")
        except Erreur360 as e:
            if e.statut != 404:   # déjà absent : rien à faire
                raise

    def activer(self, uid):
        return self._appel("PUT", f"/api/v2/users/{uid}/activate")

    def ajouter_manager(self, uid, manager):
        self._appel("POST", f"/api/v2/users/{uid}/managers/{manager}")

    def retirer_manager(self, uid, manager):
        try:
            self._appel("DELETE", f"/api/v2/users/{uid}/managers/{manager}")
        except Erreur360 as e:
            if e.code not in ("managerNotAssignedToUser", "userNotFound", "managerNotFound"):
                raise


def identifiant(utilisateur):
    return (utilisateur or {}).get("_id") or (utilisateur or {}).get("id")


def _code(reponse):
    try:
        e = reponse.json().get("error")
    except Exception:  # noqa: BLE001
        return None
    return e.get("code") if isinstance(e, dict) else e


# --------------------------------------------------------------------------- #
# Synchronisation d'une fiche
# --------------------------------------------------------------------------- #
def reference_manager(etat_manager, manager=None):
    """Lien vers le manager : son identifiant 360Learning (s'il y a déjà un compte)."""
    return (etat_manager or {}).get("id_externe")


def corps(fiche, idx):
    etab = idx["etablissements"].get(fiche.get("etablissement")) or {}
    return {
        "mail": fiche["email"], "firstName": fiche["prenom"], "lastName": fiche["nom"],
        "job": R.libelle(idx, "postes", fiche.get("poste"), base=True),
        "organization": etab.get("libelle") or fiche.get("etablissement"),
        "lang": LANGUE_PAR_PAYS.get(etab.get("pays"), "en"),
    }


def _uid(utilisateur):
    uid = identifiant(utilisateur)
    if not uid:
        raise Erreur360("Réponse 360Learning sans identifiant d'utilisateur.")
    return uid


def traiter(cli, fiche, e, manager_ext, idx, simulation, invitation):
    """Renvoie (nouvel état, actions). `e` : état actuel de la fiche pour 360Learning."""
    donnees = corps(fiche, idx)
    actif = fiche.get("statut") == "actif"
    emp = empreinte(donnees, actif, manager_ext)
    if deja_a_jour(e, emp):
        return {**e, "a_traiter": False}, []
    uid, actions = e.get("id_externe"), []

    if not actif:
        if uid and not e.get("supprime"):
            actions.append({"action": "suppression", "detail": f"DELETE /api/v2/users/{uid}"})
            if not simulation:
                cli.supprimer(uid)
        nouveau = {"supprime": bool(uid)}
    else:
        if not uid and not simulation:
            trouve = cli.chercher_par_mail(donnees["mail"])
            if trouve:
                uid = _uid(trouve)
                actions.append({"action": "liaison", "detail": f"compte existant {uid} (même e-mail)"})
        if uid and e.get("supprime"):
            actions.append({"action": "restauration", "detail": "POST /api/v2/users puis PUT …/activate"})
            if not simulation:
                cli.creer(donnees, invitation)
                cli.activer(uid)
        if not uid:
            actions.append({"action": "creation", "detail": "POST /api/v2/users", "donnees": donnees})
            if not simulation:
                uid = _uid(cli.creer(donnees, invitation))
        else:
            actions.append({"action": "mise_a_jour", "detail": f"PATCH /api/v2/users/{uid}", "donnees": donnees})
            if not simulation:
                cli.modifier(uid, donnees)
        ancien_manager = e.get("manager_ext")
        if manager_ext != ancien_manager:
            if ancien_manager:
                actions.append({"action": "manager_retire", "detail": ancien_manager})
                if not simulation:
                    cli.retirer_manager(uid, ancien_manager)
            if manager_ext:
                actions.append({"action": "manager_ajoute", "detail": manager_ext})
                if not simulation:
                    cli.ajouter_manager(uid, manager_ext)
        nouveau = {"supprime": False, "manager_ext": manager_ext}
    return resultat(e, actions, simulation, nouveau, uid, emp)
