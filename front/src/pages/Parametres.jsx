import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { Bandeau, Bouton, Champ, Chargement, EnTetePage, Icone } from '../composants.jsx'
import { useT } from '../i18n.js'

export default function Parametres({ notifier }) {
  const { t, dateHeure } = useT()
  const [v, setV] = useState(null)
  const [erreurs, setErreurs] = useState({})
  const [enCours, setEnCours] = useState(false)
  const [auto, setAuto] = useState(null)

  const chargerAuto = () => api('automatisation').then(setAuto).catch(() => {})
  useEffect(() => {
    api('parametres').then((p) => setV({ domaines: p.domaines_email.join(', ') })).catch((e) => setErreurs({ general: e.message }))
    chargerAuto()
  }, [])

  if (!v) return erreurs.general ? <Bandeau ton="danger">{erreurs.general}</Bandeau> : <Chargement />

  const enregistrer = async () => {
    setEnCours(true); setErreurs({})
    try {
      await api('parametres', { method: 'PUT', body: {
        domaines_email: v.domaines.split(/[,;\s]+/).filter(Boolean),
      } })
      notifier(t('Paramètres enregistrés.'))
    } catch (e) { setErreurs(e.corps?.erreurs || { general: e.message }) }
    finally { setEnCours(false) }
  }
  const lancer = async () => {
    try { const r = await api('automatisation/lancer', { method: 'POST' }); notifier(t('{n} collaborateur(s) désactivé(s).', { n: r.desactives })); chargerAuto() }
    catch (e) { notifier(e.message, 'alerte') }
  }

  return (
    <>
      <EnTetePage titre={t('Paramètres')} sousTitre={t('Règles de contrôle et automatisations')} />
      {erreurs.general && <Bandeau ton="danger">{erreurs.general}</Bandeau>}
      <section className="carte">
        <h2 className="carte-titre">{t('Adresses e-mail')}</h2>
        <Champ id="p-domaines" label={t('Domaines autorisés')} requis erreur={erreurs.domaines_email}
          aide={t('Séparés par des virgules. Les sous-domaines sont acceptés (ex. accor.com autorise fr.accor.com).')}>
          <input id="p-domaines" type="text" value={v.domaines} onChange={(e) => setV({ ...v, domaines: e.target.value })} />
        </Champ>
        <div className="barre-enregistrer"><span className="espace" />
          <Bouton icone="valide" chargement={enCours} onClick={enregistrer}>{t('Enregistrer')}</Bouton></div>
      </section>
      <section className="carte">
        <h2 className="carte-titre"><Icone nom="sablier" />{t('Désactivation automatique')}</h2>
        <p>{t('Chaque jour à {heure} (heure de Paris), les collaborateurs actifs dont la date de fin de contrat est dépassée passent au statut inactif (motif « Fin de contrat » sauf motif déjà renseigné). Un rattrapage a lieu au démarrage du serveur.', { heure: auto?.heure || '01:05' })}</p>
        {auto && (
          <p className="discret">
            {auto.active ? t('Planification active.') : t('Planification inactive sur ce serveur.')}{' '}
            {auto.dernier_passage
              ? t('Dernier passage : {date} — {n} désactivation(s).', { date: dateHeure(auto.dernier_passage.le), n: auto.dernier_passage.desactives })
              : t('Aucun passage enregistré.')}
          </p>
        )}
        <Bouton variante="secondaire" icone="reactiver" onClick={lancer}>{t('Lancer maintenant')}</Bouton>
      </section>
    </>
  )
}
