"""
Annuaire Adagio (Microsoft Entra ID, 100 % cloud) via Microsoft Graph v1.0.

Choix Adagio (18/12/2026) : chaque collaborateur actif devient un compte INVITÉ (B2B)
identifié par son adresse @accor.com (le domaine accor.com n'appartient pas au tenant),
SANS e-mail d'invitation ; il est placé dans un groupe commun ; à son départ le compte est
désactivé et retiré du groupe (réactivé et remis dans le groupe à son retour).

Appels Graph (application, client credentials) :
  - jeton   : POST https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token
              (scope https://graph.microsoft.com/.default) ;
  - recherche : GET /users?$filter=mail eq '…' ;
  - invitation : POST /invitations (sendInvitationMessage = false) ;
  - profil  : PATCH /users/{id} (noms, poste, service, établissement, matricule,
              société, pays, accountEnabled) ;
  - manager : PUT|DELETE /users/{id}/manager/$ref ;
  - groupe  : POST /groups/{g}/members/$ref, DELETE /groups/{g}/members/{id}/$ref.
Autorisations (type Application, consentement administrateur) : User.Invite.All,
User.ReadWrite.All, GroupMember.ReadWrite.All.

Identifiants (App Settings, jamais dans Git ni dans le front) :
  RHEUROPE_ENTRA_TENANT_ID, RHEUROPE_ENTRA_CLIENT_ID, RHEUROPE_ENTRA_CLIENT_SECRET,
  RHEUROPE_ENTRA_GROUP_ID.
"""

import os
import time

from . import referentiels as R
from .synchro_base import deja_a_jour, empreinte, resultat

NOM = "Annuaire Adagio (Entra ID)"
GRAPH = "https://graph.microsoft.com/v1.0"
VARIABLES = ["RHEUROPE_ENTRA_TENANT_ID", "RHEUROPE_ENTRA_CLIENT_ID", "RHEUROPE_ENTRA_CLIENT_SECRET",
             "RHEUROPE_ENTRA_GROUP_ID"]
REDIRECTION = "https://myapplications.microsoft.com"
SOCIETE = "Adagio"
INVITATION_POSSIBLE = False   # choix Adagio : jamais d'e-mail d'invitation Microsoft
DELAI = 20


class ErreurGraph(Exception):
    def __init__(self, message, statut=None, code=None):
        super().__init__(message)
        self.statut, self.code = statut, code


def configuration():
    return {"variables": [{"nom": v, "present": bool(os.environ.get(v))} for v in VARIABLES], "base_url": GRAPH}


def est_configure():
    return all(os.environ.get(v) for v in VARIABLES)


def client():
    return ClientGraph()


class ClientGraph:
    def __init__(self, session=None):
        import requests
        self.session = session or requests.Session()
        self.tenant = os.environ.get("RHEUROPE_ENTRA_TENANT_ID", "")
        self.groupe = os.environ.get("RHEUROPE_ENTRA_GROUP_ID", "")
        self._jeton, self._expire = None, 0

    def _jeton_valide(self, forcer=False):
        if self._jeton and not forcer and time.time() < self._expire - 120:
            return self._jeton
        r = self.session.post(f"https://login.microsoftonline.com/{self.tenant}/oauth2/v2.0/token", timeout=DELAI, data={
            "grant_type": "client_credentials", "scope": "https://graph.microsoft.com/.default",
            "client_id": os.environ.get("RHEUROPE_ENTRA_CLIENT_ID", ""),
            "client_secret": os.environ.get("RHEUROPE_ENTRA_CLIENT_SECRET", "")})
        if r.status_code != 200:
            code = None
            try:
                code = r.json().get("error")
            except ValueError:
                pass
            raise ErreurGraph(f"Authentification Entra refusée (HTTP {r.status_code}"
                              + (f", {code}" if code else "") + ").", r.status_code, code)
        corps = r.json()
        self._jeton, self._expire = corps["access_token"], time.time() + int(corps.get("expires_in") or 3600)
        return self._jeton

    def _appel(self, methode, chemin, json=None, params=None, absent_ok=False):
        renouveler = False
        for essai in range(4):
            r = self.session.request(methode, GRAPH + chemin, json=json, params=params, timeout=DELAI, headers={
                "Authorization": "Bearer " + self._jeton_valide(forcer=renouveler), "Accept": "application/json"})
            renouveler = False
            if r.status_code == 401 and essai == 0:
                renouveler = True
                continue
            if r.status_code in (429, 503) and essai < 3:
                time.sleep(min(int(r.headers.get("Retry-After") or 2), 10))
                continue
            if r.status_code == 404 and absent_ok:
                return None
            if r.status_code >= 400:
                code = message = None
                try:
                    err = r.json().get("error") or {}
                    code, message = err.get("code"), err.get("message")
                except ValueError:
                    pass
                raise ErreurGraph(f"Entra : {methode} {chemin.split('?')[0]} → HTTP {r.status_code}"
                                  + (f" ({code} : {message[:150]})" if code else ""), r.status_code, code)
            return r.json() if r.content else None
        raise ErreurGraph("Entra : trop de tentatives.", 429)

    def tester(self):
        self._appel("GET", f"/groups/{self.groupe}", params={"$select": "id,displayName"})
        return True

    def chercher_par_mail(self, mail):
        res = self._appel("GET", "/users", params={"$filter": f"mail eq '{mail.replace(chr(39), chr(39) * 2)}'",
                                                   "$select": "id,mail,userType,accountEnabled"}) or {}
        return (res.get("value") or [None])[0]

    def inviter(self, mail, nom_affiche):
        res = self._appel("POST", "/invitations", json={
            "invitedUserEmailAddress": mail, "invitedUserDisplayName": nom_affiche,
            "inviteRedirectUrl": REDIRECTION, "sendInvitationMessage": False, "invitedUserType": "Guest"}) or {}
        uid = (res.get("invitedUser") or {}).get("id")
        if not uid:
            raise ErreurGraph("Réponse Entra sans identifiant d'utilisateur invité.")
        return uid

    def modifier(self, uid, profil):
        # Juste après une invitation, le compte peut mettre quelques secondes à être visible.
        for essai in range(4):
            try:
                return self._appel("PATCH", f"/users/{uid}", json=profil)
            except ErreurGraph as e:
                if e.statut != 404 or essai == 3:
                    raise
                time.sleep(2 * (essai + 1))

    def definir_manager(self, uid, manager):
        self._appel("PUT", f"/users/{uid}/manager/$ref", json={"@odata.id": f"{GRAPH}/users/{manager}"})

    def retirer_manager(self, uid):
        self._appel("DELETE", f"/users/{uid}/manager/$ref", absent_ok=True)

    def ajouter_au_groupe(self, uid):
        try:
            self._appel("POST", f"/groups/{self.groupe}/members/$ref",
                        json={"@odata.id": f"{GRAPH}/directoryObjects/{uid}"})
        except ErreurGraph as e:
            if not (e.statut == 400 and "already exist" in str(e)):   # déjà membre : rien à faire
                raise

    def retirer_du_groupe(self, uid):
        self._appel("DELETE", f"/groups/{self.groupe}/members/{uid}/$ref", absent_ok=True)


# --------------------------------------------------------------------------- #
# Synchronisation d'une fiche
# --------------------------------------------------------------------------- #
def reference_manager(etat_manager, manager=None):
    """Lien vers le manager : son identifiant Entra, s'il a un compte actif."""
    e = etat_manager or {}
    return e.get("id_externe") if e.get("id_externe") and not e.get("supprime") else None


def profil(fiche, idx):
    etab = idx["etablissements"].get(fiche.get("etablissement")) or {}
    pays = etab.get("pays") or ""
    p = {
        "displayName": f"{fiche['prenom']} {fiche['nom']}", "givenName": fiche["prenom"], "surname": fiche["nom"],
        "jobTitle": R.libelle(idx, "postes", fiche.get("poste"), base=True),
        "department": R.libelle(idx, "services", fiche.get("service"), base=True),
        "officeLocation": etab.get("libelle") or fiche.get("etablissement"),
        "companyName": SOCIETE,
        "country": R.libelle(idx, "pays", pays, base=True) if pays else None,
        "usageLocation": pays or None,
    }
    matricule = fiche.get("matricule") or ""
    if 0 < len(matricule) <= 16:            # employeeId : 16 caractères maximum dans Entra
        p["employeeId"] = matricule
    return p


def traiter(cli, fiche, e, manager_ext, idx, simulation, invitation):
    donnees = profil(fiche, idx)
    actif = fiche.get("statut") == "actif"
    emp = empreinte(donnees, actif, manager_ext)
    if deja_a_jour(e, emp):
        return {**e, "a_traiter": False}, []
    uid, actions = e.get("id_externe"), []

    if not actif:
        if uid and not e.get("supprime"):
            actions.append({"action": "suppression", "detail": f"PATCH /users/{uid} (accountEnabled = false)"})
            actions.append({"action": "groupe_retire", "detail": f"DELETE /groups/…/members/{uid}"})
            if not simulation:
                cli.modifier(uid, {"accountEnabled": False})
                cli.retirer_du_groupe(uid)
        nouveau = {"supprime": bool(uid), "groupe": False}
    else:
        if not uid and not simulation:
            trouve = cli.chercher_par_mail(fiche["email"])
            if trouve and trouve.get("id"):
                uid = trouve["id"]
                actions.append({"action": "liaison", "detail": f"compte existant {uid} (même e-mail)"})
        if not uid:
            actions.append({"action": "creation", "detail": "POST /invitations (sans e-mail d'invitation)",
                            "donnees": {"invitedUserEmailAddress": fiche["email"]}})
            if not simulation:
                uid = cli.inviter(fiche["email"], donnees["displayName"])
        elif e.get("supprime"):
            actions.append({"action": "restauration", "detail": f"PATCH /users/{uid} (accountEnabled = true)"})
        actions.append({"action": "mise_a_jour", "detail": f"PATCH /users/{uid or '(nouveau)'}",
                        "donnees": {**donnees, "accountEnabled": True}})
        if not simulation:
            cli.modifier(uid, {**{k: v for k, v in donnees.items() if v is not None}, "accountEnabled": True})
        if not e.get("groupe") or e.get("supprime"):
            actions.append({"action": "groupe_ajoute", "detail": "POST /groups/…/members/$ref"})
            if not simulation:
                cli.ajouter_au_groupe(uid)
        if manager_ext != e.get("manager_ext"):
            if manager_ext:
                actions.append({"action": "manager_ajoute", "detail": manager_ext})
                if not simulation:
                    cli.definir_manager(uid, manager_ext)
            elif e.get("manager_ext"):
                actions.append({"action": "manager_retire", "detail": e.get("manager_ext")})
                if not simulation:
                    cli.retirer_manager(uid)
        nouveau = {"supprime": False, "groupe": True, "manager_ext": manager_ext}
    return resultat(e, actions, simulation, nouveau, uid, emp)
