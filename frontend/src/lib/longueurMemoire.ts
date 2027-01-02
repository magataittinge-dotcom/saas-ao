// La longueur du mémoire face à celle qu'il doit tenir. Le serveur compte les pages du Word (services/pages_memoire.py), lit la limite
// dans les pièces (services/limite_pages.py), garde celle que l'entreprise lui préfère avec le plan du lot, et dit quand elle est
// dépassée ; ici, seulement les mots, les mêmes partout.
import type { CarteResume } from '@/components/etape/BandeResume'
import { enumerer } from '@/lib/depotDossier'
import { SEUIL_SECTION_BREVE } from '@/lib/memoireControles'
import { ETAT_A_VERIFIER, ETAT_PRET, sourceDeCarte, type SourcePlan } from '@/lib/planMemoire'

export interface LimitePages {
  pages: number
  /** Une longueur conseillée, pas une limite. */
  conseil: boolean
  /** « hors page de garde et sommaire, annexes comprises » ; vide quand le dossier n'en dit rien. */
  precision: string
  /** null : l'entreprise l'a fixée elle-même, dans le plan. */
  source: SourcePlan | null
  /** L'acheteur limite ces chapitres ; `pages` en fait alors le total, ou redit celle de `en_tout`. Vide : la limite vaut pour tout le mémoire. */
  chapitres?: ChapitreLimite[]
  /** Celle qu'il fixe aussi à tout le mémoire, à côté de celles des chapitres. */
  en_tout?: Omit<LimitePages, 'chapitres' | 'en_tout'> | null
}

/** `avec` : les chapitres que l'acheteur borne ensemble avec celui-ci (« Partie limitée à 2 pages »). */
export interface ChapitreLimite { id: string; nom: string; pages: number; avec?: string[] }

/** `limite_pages` : celle que le mémoire suit ; `limite_dossier` : celle que dit le dossier. La même, sauf si l'entreprise en a choisi
 *  une autre, ou aucune. */
export interface Limites { limite_pages: LimitePages | null; limite_dossier: LimitePages | null }

/** Les pages que l'entreprise demande au lieu de celles du dossier (0 : aucune limite). `dossier` : ce qu'il disait alors ; s'il change
 *  de limite, le serveur oublie ce choix. */
export interface ChoixLongueur { pages: number; dossier: number | null }

export const PAGES_MAX = 300

/** La police et la taille que l'acheteur demande, et que le Word du mémoire suit. */
export interface CaracteresImposes { police: string; corps: number; source: SourcePlan }

/** Une note que le règlement veut à côté du mémoire, et dont il limite les pages. */
export interface NoteAPart {
  nom: string
  pages: number
  limite: LimitePages
  /** « « Mémoire environnemental » : 10 pages pour 8 au plus » ; null quand elle tient dans sa limite. */
  depassement: string | null
}

export interface LongueurMemoire extends Limites {
  /** Toutes les pages du Word. */
  pages: number
  /** Celles que l'acheteur compte : sa limite laisse parfois de côté la page de garde ou le sommaire. */
  pages_comptees: number
  /** « 25 pages pour 20 au plus » ; null quand le mémoire tient dans la limite. */
  depassement: string | null
  /** null : l'acheteur n'en dit rien, ou le mémoire est écrit dans son cadre. */
  caracteres: CaracteresImposes | null
  /** Celles que le dossier tire de ce mémoire, chacune dans son propre fichier. */
  notes?: NoteAPart[]
  /** « la carte », « le dessin des matériels » : ce que le Word ne porte pas, faute de place dans une limite très courte. */
  dessins_retires: string[]
}

const LIBELLE = 'Longueur'
/** Ce que Synorix a lu, pas ce que le dossier ne fixerait pas. */
const SANS_LIMITE = 'Aucune limite de pages relevée dans le dossier.'

export const nbPages = (n: number): string => `${n} page${n > 1 ? 's' : ''}`

const liste = (...morceaux: string[]): string => morceaux.filter(Boolean).join(', ')
/** Combien de chapitres une limite borne : celui qu'elle nomme, et ceux qu'elle borne avec lui. */
const bornes = (limites: ChapitreLimite[]): number => limites.reduce((n, { avec = [] }) => n + 1 + avec.length, 0)
const ensemble = (limites: ChapitreLimite[]): boolean => limites.some(({ avec = [] }) => avec.length > 0)
/** « 4 chapitres » et « de 1 à 2 pages chacun », ou « 2 pages ensemble » ; null quand la limite vaut pour tout le mémoire. */
function parChapitre({ chapitres = [] }: LimitePages): { combien: string; pages: string } | null {
  if (chapitres.length === 0) return null
  const pages = chapitres.map((c) => c.pages)
  const mini = Math.min(...pages), maxi = Math.max(...pages)
  const combien = bornes(chapitres)
  if (combien === 1) return { combien: '1 chapitre', pages: nbPages(maxi) }
  const portee = ensemble(chapitres) ? (chapitres.length === 1 ? 'ensemble' : 'seuls ou ensemble') : 'chacun'
  return { combien: `${combien} chapitres`, pages: `${mini === maxi ? nbPages(maxi) : `de ${mini} à ${nbPages(maxi)}`} ${portee}` }
}
/** « 25 pages en tout, hors annexes », quand l'acheteur limite aussi des chapitres ; vide sinon. */
const enTout = ({ en_tout }: LimitePages): string => (en_tout ? liste(`${nbPages(en_tout.pages)} en tout`, en_tout.precision) : '')
/** « 20 pages, hors page de garde », « 4 chapitres, de 1 à 2 pages chacun », « 3 chapitres, de 5 à 10 pages chacun, et 25 pages en tout ». */
const etendue = (limite: LimitePages): string => {
  const siens = parChapitre(limite)
  return siens ? [liste(siens.combien, siens.pages), enTout(limite)].filter(Boolean).join(', et ') : liste(nbPages(limite.pages), limite.precision)
}
/** « le dossier en admet 20 ». */
const admis = ({ pages, conseil }: LimitePages): string => `le dossier en ${conseil ? 'conseille' : 'admet'} ${pages}`
const nonRetenue = (dossier: LimitePages): string =>
  `Vous ne retenez pas la ${dossier.conseil ? 'longueur conseillée par le' : 'limite du'} dossier\u00a0: ${etendue(dossier)}.`

/** « Limite du dossier : 20 pages. », ou « 19 pages pour 20 au plus, hors page de garde. » quand l'acheteur ne compte pas toutes celles du
 *  Word. Une limite que l'entreprise a fixée se dit telle, et celle du dossier se rappelle quand le mémoire la dépasse. */
export function phraseLongueur({ pages, pages_comptees, limite_pages, limite_dossier, depassement }: LongueurMemoire): string {
  if (depassement) return `${depassement}.`
  if (!limite_pages) return limite_dossier ? nonRetenue(limite_dossier) : SANS_LIMITE
  const limites = bornes(limite_pages.chapitres ?? [])
  if (limites > 0) {
    const tout = limite_pages.en_tout ? `, et le mémoire dans ${liste(`les ${nbPages(limite_pages.en_tout.pages)} admises`, limite_pages.en_tout.precision)}` : ''
    return `${limites > 1 ? `Les ${limites} chapitres que l’acheteur limite tiennent dans leurs pages` : 'Le chapitre que l’acheteur limite tient dans ses pages'}${tout}.`
  }
  const { conseil, precision, pages: admises, source } = limite_pages
  const debut = pages_comptees !== pages
    ? `${nbPages(pages_comptees)} pour ${admises} ${conseil ? 'conseillées' : 'au plus'}${source ? '' : ' dans votre plan'}`
    : `${!source ? 'Limite de votre plan' : conseil ? 'Longueur conseillée par le dossier' : 'Limite du dossier'}\u00a0: ${nbPages(admises)}`
  const rappel = !source && limite_dossier && pages_comptees > limite_dossier.pages ? `\u00a0; ${admis(limite_dossier)}` : ''
  return `${liste(debut, precision)}${rappel}.`
}

/** « « Mémoire environnemental », remis à part : 6 pages pour 8 au plus. » ; vide quand aucune note n'a sa limite. */
export const phraseNotes = ({ notes = [] }: Pick<LongueurMemoire, 'notes'>): string =>
  notes.map(({ nom, pages, limite, depassement }) => (depassement ? `${depassement}.`
    : `«\u00a0${nom}\u00a0», remis à part\u00a0: ${liste(`${nbPages(pages)} pour ${limite.pages} ${limite.conseil ? 'conseillées' : 'au plus'}`, limite.precision)}.`)).join(' ')

/** Ce qui dépasse sa limite : le mémoire, puis les notes remises à part. */
export const depassements = ({ depassement, notes = [] }: Pick<LongueurMemoire, 'depassement' | 'notes'>): string[] =>
  [depassement, ...notes.map((n) => n.depassement)].filter((dit): dit is string => !!dit)

const enTete = (texte: string): string => texte[0].toUpperCase() + texte.slice(1)

/** La case d'avant la rédaction : la limite que le mémoire suivra, et sa source (« Source : RC · page 7 », « Voir dans le dossier »). */
export function carteLimite({ limite_pages, limite_dossier }: Limites, voir?: (s: SourcePlan) => void): CarteResume {
  if (!limite_pages) return { libelle: LIBELLE, valeur: 'Libre', detail: limite_dossier ? nonRetenue(limite_dossier) : SANS_LIMITE }
  const { pages, conseil, precision, source } = limite_pages
  const libelle = conseil ? 'Longueur conseillée' : 'Limite de pages'
  const siens = parChapitre(limite_pages)
  if (siens) return { libelle, valeur: siens.combien, detail: enTete([siens.pages, enTout(limite_pages)].filter(Boolean).join(', et ')), source: sourceDeCarte(source, voir) }
  const rappel = !source && limite_dossier && pages > limite_dossier.pages ? `\u00a0; ${admis(limite_dossier)}` : ''
  const detail = liste(source ? '' : 'fixée dans votre plan', precision) + rappel
  return {
    libelle, valeur: nbPages(pages), detail: detail ? enTete(detail) : undefined, source: sourceDeCarte(source, voir),
  }
}

/** Le nombre tapé à la place de celui du dossier ; rien, ou le même : le mémoire suit le dossier. */
export function choisirLongueur(pages: number | null, dossier: LimitePages | null): ChoixLongueur | null {
  const voulues = Math.trunc(pages ?? 0)
  return voulues && voulues !== dossier?.pages ? { pages: voulues, dossier: dossier?.pages ?? null } : null
}

/** Ce que l'écran du plan dit de la longueur. */
export function direLongueur(dossier: LimitePages | null, choix: ChoixLongueur | null): string {
  if (!dossier) return choix ? `Vous demandez ${nbPages(choix.pages)} au plus. ${SANS_LIMITE}` : `${SANS_LIMITE} Vous pouvez en fixer une\u00a0: la rédaction la suivra.`
  if (choix && !choix.pages) return nonRetenue(dossier)
  if (dossier.chapitres?.length) {
    const tout = dossier.en_tout && `tout le mémoire à ${liste(nbPages(dossier.en_tout.pages), dossier.en_tout.precision)}`
    return `Le dossier ${dossier.conseil ? 'conseille la longueur de' : 'limite'} ${[etendue({ ...dossier, en_tout: null }), tout].filter(Boolean).join(', et ')}.`
  }
  const texte = choix ? `Vous demandez ${nbPages(choix.pages)} au plus\u00a0; ${liste(admis(dossier), dossier.precision)}.`
    : `Le dossier ${dossier.conseil ? 'conseille' : 'limite le mémoire à'} ${etendue(dossier)}.`
  // les annexes que l'acheteur compte ne sont pas dans le compte de Synorix : à savoir avant de choisir
  return texte + (/annexes comprises/.test(dossier.precision) ? ' Synorix ne compte que celles du mémoire\u00a0: gardez de la place pour vos annexes.' : '')
}

/** Ce que tient une page du Word, titres et dessins compris ; la page de garde et le sommaire en prennent deux… */
const MOTS_PAR_PAGE = 300
/** … sauf dans un mémoire si court qu'il s'en passe (serveur : services/limite_pages.py). */
export const PRESENTATION_COURTE = 6
const pagesDeTexte = (pages: number): number => (pages > PRESENTATION_COURTE ? pages - 2 : pages)

const tropCourt = (parties: number, pages: number): boolean => pagesDeTexte(pages) * MOTS_PAR_PAGE < parties * SEUIL_SECTION_BREVE

/** « 2 pages au plus », « 2 pages au plus avec les 3 chapitres suivants » : ce que l'acheteur laisse à ce chapitre, dit sous son titre ; null quand
 *  il ne le limite pas, quand le premier de ceux qu'il borne ensemble l'a déjà dit, ou que l'entreprise passe outre. */
export function pagesDuChapitre(id: string, dossier: LimitePages | null, choix: ChoixLongueur | null): string | null {
  const limite = choix ? undefined : dossier?.chapitres?.find((c) => c.id === id)
  if (!limite) return null
  const suivants = limite.avec?.length ?? 0
  const avec = suivants > 0 ? ` avec ${suivants > 1 ? `les ${suivants} chapitres suivants` : 'le chapitre suivant'}` : ''
  return `${nbPages(limite.pages)} ${dossier?.conseil ? (limite.pages > 1 ? 'conseillées' : 'conseillée') : 'au plus'}${avec}`
}

/** Trop de parties pour si peu de pages : à savoir avant de rédiger. `demandees` : combien l'acheteur en demande ; s'il en demande déjà trop
 *  pour ces pages, il n'y a rien à retirer (`aFaire`). */
export function tropDeParties(parties: number, pages: number | undefined, demandees = 0): { texte: string; aFaire: boolean } | null {
  if (!pages || !tropCourt(parties, pages)) return null
  const aFaire = !tropCourt(demandees, pages)
  const suite = aFaire ? 'Retirez celles qui comptent le moins.'
    : `L’acheteur ${demandees < parties ? `en demande ${demandees}` : 'les demande toutes'}\u00a0: Synorix ira à l’essentiel dans chacune.`
  return { texte: `${parties} parties pour ${nbPages(pages)}\u00a0: moins de ${SEUIL_SECTION_BREVE} mots chacune. ${suite}`, aFaire }
}

/** Une partie brève ne s'étoffe que s'il reste de la place : sans limite de pages, ou avec un quart de ce qu'elle admet. */
export const resteDeLaPlace = (longueur: LongueurMemoire | null | undefined): boolean =>
  !longueur?.limite_pages || longueur.pages_comptees <= longueur.limite_pages.pages * 0.75

/** L'entreprise passe outre une limite du dossier : l'écran dit ce que l'offre risque. */
export const depasseLeDossier = (dossier: LimitePages | null, choix: ChoixLongueur | null): boolean =>
  !!dossier && !dossier.conseil && !!choix && (choix.pages === 0 || choix.pages > dossier.pages)

/** « Texte en Arial 10, comme le demande l’acheteur. » */
const direCaracteres = ({ police, corps }: CaracteresImposes): string => `Texte en ${police} ${String(corps).replace('.', ',')}, comme le demande l’acheteur.`

/** La case du mémoire rédigé. `longueur` : `undefined` tant que le compte n'est pas arrivé. */
export function carteLongueur(longueur: LongueurMemoire | null | undefined, enEchec: boolean, voir?: (s: SourcePlan) => void): CarteResume {
  if (!longueur) return enEchec ? { libelle: LIBELLE, valeur: 'À compter', detail: 'Rechargez la page pour relancer le compte.' } : { libelle: LIBELLE, valeur: 'Compte en cours' }
  const { pages, limite_pages, notes = [], dessins_retires, caracteres } = longueur
  const dessins = dessins_retires.length > 0 ? ` Pour garder la place au texte, Synorix a laissé de côté ${enumerer(dessins_retires)}.` : ''
  return {
    libelle: LIBELLE, valeur: nbPages(pages), etat: depassements(longueur).length > 0 ? ETAT_A_VERIFIER : limite_pages || notes.length > 0 ? ETAT_PRET : undefined,
    detail: [phraseLongueur(longueur) + dessins, phraseNotes(longueur), caracteres && direCaracteres(caracteres)].filter(Boolean).join(' '),
    source: sourceDeCarte(limite_pages?.source ?? notes[0]?.limite.source ?? caracteres?.source, voir),
  }
}
