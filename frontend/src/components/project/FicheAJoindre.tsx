import { Link } from 'react-router-dom'
import { Bouton } from '@/components/ui/bouton'
import { lienFiche } from '@/lib/fiche'
import type { FicheDuDossier } from '@/lib/fichesDuDossier'

interface Props {
  fiche: FicheDuDossier
  /** Rien du type demandé au coffre-fort : joindre la fiche est LE geste du dialogue. */
  principal: boolean
  disabled: boolean
  enCours: boolean
  onJoindre: () => void
}

/** La pièce demandée est déjà dans le profil : sa fiche se joint d'ici, et se regarde avant. */
export default function FicheAJoindre({ fiche, principal, disabled, enCours, onJoindre }: Props) {
  return (
    <section className="grid gap-1.5">
      <h3 className="text-sm font-medium text-fg-2">Depuis Mon entreprise</h3>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-bord py-2.5">
        <div className="grid min-w-0 flex-1 basis-48 gap-1">
          <p className="break-words text-sm font-medium text-fg">{fiche.nom}</p>
          <p className="text-xs text-fg-3">
            {fiche.contenu} <Link to={lienFiche(fiche.rubrique)} className="whitespace-nowrap font-medium text-fg underline underline-offset-2">Voir la fiche</Link>
          </p>
        </div>
        <Bouton variante={principal ? 'principal' : 'secondaire'} className="shrink-0" disabled={disabled} enCours={enCours} libelleEnCours="Fabrication du PDF…" onClick={onJoindre}>
          Joindre la fiche
        </Bouton>
      </div>
    </section>
  )
}
