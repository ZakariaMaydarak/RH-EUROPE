"""
Contrôle des traductions du front : liste les textes passés à t() / tn() (et les
tables de libellés traduites par t(variable)) absents de front/src/traductions.js,
puis les clés de traductions.js qui ne servent plus.

Usage (depuis la racine du dépôt) :  python outils/verifier-traductions.py
Code de sortie 1 s'il manque des traductions.
"""
import io
import os
import re
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(RACINE, "front", "src")
CHAINE = r"""('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")"""
# Libellés d'actions renvoyés par le serveur (routes.ACTIONS) et traduits par le front.
ACTIONS_SERVEUR = {"Création", "Modification", "Désactivation", "Sortie programmée", "Désactivation automatique",
                   "Réactivation", "Effacement RGPD", "Référentiel", "Paramètres", "Utilisateur", "Export",
                   "Synchronisation"}


def litteral(s):
    return s[1:-1].replace("\\'", "'").replace('\\"', '"')


cles = set(ACTIONS_SERVEUR)
for racine, _, fichiers in os.walk(SRC):
    for nom in fichiers:
        if not nom.endswith((".js", ".jsx")) or nom in ("traductions.js", "i18n.js"):
            continue
        texte = io.open(os.path.join(racine, nom), encoding="utf-8").read()
        trouves = [m.group(1) for m in re.finditer(r"\bt\(\s*" + CHAINE, texte)]
        for m in re.finditer(r"\btn\([^,]+,\s*" + CHAINE + r"\s*,\s*" + CHAINE, texte):
            trouves += [m.group(1), m.group(2)]
        trouves += [m.group(1) for m in re.finditer(r"(?:libelle|titre|section):\s*" + CHAINE, texte)]
        # Tables de libellés traduits par t(variable) :
        #   valeurs simples        : LIBELLES, CHAMPS, TITRES, *_SYNCHRO = { cle: 'Libellé' }
        #   [libellé, ton]         : ACTIONS, STATUTS_SYNCHRO = { cle: ['Libellé', 'ton'] }
        #   [code, libellé, aide]  : MODES = [ ['code', 'Libellé', 'Aide'] ]
        for bloc in re.finditer(r"const (?:LIBELLES|CHAMPS|TITRES|CHAMPS_SYNCHRO|ACTIONS_SYNCHRO) = \{(.*?)\n\}", texte, re.S):
            trouves += [m.group(1) for m in re.finditer(r":\s*" + CHAINE, bloc.group(1))]
        for bloc in re.finditer(r"const (?:ACTIONS|STATUTS_SYNCHRO) = \{(.*?)\n\}", texte, re.S):
            trouves += [m.group(1) for m in re.finditer(r"\[\s*" + CHAINE, bloc.group(1))]
        for bloc in re.finditer(r"const MODES = \[(.*?)\n\]", texte, re.S):
            for m in re.finditer(r"\[\s*'[a-z_]+',\s*" + CHAINE + r",\s*" + CHAINE, bloc.group(1)):
                trouves += [m.group(1), m.group(2)]
        cles |= {litteral(c) for c in trouves if len(c) > 2}

dico = io.open(os.path.join(SRC, "traductions.js"), encoding="utf-8").read()
presentes = {litteral(m.group(1)) for m in re.finditer(r"^\s*" + CHAINE + r"\s*:", dico, re.M)}
manquantes, inutiles = sorted(cles - presentes), sorted(presentes - cles)
print(f"{len(cles)} textes, {len(manquantes)} sans traduction, {len(inutiles)} traductions inutilisées")
for c in manquantes:
    print("MANQUANTE :", c)
for c in inutiles:
    print("INUTILE   :", c)
sys.exit(1 if manquantes else 0)
