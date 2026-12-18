"""
Tests de HR EUROPE (sans le portail : `shared` est simulé).

Lancer depuis la racine du dépôt :
    python serveur/RHEUROPE/tests/test_rheurope.py
"""

import io
import os
import shutil
import sys
import tempfile
import types
import unittest
from datetime import date, timedelta

RACINE_SERVEUR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TMP = tempfile.mkdtemp(prefix="rheurope-tests-")

# --- Faux modules du portail ------------------------------------------------
_utilisateurs = {}
shared = types.ModuleType("shared")
role_store = types.ModuleType("shared.role_store")
role_store.DATA_DIR = TMP
role_store.get_user = lambda app, email: _utilisateurs.get(email)
role_store.list_users = lambda app: [{"email": e, **v} for e, v in sorted(_utilisateurs.items())]


def _upsert(app, email, fields):
    _utilisateurs.setdefault(email, {}).update(fields)
    return {"email": email, **_utilisateurs[email]}


role_store.upsert_user = _upsert
role_store.delete_user = lambda app, email: _utilisateurs.pop(email, None) is not None
auth = types.ModuleType("shared.auth")
auth.get_authenticated_user = lambda headers: {
    "name": headers.get("X-Test-Email", "Utilisateur inconnu"),
    "display_name": headers.get("X-Test-Email"),
    "roles": [r for r in (headers.get("X-Test-Roles") or "").split(",") if r]}
shared.role_store, shared.auth = role_store, auth
sys.modules.update({"shared": shared, "shared.role_store": role_store, "shared.auth": auth})
os.environ["RHEUROPE_AUTOMATISATION"] = "0"
sys.path.insert(0, RACINE_SERVEUR)

from flask import Flask  # noqa: E402

import RHEUROPE.routes as routes  # noqa: E402
from RHEUROPE import service as SV  # noqa: E402
from RHEUROPE import validation as V  # noqa: E402
from RHEUROPE import indicateurs as I  # noqa: E402
from RHEUROPE.store import Store  # noqa: E402

AUJ = SV.aujourd_hui()


def fiche(**kw):
    base = {"nom": "Martin", "prenom": "claire", "matricule": "EU000100", "sexe": "F",
            "email": "claire.martin@accor.com", "date_naissance": "1990-05-12", "date_debut": "2024-01-15",
            "date_fin": "", "type_contrat": "CDI", "service": "REC", "etablissement": "H1111",
            "poste": "DIR_HOTEL", "manager_id": ""}
    base.update(kw)
    return base


class Base(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.mkdtemp(dir=TMP)
        routes.store = Store(dossier)
        self.store = routes.store
        _utilisateurs.clear()
        self.admin = {"email": "admin@adagio-city.com", "nom": "Admin"}
        SV.enregistrer_referentiel(self.store, "etablissements", [
            {"code": "H1111", "libelle": "Adagio Paris Test", "pays": "FR"},
            {"code": "H2222", "libelle": "Adagio Berlin Test", "pays": "DE"}], self.admin)
        app = Flask(__name__)
        app.register_blueprint(routes.bp, url_prefix="/RHEUROPE")
        self.client = app.test_client()

    def comme(self, email, roles=""):
        return {"X-Test-Email": email, "X-Test-Roles": roles}


class TestValidation(Base):
    def test_creation_et_normalisation(self):
        c = SV.creer(self.store, fiche(nom=" martin ", prenom="jean-marie"), self.admin, None)
        self.assertEqual((c["nom"], c["prenom"], c["statut"]), ("MARTIN", "Jean-Marie", "actif"))
        self.assertEqual(self.store.historique()[-1]["action"], "creation")

    def test_champs_obligatoires(self):
        e, _ = SV.verifier_fiche(self.store, {}, None)
        for champ in ("nom", "prenom", "matricule", "sexe", "email", "date_naissance", "date_debut",
                      "type_contrat", "service", "etablissement", "poste", "manager_id"):
            self.assertIn(champ, e)
        self.assertNotIn("date_fin", e)   # pas de type de contrat : date de fin non exigée

    def test_date_fin_obligatoire_pour_cdd(self):
        e, _ = SV.verifier_fiche(self.store, fiche(type_contrat="CDD"), None)
        self.assertIn("date_fin", e)
        e, _ = SV.verifier_fiche(self.store, fiche(type_contrat="CDD", date_fin="2026-12-31"), None)
        self.assertNotIn("date_fin", e)

    def test_manager_obligatoire_sauf_poste_de_direction(self):
        e, _ = SV.verifier_fiche(self.store, fiche(poste="RECEP"), None)
        self.assertIn("manager_id", e)
        e, _ = SV.verifier_fiche(self.store, fiche(poste="DIR_HOTEL"), None)
        self.assertNotIn("manager_id", e)

    def test_unicite_matricule_et_email(self):
        SV.creer(self.store, fiche(), self.admin, None)
        e, _ = SV.verifier_fiche(self.store, fiche(nom="Durand", prenom="Paul", email="paul.durand@accor.com"), None)
        self.assertIn("matricule", e)
        e, _ = SV.verifier_fiche(self.store, fiche(matricule="EU000200", nom="Durand", prenom="Paul",
                                                   email="CLAIRE.MARTIN@accor.com"), None)
        self.assertIn("email", e)

    def test_format_et_domaine_email(self):
        for mauvais in ("claire.martin", "claire@gmail.com", "h1111@accor.com", "reception@accor.com"):
            e, _ = SV.verifier_fiche(self.store, fiche(email=mauvais), None)
            self.assertIn("email", e, mauvais)
        e, _ = SV.verifier_fiche(self.store, fiche(email="claire.martin@fr.accor.com"), None)
        self.assertNotIn("email", e)

    def test_coherence_des_dates(self):
        e, _ = SV.verifier_fiche(self.store, fiche(type_contrat="CDD", date_debut="2025-01-10", date_fin="2025-01-01"), None)
        self.assertIn("date_fin", e)
        e, _ = SV.verifier_fiche(self.store, fiche(date_naissance="2015-01-01"), None)
        self.assertIn("date_debut", e)
        futur = (AUJ + timedelta(days=3)).isoformat()
        e, _ = SV.verifier_fiche(self.store, fiche(date_naissance=futur), None)
        self.assertIn("date_naissance", e)
        e, _ = SV.verifier_fiche(self.store, fiche(date_naissance="1990-02-30"), None)
        self.assertIn("date_naissance", e)

    def test_doublon_bloque_sans_confirmation(self):
        SV.creer(self.store, fiche(), self.admin, None)
        autre = fiche(matricule="EU000999", email="claire.martin2@accor.com")
        with self.assertRaises(SV.ErreurMetier) as ctx:
            SV.creer(self.store, autre, self.admin, None)
        self.assertEqual(ctx.exception.code, 409)
        SV.creer(self.store, autre, self.admin, None, confirmer_doublon=True)
        self.assertEqual(len(SV.collaborateurs(self.store)), 2)

    def test_perimetre_gm(self):
        e, _ = SV.verifier_fiche(self.store, fiche(etablissement="H2222"), {"H1111"})
        self.assertIn("etablissement", e)

    def test_manager_actif_et_pas_soi_meme(self):
        chef = SV.creer(self.store, fiche(), self.admin, None)
        e, _ = SV.verifier_fiche(self.store, fiche(matricule="EU1", poste="RECEP", manager_id=chef["id"]), None)
        self.assertNotIn("manager_id", e)
        e, _ = SV.verifier_fiche(self.store, fiche(poste="RECEP", manager_id=chef["id"]), None, chef["id"])
        self.assertIn("manager_id", e)
        SV.desactiver(self.store, chef["id"], self.admin, None, AUJ.isoformat(), "DEMISSION")
        e, _ = SV.verifier_fiche(self.store, fiche(matricule="EU2", poste="RECEP", manager_id=chef["id"]), None)
        self.assertIn("manager_id", e)


class TestCycleDeVie(Base):
    def test_desactivation_reactivation(self):
        c = SV.creer(self.store, fiche(), self.admin, None)
        hier = (AUJ - timedelta(days=1)).isoformat()
        c, programme = SV.desactiver(self.store, c["id"], self.admin, None, hier, "DEMISSION")
        self.assertFalse(programme)
        self.assertEqual((c["statut"], c["date_fin"], c["motif_sortie"]), ("inactif", hier, "DEMISSION"))
        with self.assertRaises(SV.ErreurMetier):   # date de fin passée sans nouvelle date
            SV.reactiver(self.store, c["id"], self.admin, None, {"type_contrat": "CDD"})
        c = SV.reactiver(self.store, c["id"], self.admin, None,
                         {"type_contrat": "CDD", "date_fin": (AUJ + timedelta(days=90)).isoformat()})
        self.assertEqual(c["statut"], "actif")
        actions = [e["action"] for e in self.store.historique()]
        self.assertEqual(actions[-3:], ["creation", "desactivation", "reactivation"])

    def test_sortie_programmee_puis_automatique(self):
        c = SV.creer(self.store, fiche(), self.admin, None)
        demain = AUJ + timedelta(days=1)
        c, programme = SV.desactiver(self.store, c["id"], self.admin, None, demain.isoformat(), "MUTATION")
        self.assertTrue(programme)
        self.assertEqual(c["statut"], "actif")
        self.assertEqual(SV.desactivation_automatique(self.store, demain), [])          # dernier jour : actif
        faits = SV.desactivation_automatique(self.store, demain + timedelta(days=1))
        self.assertEqual(len(faits), 1)
        c = SV.collaborateurs(self.store)[0]
        self.assertEqual((c["statut"], c["motif_sortie"], c["date_sortie"]), ("inactif", "MUTATION", demain.isoformat()))
        self.assertEqual(self.store.historique()[-1]["par"], "automatisation")

    def test_modification_tracee(self):
        c = SV.creer(self.store, fiche(), self.admin, None)
        _, diff = SV.modifier(self.store, c["id"], fiche(service="HEB"), self.admin, None)
        self.assertEqual([d["champ"] for d in diff], ["service"])
        self.assertEqual(diff[0]["apres"], "Hébergement")



class TestIndicateurs(Base):
    def test_tableau_de_bord(self):
        chef = SV.creer(self.store, fiche(), self.admin, None)
        SV.creer(self.store, fiche(nom="Dupont", prenom="Luc", matricule="EU2", email="luc.dupont@accor.com",
                                   sexe="H", poste="RECEP", manager_id=chef["id"], type_contrat="CDD",
                                   date_debut=(AUJ - timedelta(days=5)).isoformat(),
                                   date_fin=(AUJ + timedelta(days=10)).isoformat()), self.admin, None)
        t = I.tableau_de_bord(SV.collaborateurs(self.store), SV.refs(self.store), AUJ)
        self.assertEqual(t["compteurs"]["actifs"], 2)
        self.assertEqual(t["compteurs"]["arrivees"], 1)
        self.assertEqual(t["compteurs"]["echeances"], 1)
        self.assertEqual(t["compteurs"]["departs"], 1)
        self.assertEqual({r["code"]: r["nb"] for r in t["repartition"]["sexe"]}, {"F": 1, "H": 1})


class TestApi(Base):
    def test_droits_et_perimetre(self):
        a = self.client.post("/RHEUROPE/api/collaborateurs", json={"collaborateur": fiche()},
                             headers=self.comme("admin@adagio-city.com", "App.Admin"))
        self.assertEqual(a.status_code, 201, a.get_json())
        self.client.post("/RHEUROPE/api/collaborateurs",
                         json={"collaborateur": fiche(matricule="EU5", email="b.b@accor.com", nom="Bb",
                                                      prenom="Bob", etablissement="H2222")},
                         headers=self.comme("admin@adagio-city.com", "App.Admin"))
        # Directeur H1111 (règle hXXXX@) : ne voit que son hôtel
        r = self.client.get("/RHEUROPE/api/collaborateurs", headers=self.comme("h1111-gm@accor.com"))
        self.assertEqual([c["etablissement"] for c in r.get_json()], ["H1111"])
        self.assertEqual(self.client.get("/RHEUROPE/api/export", headers=self.comme("h1111-gm@accor.com")).status_code, 403)
        # Sans rôle : rien
        self.assertEqual(self.client.get("/RHEUROPE/api/collaborateurs",
                                         headers=self.comme("x.y@adagio-city.com")).status_code, 403)

    def test_erreurs_bloquantes_renvoyees_par_champ(self):
        r = self.client.post("/RHEUROPE/api/collaborateurs", json={"collaborateur": fiche(email="faux")},
                             headers=self.comme("admin@adagio-city.com", "App.Admin"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("email", r.get_json()["erreurs"])

    def test_exports(self):
        SV.creer(self.store, fiche(), self.admin, None)
        h = self.comme("admin@adagio-city.com", "App.Admin")
        r = self.client.get("/RHEUROPE/api/export?format=csv&pays=FR", headers=h)
        texte = r.data.decode("utf-8-sig")
        self.assertTrue(texte.startswith("Matricule;Nom;Prenom"))
        self.assertIn("EU000100;MARTIN;Claire", texte)
        r = self.client.get("/RHEUROPE/api/export?format=csv&pays=DE", headers=h)
        self.assertEqual(len(r.data.decode("utf-8-sig").strip().splitlines()), 1)
        r = self.client.get("/RHEUROPE/api/export?format=xlsx", headers=h)
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(r.data)).active
        self.assertEqual(ws["A2"].value, "EU000100")
        self.assertEqual(self.store.historique()[-1]["action"], "export")

    def test_import_etablissements(self):
        contenu = "Code;Nom;Pays\nH3333;Adagio Wien;Autriche\nH1111;Adagio Paris Renommé;FR\n".encode("utf-8")
        r = self.client.post("/RHEUROPE/api/referentiels/etablissements/import",
                             data={"fichier": (io.BytesIO(contenu), "etab.csv")},
                             headers=self.comme("admin@adagio-city.com", "App.Admin"))
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual((r.get_json()["ajoutes"], r.get_json()["mis_a_jour"]), (1, 1))
        codes = {e["code"]: e for e in SV.refs(self.store)["etablissements"]}
        self.assertEqual(codes["H3333"]["pays"], "AT")

    def test_referentiel_code_utilise_non_supprimable(self):
        SV.creer(self.store, fiche(), self.admin, None)
        r = self.client.put("/RHEUROPE/api/referentiels/services",
                            json={"elements": [{"code": "HEB", "libelle": "Hébergement"}]},
                            headers=self.comme("admin@adagio-city.com", "App.Admin"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("REC", " ".join(r.get_json()["details"]))


class TestLangue(Base):
    def setUp(self):
        super().setUp()
        self.h = {**self.comme("admin@adagio-city.com", "App.Admin")}

    def test_messages_traduits_selon_l_entete(self):
        SV.creer(self.store, fiche(), self.admin, None)
        corps = {"collaborateur": fiche(nom="Durand", prenom="Paul", email="paul.durand@accor.com")}
        r = self.client.post("/RHEUROPE/api/collaborateurs/verifier", json=corps, headers={**self.h, "X-Langue": "de"})
        self.assertIn("Personalnummer EU000100", r.get_json()["erreurs"]["matricule"])
        r = self.client.post("/RHEUROPE/api/collaborateurs/verifier", json=corps, headers={**self.h, "X-Langue": "en"})
        self.assertIn("already assigned", r.get_json()["erreurs"]["matricule"])
        r = self.client.post("/RHEUROPE/api/collaborateurs/verifier", json=corps, headers=self.h)
        self.assertIn("déjà attribué", r.get_json()["erreurs"]["matricule"])

    def test_preference_memorisee(self):
        self.assertEqual(self.client.put("/RHEUROPE/api/me/langue", json={"langue": "xx"}, headers=self.h).status_code, 400)
        self.client.put("/RHEUROPE/api/me/langue", json={"langue": "it"}, headers=self.h)
        me = self.client.get("/RHEUROPE/api/me", headers=self.h).get_json()
        self.assertEqual(me["langue"], "it")
        self.assertIn("Italiano", me["langues"].values())
        r = self.client.post("/RHEUROPE/api/collaborateurs/verifier", json={"collaborateur": {}}, headers=self.h)
        self.assertEqual(r.get_json()["erreurs"]["nom"], "Campo obbligatorio.")   # préférence sans en-tête

    def test_referentiels_traduits_mais_historique_et_export_en_francais(self):
        c = SV.creer(self.store, fiche(), self.admin, None)
        refs = self.client.get("/RHEUROPE/api/referentiels", headers=self.h).get_json()["referentiels"]
        cdi = next(e for e in refs["types_contrat"] if e["code"] == "CDI")
        self.assertEqual(cdi["traductions"]["de"], "Unbefristeter Vertrag")
        t = self.client.get("/RHEUROPE/api/tableau-de-bord", headers={**self.h, "X-Langue": "es"}).get_json()
        self.assertEqual(t["repartition"]["type_contrat"][0]["libelle"], "Contrato indefinido")
        self.client.put(f"/RHEUROPE/api/collaborateurs/{c['id']}", json={"collaborateur": fiche(service="HEB")},
                        headers={**self.h, "X-Langue": "en"})
        self.assertEqual(self.store.historique()[-1]["changements"][0]["apres"], "Hébergement")
        texte = self.client.get("/RHEUROPE/api/export?format=csv", headers={**self.h, "X-Langue": "de"}).data.decode("utf-8-sig")
        self.assertIn(";CDI;CDI;", texte)
        self.assertIn("Hébergement", texte)

    def test_traductions_saisies_par_l_admin(self):
        r = self.client.put("/RHEUROPE/api/referentiels/services", headers=self.h, json={"elements": [
            {"code": "REC", "libelle": "Réception", "traductions": {"en": "Reception", "xx": "?"}},
            {"code": "HEB", "libelle": "Hébergement", "traductions": {}}]})
        self.assertEqual(r.status_code, 200, r.get_json())
        services = {e["code"]: e for e in SV.refs(self.store)["services"]}
        self.assertEqual(services["REC"]["traductions"], {"en": "Reception"})
        self.assertEqual(services["HEB"]["traductions"], {})   # vidées volontairement : pas de retour des valeurs par défaut


class TestDroits(Base):
    def setUp(self):
        super().setUp()
        SV.enregistrer_referentiel(self.store, "etablissements", [
            {"code": "H1111", "libelle": "Adagio Paris Test", "pays": "FR"},
            {"code": "H2222", "libelle": "Adagio Berlin Test", "pays": "DE"},
            {"code": "H3333", "libelle": "Adagio Wien Test", "pays": "AT"}], self.admin)
        for i, etab in enumerate(["H1111", "H2222", "H3333"]):
            SV.creer(self.store, fiche(matricule=f"EU00{i}", email=f"p{i}.nom{i}@accor.com", nom=f"Nom{chr(65 + i)}",
                                       prenom="Paul", etablissement=etab), self.admin, None)
        self.h_admin = self.comme("admin@adagio-city.com", "App.Admin")

    def etabs_vus(self, email):
        r = self.client.get("/RHEUROPE/api/collaborateurs", headers=self.comme(email))
        return r.status_code, sorted(c["etablissement"] for c in (r.get_json() if r.status_code == 200 else []))

    def test_dop_gm_admin(self):
        r = self.client.put("/RHEUROPE/api/utilisateurs", headers=self.h_admin,
                            json={"email": "dop.france@adagio-city.com", "role": "dop", "sites": ["H1111", "H2222"]})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.client.put("/RHEUROPE/api/utilisateurs", headers=self.h_admin,
                        json={"email": "gm.wien@adagio-city.com", "role": "gm", "sites": ["H3333"]})
        self.assertEqual(self.etabs_vus("dop.france@adagio-city.com"), (200, ["H1111", "H2222"]))
        self.assertEqual(self.etabs_vus("gm.wien@adagio-city.com"), (200, ["H3333"]))
        self.assertEqual(self.etabs_vus("admin@adagio-city.com")[1], ["H1111", "H2222", "H3333"])
        # Le DOP agit sur ses sites, pas au-delà ; l'export reste réservé à l'admin
        h_dop = self.comme("dop.france@adagio-city.com")
        r = self.client.post("/RHEUROPE/api/collaborateurs/verifier", headers=h_dop,
                             json={"collaborateur": fiche(etablissement="H3333")})
        self.assertIn("etablissement", r.get_json()["erreurs"])
        self.assertEqual(self.client.get("/RHEUROPE/api/export", headers=h_dop).status_code, 403)

    def test_gm_un_seul_etablissement_dop_au_moins_un(self):
        r = self.client.put("/RHEUROPE/api/utilisateurs", headers=self.h_admin,
                            json={"email": "gm@adagio-city.com", "role": "gm", "sites": ["H1111", "H2222"]})
        self.assertEqual(r.status_code, 400)
        r = self.client.put("/RHEUROPE/api/utilisateurs", headers=self.h_admin,
                            json={"email": "dop@adagio-city.com", "role": "dop", "sites": []})
        self.assertEqual(r.status_code, 400)

    def test_plus_d_effacement_ni_de_generateur(self):
        c = SV.collaborateurs(self.store)[0]
        r = self.client.delete(f"/RHEUROPE/api/collaborateurs/{c['id']}", headers=self.h_admin, json={"confirmation": "EFFACER"})
        self.assertEqual(r.status_code, 405)
        self.assertIn(self.client.post("/RHEUROPE/api/matricule/generer", headers=self.h_admin, json={}).status_code, (404, 405))

    def test_desactivation_exige_la_date_de_fin(self):
        c = SV.collaborateurs(self.store)[0]
        r = self.client.post(f"/RHEUROPE/api/collaborateurs/{c['id']}/desactiver", headers=self.h_admin,
                             json={"motif_sortie": "DEMISSION"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("date_fin", r.get_json()["erreurs"])
        fin = (AUJ + timedelta(days=20)).isoformat()
        r = self.client.post(f"/RHEUROPE/api/collaborateurs/{c['id']}/desactiver", headers=self.h_admin,
                             json={"date_fin": fin, "motif_sortie": "DEMISSION"})
        self.assertEqual(r.get_json()["collaborateur"]["date_fin"], fin)
        self.assertTrue(r.get_json()["programme"])


class Faux360:
    """Remplace l'API 360Learning : enregistre les appels, ne contacte rien."""
    def __init__(self, existants=None, echec=False):
        self.appels, self.existants, self.echec, self.n = [], dict(existants or {}), echec, 0

    def _noter(self, *a):
        if self.echec:
            raise RuntimeError("API indisponible")
        self.appels.append(a)

    def chercher_par_mail(self, mail):
        self._noter("chercher", mail)
        return {"_id": self.existants[mail]} if mail in self.existants else None

    def creer(self, corps, invitation=False):
        self._noter("creer", corps["mail"], invitation)
        self.n += 1
        return {"_id": f"u{self.n:023d}"}

    def modifier(self, uid, corps):
        self._noter("modifier", uid, corps["job"])

    def supprimer(self, uid):
        self._noter("supprimer", uid)

    def activer(self, uid):
        self._noter("activer", uid)

    def ajouter_manager(self, uid, m):
        self._noter("manager+", uid, m)

    def retirer_manager(self, uid, m):
        self._noter("manager-", uid, m)


class TestSynchro(Base):
    def setUp(self):
        super().setUp()
        from RHEUROPE import synchro as SY
        self.SY = SY
        self.chef = SV.creer(self.store, fiche(matricule="EU001", email="chef.durand@accor.com", nom="Durand", prenom="Chef"),
                             self.admin, None)
        self.c = SV.creer(self.store, fiche(matricule="EU002", email="lea.petit@accor.com", nom="Petit", prenom="Lea",
                                            poste="RECEP", manager_id=self.chef["id"]), self.admin, None)
        self.incomplet = SV.creer(self.store, fiche(matricule="EU003", email="jo.roux@accor.com", nom="Roux", prenom="Jo",
                                                    poste="RECEP", manager_id=self.chef["id"]), self.admin, None)
        # Fiche rendue incomplète après coup (comme les fiches reprises de Tellent)
        tous = SV.collaborateurs(self.store)
        next(x for x in tous if x["id"] == self.incomplet["id"])["sexe"] = ""
        self.store.ecrire("collaborateurs.json", tous)
        SY.signaler(self.store, None)

    def etat(self, cid):
        return self.SY.etats(self.store)[cid]["360learning"]

    def test_simulation_par_defaut_n_envoie_rien(self):
        faux = Faux360()
        r = self.SY.cycle(self.store, clients={"360learning": faux})
        self.assertEqual(faux.appels, [])
        self.assertEqual(r["outils"]["360learning"]["simules"], 2)
        self.assertEqual(self.etat(self.c["id"])["plan"][0]["action"], "creation")
        self.assertEqual(self.etat(self.incomplet["id"])["statut"], "incomplet")
        self.assertIn("sexe", self.etat(self.incomplet["id"])["manquants"])

    def test_pilote_n_envoie_que_le_matricule_liste(self):
        self.SY.enregistrer_config(self.store, "360learning", {"mode": "pilote", "pilote": ["eu002"]}, self.admin)
        faux = Faux360()
        self.SY.cycle(self.store, clients={"360learning": faux})
        self.assertEqual([a for a in faux.appels if a[0] == "creer"], [("creer", "lea.petit@accor.com", False)])
        self.assertEqual(self.etat(self.chef["id"])["statut"], "hors_pilote")
        self.assertEqual(self.etat(self.c["id"])["statut"], "a_jour")

    def test_cycle_de_vie_creation_modification_sortie_retour(self):
        self.SY.enregistrer_config(self.store, "360learning", {"mode": "actif"}, self.admin)
        faux = Faux360(existants={"chef.durand@accor.com": "c" * 24})
        self.SY.cycle(self.store, clients={"360learning": faux})
        uid = self.etat(self.c["id"])["id_externe"]
        self.assertIn(("manager+", uid, "c" * 24), faux.appels)          # lien vers le manager déjà présent dans 360
        self.assertEqual(self.etat(self.chef["id"])["id_externe"], "c" * 24)   # compte existant relié, pas recréé
        # Rien n'a changé : aucun appel
        faux.appels.clear()
        self.SY.signaler(self.store, None)
        self.SY.cycle(self.store, clients={"360learning": faux})
        self.assertEqual(faux.appels, [])
        # Modification du poste
        SV.modifier(self.store, self.c["id"], fiche(matricule="EU002", email="lea.petit@accor.com", nom="Petit",
                                                     prenom="Lea", poste="NIGHT", manager_id=self.chef["id"]), self.admin, None)
        self.SY.signaler(self.store, [self.c["id"]])
        self.SY.cycle(self.store, clients={"360learning": faux})
        self.assertEqual(faux.appels, [("modifier", uid, "Veilleur / Veilleuse de nuit")])
        # Sortie puis retour
        faux.appels.clear()
        SV.desactiver(self.store, self.c["id"], self.admin, None, (AUJ - timedelta(days=1)).isoformat(), "DEMISSION")
        self.SY.signaler(self.store, [self.c["id"]])
        self.SY.cycle(self.store, clients={"360learning": faux})
        self.assertEqual(faux.appels, [("supprimer", uid)])
        faux.appels.clear()
        SV.reactiver(self.store, self.c["id"], self.admin, None, {"type_contrat": "CDI", "date_fin": ""})
        self.SY.signaler(self.store, [self.c["id"]])
        self.SY.cycle(self.store, clients={"360learning": faux})
        self.assertEqual([a[0] for a in faux.appels][:2], ["creer", "activer"])
        self.assertEqual(self.etat(self.c["id"])["id_externe"], uid)

    def test_erreur_reessayee_au_cycle_suivant(self):
        self.SY.enregistrer_config(self.store, "360learning", {"mode": "actif"}, self.admin)
        self.SY.cycle(self.store, clients={"360learning": Faux360(echec=True)})
        e = self.etat(self.c["id"])
        self.assertEqual((e["statut"], e["a_traiter"]), ("erreur", True))
        self.SY.cycle(self.store, clients={"360learning": Faux360()})
        self.assertEqual(self.etat(self.c["id"])["statut"], "a_jour")

    def test_api_reservee_admin_et_sans_secret(self):
        r = self.client.get("/RHEUROPE/api/synchronisations", headers=self.comme("h1111-gm@accor.com"))
        self.assertEqual(r.status_code, 403)
        r = self.client.get("/RHEUROPE/api/synchronisations", headers=self.comme("admin@adagio-city.com", "App.Admin"))
        for outil in r.get_json()["outils"][:2]:
            conf = outil["configuration"]
            self.assertEqual(set(conf), {"variables", "base_url"})
            self.assertTrue(all(set(v) == {"nom", "present"} for v in conf["variables"]))   # jamais la valeur


class FauxExpensya:
    def __init__(self, existants=None):
        self.appels, self.existants, self.n = [], dict(existants or {}), 0

    def chercher_par_mail(self, mail):
        self.appels.append(("chercher", mail))
        return {"Id": self.existants[mail], "Mail": mail} if mail in self.existants else None

    def creer(self, donnees):
        self.appels.append(("creer", donnees["Mail"], donnees.get("ReviewerMail"), donnees["UserType"]))
        self.n += 1
        return f"00000000-0000-0000-0000-{self.n:012d}"

    def modifier(self, uid, donnees):
        self.appels.append(("modifier", uid, donnees["JobTitle"], donnees.get("ReviewerMail")))

    def changer_etat(self, uid, operation):
        self.appels.append(("etat", uid, operation))


class TestSynchroExpensya(Base):
    def setUp(self):
        super().setUp()
        from RHEUROPE import synchro as SY
        self.SY = SY
        self.chef = SV.creer(self.store, fiche(matricule="EU001", email="chef.durand@accor.com", nom="Durand", prenom="Chef"),
                             self.admin, None)
        self.c = SV.creer(self.store, fiche(matricule="EU002", email="lea.petit@accor.com", nom="Petit", prenom="Lea",
                                            poste="RECEP", manager_id=self.chef["id"]), self.admin, None)
        SY.enregistrer_config(self.store, "360learning", {"mode": "desactive"}, self.admin)
        SY.signaler(self.store, None)

    def etat(self, cid):
        return self.SY.etats(self.store)[cid]["expensya"]

    def test_simulation_montre_le_corps_sans_envoyer(self):
        self.SY.cycle(self.store, clients={"expensya": FauxExpensya()})
        plan = self.etat(self.c["id"])["plan"]
        self.assertEqual(plan[0]["action"], "creation")
        self.assertEqual(plan[0]["donnees"]["UserType"], 1)
        self.assertEqual((plan[0]["donnees"]["Language"], plan[0]["donnees"]["LocalCurrency"]), ("FR", "EUR"))

    def test_cycle_de_vie_et_valideur(self):
        self.SY.enregistrer_config(self.store, "expensya", {"mode": "actif"}, self.admin)
        faux = FauxExpensya(existants={"chef.durand@accor.com": "chef-guid"})
        self.SY.cycle(self.store, clients={"expensya": faux})
        # Le manager existait déjà : relié, puis valideur de son équipe
        self.assertEqual(self.etat(self.chef["id"])["id_externe"], "chef-guid")
        self.assertIn(("creer", "lea.petit@accor.com", "chef.durand@accor.com", 1), faux.appels)
        uid = self.etat(self.c["id"])["id_externe"]
        faux.appels.clear()
        SV.desactiver(self.store, self.c["id"], self.admin, None, (AUJ - timedelta(days=1)).isoformat(), "DEMISSION")
        self.SY.signaler(self.store, [self.c["id"]])
        self.SY.cycle(self.store, clients={"expensya": faux})
        self.assertEqual(faux.appels, [("etat", uid, 4)])
        faux.appels.clear()
        SV.reactiver(self.store, self.c["id"], self.admin, None, {"type_contrat": "CDI", "date_fin": ""})
        self.SY.signaler(self.store, [self.c["id"]])
        self.SY.cycle(self.store, clients={"expensya": faux})
        self.assertEqual(faux.appels[0], ("etat", uid, 3))
        self.assertEqual(faux.appels[1][0], "modifier")

    def test_sans_identifiants_rien_ne_part(self):
        self.SY.enregistrer_config(self.store, "expensya", {"mode": "actif"}, self.admin)
        r = self.SY.cycle(self.store)
        self.assertIn("erreur", r["outils"]["expensya"])
        self.assertTrue(self.etat(self.c["id"])["a_traiter"])


class FauxGraph:
    def __init__(self, existants=None):
        self.appels, self.existants, self.n = [], dict(existants or {}), 0

    def chercher_par_mail(self, mail):
        self.appels.append(("chercher", mail))
        return {"id": self.existants[mail]} if mail in self.existants else None

    def inviter(self, mail, nom):
        self.n += 1
        self.appels.append(("inviter", mail, nom))
        return f"oid-{self.n}"

    def modifier(self, uid, profil):
        self.appels.append(("modifier", uid, profil.get("accountEnabled"), profil.get("jobTitle"), profil.get("employeeId")))

    def ajouter_au_groupe(self, uid):
        self.appels.append(("groupe+", uid))

    def retirer_du_groupe(self, uid):
        self.appels.append(("groupe-", uid))

    def definir_manager(self, uid, m):
        self.appels.append(("manager", uid, m))

    def retirer_manager(self, uid):
        self.appels.append(("manager-", uid))


class TestSynchroEntra(Base):
    def setUp(self):
        super().setUp()
        from RHEUROPE import synchro as SY
        self.SY = SY
        self.chef = SV.creer(self.store, fiche(matricule="EU001", email="chef.durand@accor.com", nom="Durand", prenom="Chef"),
                             self.admin, None)
        self.c = SV.creer(self.store, fiche(matricule="EU002", email="lea.petit@accor.com", nom="Petit", prenom="Lea",
                                            poste="RECEP", manager_id=self.chef["id"]), self.admin, None)
        for code in ("360learning", "expensya"):
            SY.enregistrer_config(self.store, code, {"mode": "desactive"}, self.admin)
        SY.enregistrer_config(self.store, "annuaire", {"mode": "actif"}, self.admin)

    def etat(self, cid):
        return self.SY.etats(self.store)[cid]["annuaire"]

    def test_invite_sans_mail_profil_groupe_et_manager(self):
        faux = FauxGraph(existants={"chef.durand@accor.com": "oid-chef"})
        self.SY.cycle(self.store, clients={"annuaire": faux})
        self.assertNotIn(("inviter", "chef.durand@accor.com", "Chef DURAND"), faux.appels)   # compte existant relié
        self.assertIn(("inviter", "lea.petit@accor.com", "Lea PETIT"), faux.appels)
        uid = self.etat(self.c["id"])["id_externe"]
        self.assertIn(("modifier", uid, True, "Réceptionniste", "EU002"), faux.appels)
        self.assertIn(("groupe+", uid), faux.appels)
        self.assertIn(("manager", uid, "oid-chef"), faux.appels)

    def test_depart_desactive_et_retire_du_groupe_puis_retour(self):
        faux = FauxGraph()
        self.SY.cycle(self.store, clients={"annuaire": faux})
        uid = self.etat(self.c["id"])["id_externe"]
        faux.appels.clear()
        SV.desactiver(self.store, self.c["id"], self.admin, None, (AUJ - timedelta(days=1)).isoformat(), "DEMISSION")
        self.SY.signaler(self.store, [self.c["id"]])
        self.SY.cycle(self.store, clients={"annuaire": faux})
        self.assertEqual(faux.appels, [("modifier", uid, False, None, None), ("groupe-", uid)])
        faux.appels.clear()
        SV.reactiver(self.store, self.c["id"], self.admin, None, {"type_contrat": "CDI", "date_fin": ""})
        self.SY.signaler(self.store, [self.c["id"]])
        self.SY.cycle(self.store, clients={"annuaire": faux})
        self.assertEqual([a[0] for a in faux.appels], ["modifier", "groupe+"])
        self.assertIs(faux.appels[0][2], True)

    def test_profil_envoye(self):
        from RHEUROPE import connecteur_entra as CE
        from RHEUROPE import referentiels as R
        p = CE.profil(SV.collaborateurs(self.store)[1], R.index(SV.refs(self.store)))
        self.assertEqual((p["companyName"], p["usageLocation"], p["officeLocation"], p["department"]),
                         ("Adagio", "FR", "Adagio Paris Test", "Réception"))
        self.assertNotIn("birthday", p)     # minimisation : ni date de naissance, ni sexe, ni contrat


if __name__ == "__main__":
    try:
        unittest.main(verbosity=1)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
