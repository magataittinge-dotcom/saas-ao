import { espacesFr } from '@/lib/espacesFr'
import type { SourceFait } from '@/types'

/** Les prestations supplémentaires, ou les variantes, que le règlement impose de chiffrer (`services/prestations_supplementaires.py`), réduites au lot ouvert. */
export interface PrestationsImposees {
  prestations: { code: string; nom: string | null; lot: string | null }[]
  /** Le règlement écarte l'offre qui n'y répond pas. */
  ecartee: boolean
  /** Des options que le règlement liste sans les imposer : il dit que l’offre vaut sans elles. */
  libres?: boolean
}
export interface ChampPrestations { value: PrestationsImposees | null; source: SourceFait | null }

const enumerees = ({ prestations }: PrestationsImposees) =>
  prestations.map(({ code, nom }) => (!nom ? code : code === 'Variante exigée' || code === 'Option' ? nom : `${code} (${nom})`)).join(', ')

/** Ce que l'écran en dit ; rien quand le règlement n'en impose pas. Un fait du règlement, jamais un avis sur leur prix. */
export function prestationsImposees(champ: ChampPrestations | null | undefined): { valeur: string; precision?: string; source: SourceFait | null } | null {
  const imposees = champ?.value
  if (!imposees) return null
  const citees = enumerees(imposees)
  return {
    valeur: citees ? `À chiffrer dans votre offre\u00a0: ${espacesFr(citees)}.` : 'Votre offre doit les chiffrer.',
    precision: imposees.ecartee ? 'Le règlement écarte une offre qui n’y répond pas.' : undefined, source: champ.source,
  }
}

/** Les options que le règlement prévoit pour ce lot, et ce qu'il dit d'une offre qui n'y répond pas. */
export function optionsPrevues(champ: ChampPrestations | null | undefined): { valeur: string; precision?: string; source: SourceFait | null } | null {
  const prevues = champ?.value
  if (!champ || !prevues?.prestations.length) return null
  return {
    valeur: `À chiffrer à part\u00a0: ${espacesFr(enumerees(prevues))}.`,
    precision: prevues.libres ? 'D’après le règlement, une offre qui n’y répond pas reste valable.' : undefined, source: champ.source,
  }
}
