"""Outils communs aux connecteurs de synchronisation (sans dépendance au portail)."""

import hashlib
import json
from datetime import datetime, timezone

# Langue de l'interface de l'outil selon le pays de l'établissement.
LANGUE_PAR_PAYS = {"FR": "fr", "BE": "fr", "LU": "fr", "DE": "de", "AT": "de", "CH": "de",
                   "IT": "it", "ES": "es", "NL": "nl", "PT": "pt", "PL": "pl"}
DEVISE_PAR_PAYS = {"GB": "GBP", "CH": "CHF", "HU": "HUF", "CZ": "CZK", "DK": "DKK", "PL": "PLN"}


def maintenant():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def empreinte(*elements):
    return hashlib.sha256(json.dumps(elements, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def resultat(e, actions, simulation, nouveau, uid, emp):
    """État après traitement d'une fiche (simulation : le plan est gardé, rien n'est marqué envoyé)."""
    if simulation:
        return {**e, "a_traiter": False, "statut": "simule", "plan": actions, "le": maintenant()}, actions
    return {**e, **nouveau, "a_traiter": False, "statut": "a_jour", "id_externe": uid, "empreinte": emp,
            "plan": None, "erreur": None, "le": maintenant(), "envoye_le": maintenant()}, actions


def deja_a_jour(e, emp):
    return e.get("empreinte") == emp and e.get("statut") == "a_jour"
