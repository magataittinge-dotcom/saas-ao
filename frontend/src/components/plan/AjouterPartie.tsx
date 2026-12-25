import { useState } from 'react'
import { Plus } from 'lucide-react'
import { SectionEtape } from '@/components/etape'
import { Bouton } from '@/components/ui/bouton'
import { Champ, GroupeChamp } from '@/components/ui/champ'
import { ListeDeroulante, type OptionListe } from '@/components/ui/liste-deroulante'
import { MAX_PARTIES, MAX_TITRE, NOUVEAU_CHAPITRE } from '@/lib/planMemoire'
import { cn } from '@/lib/utils'

/** Ajouter une partie de plus, à la fin d'une partie A, B ou C, d'un chapitre, ou dans un chapitre nouveau. */
export default function AjouterPartie({ ou, chapitres, complet, onAjouter }: {
  /** Où elle peut aller ; proposée d'abord, la fin du plan tel qu'il est. */
  ou: readonly OptionListe[]
  /** Le plan est rangé en chapitres, pas en parties A, B et C. */
  chapitres: boolean
  complet: boolean
  onAjouter: (ou: string, titre: string) => void
}) {
  const [titre, setTitre] = useState('')
  const [choix, setChoix] = useState<string | null>(null)
  const existants = ou.filter((o) => o.valeur !== NOUVEAU_CHAPITRE)
  const place = ou.find((o) => o.valeur === choix) ?? existants[existants.length - 1]
  const pret = titre.trim() !== '' && !complet
  return (
    <SectionEtape
      titre="Ajouter une partie"
      description={complet
        ? `Le plan compte ${MAX_PARTIES} parties, le plus qu’il peut porter\u00a0: retirez-en une pour en ajouter une autre.`
        : `Une partie de plus, ${chapitres ? 'dans un chapitre du plan ou dans un nouveau' : 'rattachée à la partie A, B ou C'}. Vous la renseignez ensuite dans sa fiche.`}
    >
      <form
        className={cn('grid items-end gap-3', chapitres ? 'sm:grid-cols-[minmax(0,1fr)_minmax(0,20rem)_auto]' : 'sm:grid-cols-[minmax(0,1fr)_10rem_auto]')}
        onSubmit={(e) => {
          e.preventDefault()
          if (!pret) return
          onAjouter(place.valeur, titre)
          setTitre('')
          if (place.valeur === NOUVEAU_CHAPITRE) setChoix(null)      // la suivante va dans ce chapitre, pas dans un autre encore
        }}
      >
        <GroupeChamp libelle="Titre de la nouvelle partie">
          <Champ value={titre} maxLength={MAX_TITRE} onChange={(e) => setTitre(e.target.value)} placeholder="Par exemple&nbsp;: Suivi de chantier connecté" />
        </GroupeChamp>
        <GroupeChamp libelle={chapitres ? 'Dans le chapitre' : 'Rattachée à la'}>
          <ListeDeroulante valeur={place.valeur} onChange={setChoix} options={ou} />
        </GroupeChamp>
        <Bouton type="submit" variante="secondaire" disabled={!pret}>
          <Plus aria-hidden /> Ajouter
        </Bouton>
      </form>
    </SectionEtape>
  )
}
