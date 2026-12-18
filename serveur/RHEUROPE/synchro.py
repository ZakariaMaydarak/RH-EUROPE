"""
Synchronisation de HR EUROPE (source de vérité) vers les outils Adagio.

Principe
  - Toute création / modification / sortie / réactivation « signale » la fiche : elle
    passe « à traiter » pour chaque outil dont le mode n'est pas « désactivé ».
  - Un cycle (toutes les RHEUROPE_SYNCHRO_MINUTES, défaut 5, + rattrapage complet la
    nuit) envoie les fiches à traiter. Une fiche n'est envoyée que si elle est COMPLÈTE
    et sans erreur ; une empreinte des données envoyées évite les appels inutiles.
  - Sortie dans HR EUROPE → compte supprimé de façon réversible dans l'outil ;
    réactivation → compte restauré.

Garde-fous (par outil, page Synchronisations)
  - désactivé  : rien n'est calculé ni envoyé ;
  - simulation : (défaut) le plan d'appels est calculé et affiché, RIEN n'est envoyé ;
  - pilote     : seuls les matricules listés sont envoyés (test sur un utilisateur) ;
  - actif      : toutes les fiches complètes sont envoyées.

Outils : 360Learning (connecteur_360.py). Expensya (Medius) et l'annuaire Adagio sont
déclarés mais pas encore branchés (documentation API / décision IT en attente).
"""

import hashlib
import json
import os
import threading
from datetime import datetime, timezone

from . import referentiels as R
from . import service as SV
from .i18n import _
from .validation import verifier

FICHIER_CONFIG = "synchro_config.json"
FICHIER_ETAT = "synchro_etat.json"
FICHIER_CYCLES = "synchro_cycles.json"
MODES = ("desactive", "simulation", "pilote", "actif")

OUTILS = {
    "360learning": {"nom": "360Learning", "branche": True},
    "expensya": {"nom": "Expensya (Medius)", "branche": False,
                 "raison": "Documentation de l'API à obtenir auprès de Medius (non publique)."},
    "annuaire": {"nom": "Annuaire Adagio (Entra ID)", "branche": False,
                 "raison": "Méthode à valider avec l'IT (annuaire cloud ou AD synchronisé)."},
}
LANGUE_PAR_PAYS = {"FR": "fr", "BE": "fr", "LU": "fr", "DE": "de", "AT": "de", "CH": "de",
                   "IT": "it", "ES": "es"}

_verrou_cycle = threading.Lock()
_en_cours = {"depuis": None}


def maintenant():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Configuration et état
# --------------------------------------------------------------------------- #
def config(store):
    brut = store.lire(FICHIER_CONFIG, {})
    res = {}
    for code, meta in OUTILS.items():
        c = brut.get(code) or {}
        mode = c.get("mode") if c.get("mode") in MODES else "simulation"
        if not meta["branche"]:
            mode = "desactive"
        res[code] = {"mode": mode, "pilote": [str(m).upper() for m in c.get("pilote") or []],
                     "invitation": bool(c.get("invitation", False))}
    return res


def enregistrer_config(store, code, brut, ident):
    if code not in OUTILS:
        raise SV.ErreurMetier(_("Outil inconnu."), 404)
    if not OUTILS[code]["branche"]:
        raise SV.ErreurMetier(_(OUTILS[code]["raison"]))
    mode = brut.get("mode")
    if mode not in MODES:
        raise SV.ErreurMetier(_("Mode inconnu."))
    pilote = sorted({str(m).strip().upper() for m in brut.get("pilote") or [] if str(m).strip()})
    if mode == "pilote" and not pilote:
        raise SV.ErreurMetier(_("Indiquez au moins un matricule pour le mode pilote."))
    with store.verrou:
        tout = store.lire(FICHIER_CONFIG, {})
        avant = (tout.get(code) or {}).get("mode")
        tout[code] = {"mode": mode, "pilote": pilote, "invitation": bool(brut.get("invitation"))}
        store.ecrire(FICHIER_CONFIG, tout)
    SV.journaliser(store, ident, "synchronisation",
                   detail=f"{OUTILS[code]['nom']} : mode {mode}" + (f" ({', '.join(pilote)})" if mode == "pilote" else ""))
    if avant != mode:      # nouveau mode : toutes les fiches sont réexaminées
        signaler(store, None)
    return config(store)[code]


def etats(store):
    return store.lire(FICHIER_ETAT, {})


def signaler(store, ids):
    """Marque des fiches « à traiter » (ids=None : toutes)."""
    with store.verrou:
        tout = etats(store)
        cibles = ids if ids is not None else [c["id"] for c in SV.collaborateurs(store)]
        for cid in cibles:
            e = tout.setdefault(cid, {})
            for code, meta in OUTILS.items():
                if meta["branche"]:
                    e.setdefault(code, {})["a_traiter"] = True
        store.ecrire(FICHIER_ETAT, tout)


def occupe():
    return _en_cours["depuis"]


# --------------------------------------------------------------------------- #
# Préparation des données envoyées (minimisation RGPD : identité, poste, hôtel)
# --------------------------------------------------------------------------- #
def problemes(fiche, tous, refs, params):
    """Champs bloquants : une fiche incomplète ou erronée n'est jamais envoyée."""
    erreurs, _ = verifier(fiche, collaborateurs=tous, refs=refs, parametres=params,
                          aujourd_hui=SV.aujourd_hui(), perimetre=None, ancien=fiche)
    return sorted(erreurs)


def corps_360(fiche, idx):
    etab = idx["etablissements"].get(fiche.get("etablissement")) or {}
    return {
        "mail": fiche["email"], "firstName": fiche["prenom"], "lastName": fiche["nom"],
        "job": R.libelle(idx, "postes", fiche.get("poste"), base=True),
        "organization": etab.get("libelle") or fiche.get("etablissement"),
        "lang": LANGUE_PAR_PAYS.get(etab.get("pays"), "en"),
    }


def empreinte(*elements):
    return hashlib.sha256(json.dumps(elements, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# 360Learning : une fiche
# --------------------------------------------------------------------------- #
def traiter_360(client, fiche, e, manager_ext, idx, simulation, invitation):
    """Renvoie (nouvel état, actions). `e` : état actuel de la fiche pour l'outil."""
    corps = corps_360(fiche, idx)
    actif = fiche.get("statut") == "actif"
    emp = empreinte(corps, actif, manager_ext)
    if e.get("empreinte") == emp and e.get("statut") == "a_jour":
        return {**e, "a_traiter": False}, []
    uid, actions = e.get("id_externe"), []

    if not actif:
        if uid and not e.get("supprime"):
            actions.append({"action": "suppression", "detail": f"DELETE /api/v2/users/{uid}"})
            if not simulation:
                client.supprimer(uid)
        nouveau = {"supprime": bool(uid)}
    else:
        if not uid and not simulation:
            trouve = client.chercher_par_mail(corps["mail"])
            if trouve:
                uid = _id_360(trouve)
                actions.append({"action": "liaison", "detail": f"compte existant {uid} (même e-mail)"})
        if uid and e.get("supprime"):
            actions.append({"action": "restauration", "detail": "POST /api/v2/users puis PUT …/activate"})
            if not simulation:
                client.creer(corps, invitation)
                client.activer(uid)
        if not uid:
            actions.append({"action": "creation", "detail": "POST /api/v2/users", "donnees": corps})
            if not simulation:
                uid = _id_360(client.creer(corps, invitation))
        else:
            actions.append({"action": "mise_a_jour", "detail": f"PATCH /api/v2/users/{uid}", "donnees": corps})
            if not simulation:
                client.modifier(uid, corps)
        ancien_manager = e.get("manager_ext")
        if manager_ext != ancien_manager:
            if ancien_manager:
                actions.append({"action": "manager_retire", "detail": ancien_manager})
                if not simulation:
                    client.retirer_manager(uid, ancien_manager)
            if manager_ext:
                actions.append({"action": "manager_ajoute", "detail": manager_ext})
                if not simulation:
                    client.ajouter_manager(uid, manager_ext)
        nouveau = {"supprime": False, "manager_ext": manager_ext}

    if simulation:
        return {**e, "a_traiter": False, "statut": "simule", "plan": actions, "le": maintenant()}, actions
    return {**e, **nouveau, "a_traiter": False, "statut": "a_jour", "id_externe": uid, "empreinte": emp,
            "plan": None, "erreur": None, "le": maintenant(), "envoye_le": maintenant()}, actions


def _id_360(utilisateur):
    from .connecteur_360 import identifiant
    uid = identifiant(utilisateur)
    if not uid:
        raise RuntimeError("Réponse 360Learning sans identifiant d'utilisateur.")
    return uid


# --------------------------------------------------------------------------- #
# Cycle
# --------------------------------------------------------------------------- #
def cycle(store, client_360=None, tout=False):
    """Traite les fiches « à traiter » (tout=True : toutes). Un seul cycle à la fois."""
    if not _verrou_cycle.acquire(blocking=False):
        return {"ok": False, "message": "Une synchronisation est déjà en cours."}
    _en_cours["depuis"] = maintenant()
    resume = {"debut": maintenant(), "outils": {}}
    try:
        if tout:
            signaler(store, None)
        conf = config(store)
        tous = SV.collaborateurs(store)
        refs, params = SV.refs(store), SV.parametres(store)
        idx = R.index(refs)
        etat_tout = etats(store)
        code = "360learning"
        c = conf[code]
        compte = {"envoyes": 0, "simules": 0, "incomplets": 0, "hors_pilote": 0, "erreurs": 0, "inchanges": 0}
        if c["mode"] != "desactive":
            from .connecteur_360 import Client360, est_configure
            reel = c["mode"] in ("pilote", "actif")
            if reel and client_360 is None:
                if not est_configure():
                    resume["outils"][code] = {"erreur": "Identifiants 360Learning absents (App Settings)."}
                    return resume
                client_360 = Client360()
            par_id = {f["id"]: f for f in tous}
            # Les managers passent avant leurs équipes (leur identifiant 360Learning sert au lien).
            ordre = sorted(tous, key=lambda f: 0 if any(x.get("manager_id") == f["id"] for x in tous) else 1)
            for f in ordre:
                e = (etat_tout.get(f["id"]) or {}).get(code) or {}
                if not e.get("a_traiter"):
                    continue
                if c["mode"] == "pilote" and (f.get("matricule") or "").upper() not in c["pilote"]:
                    nouvel = {**e, "a_traiter": False, "statut": "hors_pilote", "le": maintenant()}
                    compte["hors_pilote"] += 1
                else:
                    bloquants = problemes(f, tous, refs, params) if f.get("statut") == "actif" else []
                    if bloquants:
                        nouvel = {**e, "a_traiter": False, "statut": "incomplet", "manquants": bloquants,
                                  "le": maintenant()}
                        compte["incomplets"] += 1
                    else:
                        manager = par_id.get(f.get("manager_id"))
                        manager_ext = ((etat_tout.get(manager["id"]) or {}).get(code) or {}).get("id_externe") \
                            if manager else None
                        try:
                            nouvel, actions = traiter_360(client_360, f, e, manager_ext, idx,
                                                          simulation=not reel, invitation=c["invitation"])
                            if not actions:
                                compte["inchanges"] += 1
                            elif reel:
                                compte["envoyes"] += 1
                                SV.journaliser(store, {"email": "synchronisation", "nom": "Synchronisation 360Learning"},
                                               "synchronisation", f,
                                               detail="360Learning : " + ", ".join(a["action"] for a in actions))
                            else:
                                compte["simules"] += 1
                        except Exception as exc:  # noqa: BLE001 — une fiche en erreur n'arrête pas le cycle
                            nouvel = {**e, "a_traiter": True, "statut": "erreur", "erreur": str(exc)[:300],
                                      "le": maintenant()}
                            compte["erreurs"] += 1
                with store.verrou:              # écriture fiche par fiche : rien de perdu en cas d'arrêt
                    etat_tout = etats(store)
                    etat_tout.setdefault(f["id"], {})[code] = nouvel
                    store.ecrire(FICHIER_ETAT, etat_tout)
        resume["outils"][code] = {"mode": c["mode"], **compte}
        return resume
    finally:
        resume["fin"] = maintenant()
        with store.verrou:
            cycles = store.lire(FICHIER_CYCLES, [])
            store.ecrire(FICHIER_CYCLES, ([resume] + cycles)[:50])
        _en_cours["depuis"] = None
        _verrou_cycle.release()


# --------------------------------------------------------------------------- #
# Lectures pour l'écran
# --------------------------------------------------------------------------- #
def etat_fiche(store, cid):
    e = etats(store).get(cid) or {}
    conf = config(store)
    return [{"code": code, "nom": meta["nom"], "branche": meta["branche"], "mode": conf[code]["mode"],
             **{k: v for k, v in (e.get(code) or {}).items() if k != "empreinte"}}
            for code, meta in OUTILS.items()]


def tableau(store):
    from .connecteur_360 import configuration
    conf, tout, tous = config(store), etats(store), SV.collaborateurs(store)
    par_id = {c["id"]: c for c in tous}
    outils = []
    for code, meta in OUTILS.items():
        statuts, lignes = {}, []
        for cid, e in tout.items():
            x = e.get(code)
            if not x or cid not in par_id:
                continue
            st = "a_traiter" if x.get("a_traiter") and x.get("statut") not in ("erreur",) else x.get("statut") or "a_traiter"
            statuts[st] = statuts.get(st, 0) + 1
            if st in ("erreur", "simule", "incomplet", "a_jour", "a_traiter"):
                f = par_id[cid]
                lignes.append({"id": cid, "matricule": f.get("matricule"), "nom": f.get("nom"), "prenom": f.get("prenom"),
                               "etablissement": f.get("etablissement"), "statut": st, "erreur": x.get("erreur"),
                               "manquants": x.get("manquants"), "plan": x.get("plan"), "le": x.get("le"),
                               "id_externe": x.get("id_externe")})
        ordre = {"erreur": 0, "simule": 1, "a_traiter": 2, "a_jour": 3, "incomplet": 4}
        lignes.sort(key=lambda l: (ordre.get(l["statut"], 9), l["nom"] or ""))
        outils.append({"code": code, "nom": meta["nom"], "branche": meta["branche"], "raison": _(meta["raison"]) if meta.get("raison") else None,
                       **conf[code], "statuts": statuts, "lignes": lignes[:300],
                       "configuration": configuration() if code == "360learning" else None})
    return {"outils": outils, "cycles": store.lire(FICHIER_CYCLES, [])[:10], "en_cours": occupe(),
            "intervalle_minutes": int(os.environ.get("RHEUROPE_SYNCHRO_MINUTES", "5"))}
