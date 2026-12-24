import { useId, useState } from 'react'
import { Bouton } from '@/components/ui/bouton'
import { avecBarres, Champ, GroupeChamp } from '@/components/ui/champ'
import { Dialogue } from '@/components/ui/dialogue'
import { Message } from '@/components/ui/message'
import { annoncer } from '@/components/ui/toast'
import { useChangerRemise } from '@/hooks/useProject'
import { heureLisible, rappelReglement } from '@/lib/carteAO'
import { lireSaisieRemise, saisieDepuisRemise, type ErreursRemise, type ProjetRemise, type SaisieRemise } from '@/lib/dateDeRemise'
import { echeanceAO } from '@/lib/echeance'
import { messageErreur } from '@/lib/erreurs'

/**
 * La date de remise et son heure (facultative : sans elle, la fin du jour vaut), dans un dialogue dont le bouton porte
 * `form={id}`. Une saisie illisible est dite à la sortie du champ (DESIGN.md) ; « Enregistrer » et la touche Entrée relisent
 * ce qui est écrit à cet instant. Le contenu d'un dialogue est monté à chaque ouverture : la saisie repart de `depart`.
 */
export function FormulaireRemise({ id, libelle, depart, projet, envoi, onFait }: {
  id: string
  libelle: string
  depart: SaisieRemise
  /** Sa date, quand le dossier en donne une autre que la date suivie, est rappelée et se reprend d'un clic. */
  projet?: Pick<ProjetRemise, 'echeance_dossier' | 'infos_marche'>
  envoi: ReturnType<typeof useChangerRemise>
  onFait: () => void
}) {
  const [saisie, setSaisie] = useState(depart)
  const [erreurs, setErreurs] = useState<ErreursRemise>({})
  const [panne, setPanne] = useState<string | null>(null)
  const dossier = projet?.echeance_dossier
  const changer = (s: SaisieRemise) => { setSaisie(s); setErreurs({}) }
  const quitter = (champ: keyof SaisieRemise) => {
    const lue = lireSaisieRemise(saisie)
    if (saisie[champ].trim() && 'erreurs' in lue) setErreurs((e) => ({ ...e, [champ]: lue.erreurs[champ] }))
  }

  const enregistrer = () => {
    setPanne(null)
    const lue = lireSaisieRemise(saisie)
    if ('erreurs' in lue) return setErreurs(lue.erreurs)
    return envoi.mutate(lue.remise, {
      onSuccess: () => { annoncer('La date de remise est enregistrée.', 'succes'); onFait() },
      onError: async (err) => setPanne(await messageErreur(err, 'La date n’a pas pu être enregistrée. Réessayez dans un instant.')),
    })
  }

  return (
    <form id={id} noValidate className="grid gap-3" onSubmit={(e) => { e.preventDefault(); enregistrer() }}>
      <div className="grid grid-cols-[minmax(0,3fr)_minmax(0,2fr)] gap-3">
        <GroupeChamp libelle={libelle} erreur={erreurs.date}>
          <Champ className="chiffres" inputMode="numeric" autoComplete="off" placeholder="jj/mm/aaaa" maxLength={10} disabled={envoi.isPending}
            value={saisie.date} onBlur={() => quitter('date')} onChange={(e) => changer({ ...saisie, date: avecBarres(e.target.value, saisie.date) })} />
        </GroupeChamp>
        <GroupeChamp libelle="Heure" facultatif erreur={erreurs.heure}>
          <Champ className="chiffres" inputMode="numeric" autoComplete="off" placeholder="12h00" maxLength={7} disabled={envoi.isPending}
            value={saisie.heure} onBlur={() => quitter('heure')} onChange={(e) => changer({ ...saisie, heure: e.target.value })} />
        </GroupeChamp>
      </div>
      {dossier && (
        <div className="grid justify-items-start gap-1 text-sm text-fg-2">
          <p className="break-words">{heureLisible(rappelReglement(dossier, projet?.infos_marche))}</p>
          <Bouton variante="lien" disabled={envoi.isPending} onClick={() => changer(saisieDepuisRemise(dossier))}>Reprendre cette date</Bouton>
        </div>
      )}
      <p className="text-xs text-fg-3">Le calendrier, la fiche de décision et les alertes suivent cette date.</p>
      {panne && <Message ton="erreur">{panne}</Message>}
    </form>
  )
}

/** « Modifier la date de remise » : ouvert par le crayon à côté de la remise, sur la page de l'AO. Rien ne part avant « Enregistrer ». */
export function ModifierDateRemise({ projet, ouvert, onOuvert }: { projet: ProjetRemise; ouvert: boolean; onOuvert: (ouvert: boolean) => void }) {
  const idFormulaire = useId()
  const envoi = useChangerRemise(projet.id)
  const suivie = echeanceAO(projet)
  return (
    <Dialogue ouvert={ouvert} onOuvert={(o) => { if (!envoi.isPending) onOuvert(o) }} taille="petit"
      titre={suivie ? 'Modifier la date de remise' : 'Indiquer la date de remise'} description={projet.name}
      actions={<>
        <Bouton onClick={() => onOuvert(false)} disabled={envoi.isPending}>Annuler</Bouton>
        <Bouton variante="principal" type="submit" form={idFormulaire} enCours={envoi.isPending} libelleEnCours="Enregistrement…">Enregistrer</Bouton>
      </>}>
      <FormulaireRemise id={idFormulaire} libelle="Date de remise" depart={saisieDepuisRemise(suivie)} projet={projet}
        envoi={envoi} onFait={() => onOuvert(false)} />
    </Dialogue>
  )
}
