import { useState } from 'react'
import { EtatElement, SectionEtape } from '@/components/etape'
import { Bouton } from '@/components/ui/bouton'
import { Carte } from '@/components/ui/carte'
import { ChampNombre, GroupeChamp } from '@/components/ui/champ'
import {
  PAGES_MAX, choisirLongueur, depasseLeDossier, direLongueur, tropDeParties, type ChoixLongueur, type LimitePages,
} from '@/lib/longueurMemoire'
import type { SourcePlan } from '@/lib/planMemoire'
import { libelleSource } from './FichePartie'

/** Combien de pages le mémoire peut compter : ce que le dossier en dit, où, et le nombre que l'entreprise lui préfère. */
export default function LongueurPlan({ dossier, choix, parties, demandees, onChoisir, onVoirSource }: {
  dossier: LimitePages | null
  /** null : le mémoire suit le dossier. */
  choix: ChoixLongueur | null
  /** Combien le plan en garde. */
  parties: number
  /** Combien l'acheteur en demande. */
  demandees: number
  onChoisir: (choix: ChoixLongueur | null) => void
  onVoirSource: (source: SourcePlan) => void
}) {
  const [vide, setVide] = useState(false)      // effacé pour retaper : le nombre du dossier ne revient qu'en quittant le champ
  const source = dossier?.source
  const parChapitre = !!dossier?.chapitres?.length          // un nombre pour tout le mémoire n'y répondrait pas
  const trop = parChapitre ? null : tropDeParties(parties, (choix ?? dossier)?.pages, demandees)
  return (
    <SectionEtape titre="Longueur du mémoire">
      <Carte data-longueur="" className="flex flex-wrap items-start justify-between gap-x-6 gap-y-4">
        <div className="min-w-0 flex-1 basis-72 space-y-1">
          <p className="text-sm text-fg">{direLongueur(dossier, choix)}</p>
          {depasseLeDossier(dossier, choix) && <EtatElement etat="a-verifier" texte="Un mémoire trop long peut perdre des points, ou faire écarter l’offre." />}
          {trop && (trop.aFaire ? <EtatElement etat="a-verifier" texte={trop.texte} /> : <p className="text-sm text-fg-2">{trop.texte}</p>)}
          {dossier && (
            <p className="flex flex-wrap items-center gap-x-4 text-sm text-fg-2">
              {source && <span className="min-w-0 break-words">Source&nbsp;: {libelleSource(source)}</span>}
              {source?.document && <Bouton variante="lien" onClick={() => onVoirSource(source)}>Voir dans le dossier</Bouton>}
              {choix
                ? <Bouton variante="lien" onClick={() => onChoisir(null)}>Reprendre celle du dossier</Bouton>
                : <Bouton variante="lien" onClick={() => onChoisir({ pages: 0, dossier: dossier.pages })}>Ne pas en tenir compte</Bouton>}
            </p>
          )}
        </div>
        {!parChapitre && (
          <GroupeChamp libelle="Pages au plus" className="w-32">
            <ChampNombre
              valeur={vide ? null : choix ? choix.pages || null : dossier?.pages} min={1} max={PAGES_MAX} placeholder="Libre"
              onChange={(n) => { setVide(n === null); onChoisir(choisirLongueur(n, dossier)) }} onBlur={() => setVide(false)}
            />
          </GroupeChamp>
        )}
      </Carte>
    </SectionEtape>
  )
}
