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

Outils : 360Learning (connecteur_360.py), Expensya / Medius (connecteur_expensya.py),
annuaire Adagio — Entra ID, comptes invités B2B (connecteur_entra.py).
Chaque connecteur expose : NOM, configuration(), est_configure(), client(),
reference_manager(etat_manager, manager), traiter(client, fiche, etat, ref_manager, idx,
simulation, invitation) → (nouvel état, actions).
"""

import importlib
import os
import threading

from . import referentiels as R
from . import service as SV
from .i18n import _
from .synchro_base import maintenant
from .validation import verifier

FICHIER_CONFIG = "synchro_config.json"
FICHIER_ETAT = "synchro_etat.json"
FICHIER_CYCLES = "synchro_cycles.json"
MODES = ("desactive", "simulation", "pilote", "actif")

OUTILS = {
    "360learning": {"nom": "360Learning", "module": "connecteur_360"},
    "expensya": {"nom": "Expensya (Medius)", "module": "connecteur_expensya"},
    "annuaire": {"nom": "Annuaire Adagio (Entra ID)", "module": "connecteur_entra"},
}
for _meta in OUTILS.values():
    _meta["branche"] = "module" in _meta


def connecteur(code):
    return importlib.import_module("." + OUTILS[code]["module"], __package__)


_verrou_cycle = threading.Lock()
_en_cours = {"depuis": None}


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


# --------------------------------------------------------------------------- #
# Cycle
# --------------------------------------------------------------------------- #
def cycle(store, clients=None, tout=False):
    """Traite les fiches « à traiter » pour chaque outil branché (tout=True : toutes).
    `clients` : {code: client} pour les tests (sinon client réel de chaque connecteur).
    Un seul cycle à la fois."""
    if not _verrou_cycle.acquire(blocking=False):
        return {"ok": False, "message": _("Une synchronisation est déjà en cours.")}
    _en_cours["depuis"] = maintenant()
    resume = {"debut": maintenant(), "outils": {}}
    try:
        if tout:
            signaler(store, None)
        conf = config(store)
        tous = SV.collaborateurs(store)
        refs, params = SV.refs(store), SV.parametres(store)
        idx = R.index(refs)
        par_id = {f["id"]: f for f in tous}
        # Les managers passent avant leurs équipes (leur compte sert au lien manager / valideur).
        managers = {f.get("manager_id") for f in tous}
        ordre = sorted(tous, key=lambda f: 0 if f["id"] in managers else 1)
        for code, meta in OUTILS.items():
            if meta["branche"] and conf[code]["mode"] != "desactive":
                resume["outils"][code] = _cycle_outil(store, code, conf[code], ordre, par_id, tous, refs, params, idx,
                                                      (clients or {}).get(code))
        return resume
    finally:
        resume["fin"] = maintenant()
        with store.verrou:
            cycles = store.lire(FICHIER_CYCLES, [])
            store.ecrire(FICHIER_CYCLES, ([resume] + cycles)[:50])
        _en_cours["depuis"] = None
        _verrou_cycle.release()


def _cycle_outil(store, code, c, ordre, par_id, tous, refs, params, idx, cli):
    mod = connecteur(code)
    reel = c["mode"] in ("pilote", "actif")
    if reel and cli is None:
        if not mod.est_configure():
            return {"mode": c["mode"], "erreur": _("Identifiants {outil} absents (paramètres du serveur).", outil=mod.NOM)}
        cli = mod.client()
    compte = {"envoyes": 0, "simules": 0, "incomplets": 0, "hors_pilote": 0, "erreurs": 0, "inchanges": 0}
    for f in ordre:
        etat_tout = etats(store)
        e = (etat_tout.get(f["id"]) or {}).get(code) or {}
        if not e.get("a_traiter"):
            continue
        if c["mode"] == "pilote" and (f.get("matricule") or "").upper() not in c["pilote"]:
            nouvel = {**e, "a_traiter": False, "statut": "hors_pilote", "le": maintenant()}
            compte["hors_pilote"] += 1
        else:
            bloquants = problemes(f, tous, refs, params) if f.get("statut") == "actif" else []
            if bloquants:
                nouvel = {**e, "a_traiter": False, "statut": "incomplet", "manquants": bloquants, "le": maintenant()}
                compte["incomplets"] += 1
            else:
                manager = par_id.get(f.get("manager_id"))
                ref = mod.reference_manager(((etat_tout.get(manager["id"]) or {}).get(code)) if manager else None, manager)
                try:
                    nouvel, actions = mod.traiter(cli, f, e, ref, idx, simulation=not reel, invitation=c["invitation"])
                    if not actions:
                        compte["inchanges"] += 1
                    elif reel:
                        compte["envoyes"] += 1
                        SV.journaliser(store, {"email": "synchronisation", "nom": f"Synchronisation {mod.NOM}"},
                                       "synchronisation", f,
                                       detail=f"{mod.NOM} : " + ", ".join(a["action"] for a in actions))
                    else:
                        compte["simules"] += 1
                except Exception as exc:  # noqa: BLE001 — une fiche en erreur n'arrête pas le cycle
                    nouvel = {**e, "a_traiter": True, "statut": "erreur", "erreur": str(exc)[:300], "le": maintenant()}
                    compte["erreurs"] += 1
        with store.verrou:              # écriture fiche par fiche : rien de perdu en cas d'arrêt
            etat_tout = etats(store)
            etat_tout.setdefault(f["id"], {})[code] = nouvel
            store.ecrire(FICHIER_ETAT, etat_tout)
    return {"mode": c["mode"], **compte}


def tester(code):
    """Teste l'accès à l'outil (lecture seule). Renvoie (ok, message)."""
    if code not in OUTILS or not OUTILS[code]["branche"]:
        raise SV.ErreurMetier(_("Outil inconnu."), 404)
    mod = connecteur(code)
    if not mod.est_configure():
        return False, _("Identifiants {outil} absents (paramètres du serveur).", outil=mod.NOM)
    try:
        mod.client().tester()
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)[:300]
    return True, None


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
                       "configuration": connecteur(code).configuration() if meta["branche"] else None,
                       "invitation_possible": getattr(connecteur(code), "INVITATION_POSSIBLE", True) if meta["branche"] else False})
    return {"outils": outils, "cycles": store.lire(FICHIER_CYCLES, [])[:10], "en_cours": occupe(),
            "intervalle_minutes": int(os.environ.get("RHEUROPE_SYNCHRO_MINUTES", "5"))}
