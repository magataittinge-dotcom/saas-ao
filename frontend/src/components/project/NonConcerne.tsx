import type { ReactNode } from 'react'
import type { ChecklistItem } from '@/types'
import { Bouton } from '@/components/ui/bouton'
import { MenuElement, MenuPoints } from '@/components/ui/menu'

// « Non concerné » (B2 §7 n°8) : une pièce conditionnelle (DC4 « le cas
// échéant », habilitation « si groupement »…) que l'entreprise écarte. Persisté
// et journalisé par le serveur (POST /checklist/{id}/non-concerne), réversible,
// et hors des comptes — comme dans le score du serveur.

export function estNonConcernee(item: Pick<ChecklistItem, 'status'>): boolean {
  return item.status === 'non_applicable'
}

/**
 * Le geste « Non concerné » : sur une ligne concernée il vit dans le menu « … » (il ne s'affiche pas sur chaque ligne) ;
 * sur une ligne écartée, « Je suis concerné » reste visible pour reprendre la pièce.
 */
export default function NonConcerneBouton({
  item, piece, onNonConcerne, onRetirer, children,
}: {
  item: Pick<ChecklistItem, 'status'>
  /** Le nom de la pièce, pour la lecture d'écran : plusieurs menus « … » se suivent. */
  piece: string
  onNonConcerne: (nonConcerne: boolean) => void
  /** Une pièce que l'entreprise a ajoutée : elle se retire de la liste, elle ne s'écarte pas. */
  onRetirer?: () => void
  /** Les autres gestes rares de la ligne (« Voir dans le dossier »…) : un menu à une seule entrée est un bouton caché. */
  children?: ReactNode
}) {
  if (estNonConcernee(item)) {
    return <Bouton variante="lien" className="shrink-0" aria-label={`Je suis concerné\u00a0: ${piece}`} onClick={() => onNonConcerne(false)}>Je suis concerné</Bouton>
  }
  return (
    <MenuPoints libelle={`Autres actions pour ${piece}`}>
      {children}
      {onRetirer
        ? <MenuElement onSelect={onRetirer}>Retirer de la liste</MenuElement>
        : <MenuElement onSelect={() => onNonConcerne(true)}>Non concerné pour cette pièce</MenuElement>}
    </MenuPoints>
  )
}
