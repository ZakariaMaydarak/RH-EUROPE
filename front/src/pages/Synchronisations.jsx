import { useCallback, useEffect, useState } from 'react'
import { api } from '../api.js'
import { Badge, Bandeau, Bouton, Champ, Chargement, EnTetePage, Icone, Vide } from '../composants.jsx'
import { useT } from '../i18n.js'

export const STATUTS_SYNCHRO = {
  a_jour: ['À jour', 'succes'], simule: ['Simulé', 'info'], a_traiter: ['En attente', 'neutre'],
  incomplet: ['Fiche incomplète', 'alerte'], erreur: ['Erreur', 'danger'], hors_pilote: ['Hors pilote', 'neutre'],
}
export const ACTIONS_SYNCHRO = {
  creation: 'Création', mise_a_jour: 'Mise à jour', suppression: 'Suppression', restauration: 'Restauration',
  liaison: 'Liaison à un compte existant', manager_ajoute: 'Manager ajouté', manager_retire: 'Manager retiré',
  groupe_ajoute: 'Ajout au groupe', groupe_retire: 'Retrait du groupe',
}
export const CHAMPS_SYNCHRO = {
  nom: 'Nom', prenom: 'Prénom', matricule: 'Matricule', sexe: 'Sexe', email: 'Adresse e-mail Accor',
  date_naissance: 'Date de naissance', date_debut: 'Date de début de contrat', date_fin: 'Date de fin de contrat',
  type_contrat: 'Type de contrat', service: 'Service', etablissement: 'Établissement', poste: 'Poste', manager_id: 'Manager',
}
const MODES = [
  ['desactive', 'Désactivé', 'Rien n\'est calculé ni envoyé.'],
  ['simulation', 'Simulation', 'Le plan d\'envoi est calculé et affiché ; rien n\'est envoyé.'],
  ['pilote', 'Pilote', 'Seuls les matricules listés sont envoyés (test sur un utilisateur).'],
  ['actif', 'Actif', 'Toutes les fiches complètes sont envoyées.'],
]

export function StatutSynchro({ statut }) {
  const { t } = useT()
  const [lib, ton] = STATUTS_SYNCHRO[statut] || ['En attente', 'neutre']
  return <Badge ton={ton}>{t(lib)}</Badge>
}

function Outil({ o, notifier, recharger }) {
  const { t, tn, dateHeure } = useT()
  const [mode, setMode] = useState(o.mode)
  const [pilote, setPilote] = useState(o.pilote.join(', '))
  const [invitation, setInvitation] = useState(o.invitation)
  const [enCours, setEnCours] = useState(null)
  const [erreur, setErreur] = useState(null)
  const [deplie, setDeplie] = useState(null)
  const modifie = mode !== o.mode || pilote !== o.pilote.join(', ') || invitation !== o.invitation

  if (!o.branche) {
    return (
      <section className="carte">
        <h2 className="carte-titre"><Icone nom="reactiver" />{o.nom}<Badge ton="neutre">{t('Non branché')}</Badge></h2>
        <p className="discret">{o.raison}</p>
      </section>
    )
  }
  const conf = o.configuration || { variables: [] }
  const configure = conf.variables.every((v) => v.present)

  const enregistrer = async () => {
    if (mode === 'actif' && !window.confirm(t('Activer l\'envoi de toutes les fiches complètes vers {outil} ?', { outil: o.nom }))) return
    setEnCours('enregistrer'); setErreur(null)
    try {
      await api(`synchronisations/${o.code}`, { method: 'PUT', body: { mode, invitation, pilote: pilote.split(/[,;\s]+/).filter(Boolean) } })
      notifier(t('Réglages enregistrés.')); recharger()
    } catch (e) { setErreur(e.message) } finally { setEnCours(null) }
  }
  const tester = async () => {
    setEnCours('tester'); setErreur(null)
    try {
      const r = await api(`synchronisations/${o.code}/tester`, { method: 'POST' })
      r.ok ? notifier(t('Connexion à {outil} réussie.', { outil: o.nom })) : setErreur(r.message)
    } catch (e) { setErreur(e.message) } finally { setEnCours(null) }
  }
  const lancer = async (tout) => {
    setEnCours(tout ? 'tout' : 'lancer'); setErreur(null)
    try {
      const r = await api('synchronisations/lancer', { method: 'POST', body: { tout } })
      const res = r.outils?.[o.code]
      if (r.ok === false) setErreur(r.message)
      else if (res?.erreur) setErreur(res.erreur)
      else notifier(t('Synchronisation terminée : {envoyes} envoyée(s), {simules} simulée(s), {erreurs} en erreur.',
        { envoyes: res?.envoyes || 0, simules: res?.simules || 0, erreurs: res?.erreurs || 0 }))
      recharger()
    } catch (e) { setErreur(e.message) } finally { setEnCours(null) }
  }

  return (
    <section className="carte">
      <h2 className="carte-titre"><Icone nom="reactiver" />{o.nom}</h2>
      {erreur && <Bandeau ton="danger">{erreur}</Bandeau>}
      <div className="synchro-config">
        <div>
          <h3 className="sous-titre-carte">{t('Identifiants (paramètres du serveur)')}</h3>
          <ul className="liste-verifs">
            {conf.variables.map((v) => (
              <li key={v.nom}><Icone nom={v.present ? 'valide' : 'erreur'} taille={16} className={v.present ? 'ok' : 'ko'} /><code>{v.nom}</code>
                <span className="discret">{v.present ? t('renseigné') : t('absent')}</span></li>
            ))}
          </ul>
          <p className="discret">{t('Serveur : {url}', { url: conf.base_url })}. {t('Les valeurs ne sont jamais affichées.')}</p>
          <Bouton variante="secondaire" icone="valide" onClick={tester} chargement={enCours === 'tester'} disabled={!configure}>
            {t('Tester la connexion')}</Bouton>
        </div>
        <fieldset className="choix">
          <legend>{t('Mode d\'envoi')}</legend>
          <div className="modes">
            {MODES.map(([code, lib, aide]) => (
              <label key={code} className={`mode ${mode === code ? 'coche' : ''}`}>
                <input type="radio" name={`mode-${o.code}`} checked={mode === code} onChange={() => setMode(code)} />
                <span><strong>{t(lib)}</strong><span className="discret">{t(aide)}</span></span>
              </label>
            ))}
          </div>
          {mode === 'pilote' && (
            <Champ id={`pilote-${o.code}`} label={t('Matricules du pilote')} requis aide={t('Séparés par des virgules. Seules ces fiches sont envoyées.')}>
              <input id={`pilote-${o.code}`} type="text" className="mono" value={pilote} onChange={(e) => setPilote(e.target.value.toUpperCase())} />
            </Champ>
          )}
          {o.invitation_possible && (
            <label className="case">
              <input type="checkbox" checked={invitation} onChange={(e) => setInvitation(e.target.checked)} />
              {t('Envoyer l\'e-mail d\'invitation de {outil} à la création du compte', { outil: o.nom })}
            </label>
          )}
          <div className="barre-enregistrer"><span className="espace" />
            <Bouton icone="valide" disabled={!modifie} chargement={enCours === 'enregistrer'} onClick={enregistrer}>{t('Enregistrer')}</Bouton></div>
        </fieldset>
      </div>

      <div className="synchro-actions">
        <div className="puces">
          {Object.entries(o.statuts).map(([s, n]) => <span key={s}><StatutSynchro statut={s} /> <strong>{n}</strong></span>)}
          {!Object.keys(o.statuts).length && <span className="discret">{t('Aucune fiche examinée pour le moment.')}</span>}
        </div>
        <div className="entete-actions">
          <Bouton variante="secondaire" icone="reactiver" onClick={() => lancer(false)} chargement={enCours === 'lancer'} disabled={o.mode === 'desactive'}>
            {t('Synchroniser maintenant')}</Bouton>
          <Bouton variante="secondaire" icone="qualite" onClick={() => lancer(true)} chargement={enCours === 'tout'} disabled={o.mode === 'desactive'}>
            {t('Contrôle complet')}</Bouton>
        </div>
      </div>

      {o.lignes.length > 0 && (
        <div className="defilement-tableau">
          <table className="tableau">
            <thead><tr><th scope="col">{t('Collaborateur')}</th><th scope="col">{t('Établissement')}</th><th scope="col">{t('Statut')}</th><th scope="col">{t('Détail')}</th><th scope="col">{t('Date')}</th></tr></thead>
            <tbody>
              {o.lignes.map((l, i) => (
                <tr key={l.id}>
                  <td><a href={`#/collaborateurs/${l.id}`}>{l.prenom} {l.nom}</a><div className="discret mono">{l.matricule}</div></td>
                  <td>{l.etablissement_nom || l.etablissement}</td>
                  <td><StatutSynchro statut={l.statut} /></td>
                  <td className="detail-synchro">
                    {l.erreur && <span className="texte-erreur">{l.erreur}</span>}
                    {l.manquants?.length > 0 && <span>{t('À compléter : {champs}', { champs: l.manquants.map((c) => t(CHAMPS_SYNCHRO[c] || c)).join(', ') })}</span>}
                    {l.plan?.length > 0 && (deplie === i
                      ? <ul className="changements">{l.plan.map((a, j) => <li key={j}><strong>{t(ACTIONS_SYNCHRO[a.action] || a.action)}</strong> — <code>{a.detail}</code>
                        {a.donnees && <pre className="donnees">{JSON.stringify(a.donnees, null, 1)}</pre>}</li>)}</ul>
                      : <button type="button" className="bouton bouton-lien" onClick={() => setDeplie(i)}>
                        {tn(l.plan.length, 'Voir l\'appel prévu ({n})', 'Voir les appels prévus ({n})')}</button>)}
                    {l.statut === 'a_jour' && l.id_externe && <span className="discret">{t('Identifiant {outil} : {id}', { outil: o.nom, id: l.id_externe })}</span>}
                  </td>
                  <td className="nowrap">{dateHeure(l.le)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

export default function Synchronisations({ refs, notifier }) {
  const { t, dateHeure, nomRef } = useT()
  const [donnees, setDonnees] = useState(null)
  const [erreur, setErreur] = useState(null)
  const charger = useCallback(() => api('synchronisations').then(setDonnees).catch((e) => setErreur(e.message)), [])
  useEffect(() => { charger() }, [charger])

  if (erreur) return <Bandeau ton="danger">{erreur}</Bandeau>
  if (!donnees) return <Chargement />
  const nomEtab = (code) => nomRef(refs.etablissements.find((e) => e.code === code)) || code
  const noms = Object.fromEntries(donnees.outils.map((o) => [o.code, o.nom]))
  const outils = donnees.outils.map((o) => ({ ...o, lignes: o.lignes.map((l) => ({ ...l, etablissement_nom: nomEtab(l.etablissement) })) }))

  return (
    <>
      <EnTetePage titre={t('Synchronisations')} sousTitre={t('Alimentation automatique des outils Adagio à partir des fiches HR EUROPE')} />
      <Bandeau ton="info">
        {t('Seules les fiches complètes et sans erreur sont envoyées. Les fiches modifiées partent toutes les {n} minutes, avec un contrôle complet chaque nuit. Une sortie supprime le compte de façon réversible ; un retour le restaure.', { n: donnees.intervalle_minutes })}
      </Bandeau>
      {donnees.en_cours && <Bandeau ton="alerte">{t('Synchronisation en cours depuis {date}.', { date: dateHeure(donnees.en_cours) })}</Bandeau>}
      {outils.map((o) => <Outil key={o.code + o.mode + o.pilote.join()} o={o} notifier={notifier} recharger={charger} />)}
      <section className="carte">
        <h2 className="carte-titre"><Icone nom="historique" />{t('Derniers passages')}</h2>
        {donnees.cycles.length === 0 ? <Vide icone="historique" titre={t('Aucun passage pour le moment')} /> : (
          <ul className="liste-simple">
            {donnees.cycles.map((c, i) => (
              <li key={i} className="passage"><span>{dateHeure(c.debut)}</span>
                <span>{Object.entries(c.outils || {}).map(([code, r]) => (
                  <span key={code} className="passage-outil"><strong>{noms[code] || code}</strong> : {r.erreur || t('{envoyes} envoyée(s) · {simules} simulée(s) · {incomplets} incomplète(s) · {erreurs} en erreur',
                    { envoyes: r.envoyes || 0, simules: r.simules || 0, incomplets: r.incomplets || 0, erreurs: r.erreurs || 0 })}</span>
                ))}{!Object.keys(c.outils || {}).length && <span className="discret">{c.message || '—'}</span>}</span></li>
            ))}
          </ul>
        )}
      </section>
    </>
  )
}
