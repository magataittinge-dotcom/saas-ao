import { espacesFr } from '@/lib/espacesFr'
import type { SourceFait } from '@/types'

/** Les prestations supplémentaires, ou les variantes, que le règlement impose de chiffrer (`services/prestations_supplementaires.py`), réduites au lot ouvert. */
export interface PrestationsImposees {
  prestations: { code: string; nom: string | null; lot: string | null }[]
  /** Le règlement écarte l'offre qui n'y répond pas. */
  ecartee: boolean
}
export interface ChampPrestations { value: PrestationsImposees | null; source: SourceFait | null }

/** Ce que l'écran en dit ; rien quand le règlement n'en impose pas. Un fait du règlement, jamais un avis sur leur prix. */
export function prestationsImposees(champ: ChampPrestations | null | undefined): { valeur: string; precision?: string; source: SourceFait | null } | null {
  const imposees = champ?.value
  if (!imposees) return null
  const citees = imposees.prestations.map(({ code, nom }) => (!nom ? code : code === 'Variante exigée' ? nom : `${code} (${nom})`)).join(', ')
  return {
    valeur: citees ? `À chiffrer dans votre offre\u00a0: ${espacesFr(citees)}.` : 'Votre offre doit les chiffrer.',
    precision: imposees.ecartee ? 'Le règlement écarte une offre qui n’y répond pas.' : undefined, source: champ.source,
  }
}
