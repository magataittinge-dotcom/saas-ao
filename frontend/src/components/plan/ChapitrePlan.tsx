import { useId, type ReactNode } from 'react'
import { EtatElement } from '@/components/etape'
import { Carte } from '@/components/ui/carte'
import { ChampTitre } from '@/components/ui/champ'
import { MAX_TITRE, type DemandePlan, type SourcePlan } from '@/lib/planMemoire'
import { ligneDemande } from './demandePar'

/**
 * Un chapitre du plan de l'acheteur : son numéro et son titre, ceux que portera le mémoire, l'endroit où l'acheteur le demande ou le note, et ses
 * parties en rangées dans une carte. Le titre se modifie en place. Ni menu, ni flèches : l'ordre des chapitres est celui de l'acheteur.
 */
export default function ChapitrePlan({ numero, titre, demande, citee, pages, ajoute, nombre, description, onRenommer, onEntree, onVoirSource, children }: {
  numero: string
  titre: string
  /** Ce que l'acheteur y demande, ou y note ; null pour un chapitre ajouté, ou une rubrique que le dossier n'a plus. */
  demande: DemandePlan | null
  /** La pièce qui donne le plan, déjà nommée en tête de l'écran. */
  citee?: string | null
  /** « 2 pages au plus » : la longueur que l'acheteur lui fixe. */
  pages?: string | null
  /** L'entreprise a ajouté ce chapitre. */
  ajoute: boolean
  nombre: number
  description?: ReactNode
  onRenommer: (titre: string) => void
  /** La saisie du titre commence. */
  onEntree: () => void
  onVoirSource: (source: SourcePlan) => void
  children: ReactNode
}) {
  const id = useId()
  const ligne = demande && ligneDemande(demande, onVoirSource, citee)
  return (
    <section aria-labelledby={id} data-section-etape="" className="space-y-3">
      <h2 id={id} className="sr-only">Chapitre {numero}&nbsp;: {titre}</h2>
      {description && <p className="text-sm text-fg-2">{description}</p>}
      <div>
        <div className="flex items-start gap-x-2">
          <span aria-hidden className="chiffres shrink-0 py-2.5 text-lg font-semibold leading-6 text-fg">{numero}.</span>
          <ChampTitre
            valeur={titre} onChange={onRenommer} onFocus={onEntree} maxLength={MAX_TITRE} aria-label={`Titre du chapitre ${numero}`}
            className="-ml-1 text-lg"
          />
          {nombre > 1 && <span className="chiffres shrink-0 py-2.5 text-sm leading-6 text-fg-3">{nombre} parties</span>}
        </div>
        {ligne && <EtatElement etat="pret" source={ligne.source} texte={pages ? `${ligne.texte}, ${pages}` : ligne.texte} />}
        {ajoute && <p className="text-sm text-fg-2">Chapitre ajouté par vous.</p>}
      </div>
      <Carte sansMarge>
        <ul aria-label={titre}>{children}</ul>
      </Carte>
    </section>
  )
}
