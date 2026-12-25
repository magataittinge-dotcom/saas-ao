// La longueur du mémoire face à celle que le dossier admet. Le serveur compte les pages du Word (services/pages_memoire.py), lit la
// limite dans les pièces (services/limite_pages.py) et dit quand elle est dépassée ; ici, seulement les mots, les mêmes partout.
import type { CarteResume } from '@/components/etape/BandeResume'
import { ETAT_A_VERIFIER, ETAT_PRET, sourceDeCarte, type SourcePlan } from '@/lib/planMemoire'

export interface LimitePages {
  pages: number
  /** Une longueur conseillée, pas une limite. */
  conseil: boolean
  /** « hors page de garde et sommaire, annexes comprises » ; vide quand le dossier n'en dit rien. */
  precision: string
  source: SourcePlan | null
}

export interface LongueurMemoire {
  /** Toutes les pages du Word. */
  pages: number
  /** Celles que l'acheteur compte : sa limite laisse parfois de côté la page de garde ou le sommaire. */
  pages_comptees: number
  limite_pages: LimitePages | null
  /** « 25 pages pour 20 au plus » ; null quand le mémoire tient dans la limite. */
  depassement: string | null
}

const LIBELLE = 'Longueur'
/** Ce que Synorix a lu, pas ce que le dossier ne fixerait pas. */
const SANS_LIMITE = 'Aucune limite de pages relevée dans le dossier.'

export const nbPages = (n: number): string => `${n} page${n > 1 ? 's' : ''}`

/** « Limite du dossier : 20 pages. », ou « 19 pages pour 20 au plus, hors page de garde. » quand l'acheteur ne compte pas toutes celles du Word. */
export function phraseLongueur({ pages, pages_comptees, limite_pages, depassement }: LongueurMemoire): string {
  if (depassement) return `${depassement}.`
  if (!limite_pages) return SANS_LIMITE
  const { conseil, precision, pages: admises } = limite_pages
  const debut = pages_comptees !== pages
    ? `${nbPages(pages_comptees)} pour ${admises} ${conseil ? 'conseillées' : 'au plus'}`
    : `${conseil ? 'Longueur conseillée par le dossier' : 'Limite du dossier'}\u00a0: ${nbPages(admises)}`
  return `${[debut, precision].filter(Boolean).join(', ')}.`
}

/** La case du plan, avant la rédaction : la limite et sa source (« Source : RC · page 7 », « Voir dans le dossier »). */
export function carteLimite(limite: LimitePages | null, voir?: (s: SourcePlan) => void): CarteResume {
  if (!limite) return { libelle: LIBELLE, valeur: 'Libre', detail: SANS_LIMITE }
  const { precision } = limite
  return {
    libelle: limite.conseil ? 'Longueur conseillée' : 'Limite de pages', valeur: nbPages(limite.pages),
    detail: precision ? precision[0].toUpperCase() + precision.slice(1) : undefined, source: sourceDeCarte(limite.source, voir),
  }
}

/** La case du mémoire rédigé. `longueur` : `undefined` tant que le compte n'est pas arrivé. */
export function carteLongueur(longueur: LongueurMemoire | null | undefined, enEchec: boolean, voir?: (s: SourcePlan) => void): CarteResume {
  if (!longueur) return enEchec ? { libelle: LIBELLE, valeur: 'À compter', detail: 'Rechargez la page pour relancer le compte.' } : { libelle: LIBELLE, valeur: 'Compte en cours' }
  const { pages, limite_pages, depassement } = longueur
  return {
    libelle: LIBELLE, valeur: nbPages(pages), etat: !limite_pages ? undefined : depassement ? ETAT_A_VERIFIER : ETAT_PRET,
    detail: phraseLongueur(longueur), source: sourceDeCarte(limite_pages?.source, voir),
  }
}
