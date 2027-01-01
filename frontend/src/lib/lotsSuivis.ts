// Les lots d'un appel d'offres auxquels l'entreprise répond. Le serveur en tient un OUVERT (`selected_lot`), celui que montrent tous
// les écrans ; les autres gardent leur avancée, leur plan et leur mémoire (backend/services/lots_suivis.py). Pur, sans réseau.
import { TOUS } from '@/lib/choixLots'
import { lotsConsultes } from '@/lib/lotsSource'
import type { LotOption, LotSuivi, Project } from '@/types'

type ProjetALots = Pick<Project, 'selected_lot' | 'mes_lots' | 'lots_analyses'>

export const TOUT_LE_DOSSIER = 'Tout le dossier'

export const lotOuvert = (p: Pick<Project, 'selected_lot'>): string => p.selected_lot || TOUS

/** Le lot ouvert, s'il a été choisi : l'ensemble du dossier compte comme un choix une fois son analyse lancée. */
export const lotRetenu = (p: ProjetALots): string | null => p.selected_lot || (p.mes_lots?.some((l) => l.id === TOUS) ? TOUS : null)

/** Le lot que montre l'écran, joint à ses demandes : ce qu'on y écrit va dans ce lot, même si un autre s'est ouvert depuis. */
export const pourLeLot = (p: Pick<Project, 'selected_lot'>): { lot: string } => ({ lot: p.selected_lot ?? '' })

export const autresLots = (p: ProjetALots): LotSuivi[] => (p.mes_lots ?? []).filter((l) => l.id !== lotOuvert(p))

/** Le nom du lot ouvert ; « Tout le dossier » quand l'entreprise répond aussi à un lot seul. Null : aucun lot n'est choisi. */
export const nomDuLotOuvert = (p: ProjetALots & Pick<Project, 'selected_lot_name'>): string | null =>
  p.selected_lot_name || (autresLots(p).length > 0 ? TOUT_LE_DOSSIER : null)

/** « Lot 02 » pour « Lot 02 — Façades ». */
const numeroDuLot = (nom: string | null): string | undefined => nom?.match(/^lot\s+[0-9a-z]{1,4}(?=\s*(?:$|[—–:-]))/i)?.[0]

/** Les lots d'un appel d'offres dans une rangée, qui dit l'étape du lot ouvert : « Lot 01 — Gros œuvre » s'il est seul, « Lot 01 et
 *  1 autre lot » sinon (entier, son nom poussait la suite hors de la rangée). Vide : aucun lot n'est choisi. */
export function nomDesLots(p: Parameters<typeof nomDuLotOuvert>[0]): string {
  const nom = nomDuLotOuvert(p)
  const autres = autresLots(p).length
  return autres === 0 ? nom ?? '' : `${numeroDuLot(nom) ?? nom} et ${autres} ${autres > 1 ? 'autres lots' : 'autre lot'}`
}

/** Un appel d'offres se cherche par le nom de tous ses lots, pas seulement de celui qui est ouvert. */
export const nomsCherches = (p: Pick<Project, 'name' | 'maitre_ouvrage' | 'selected_lot_name' | 'mes_lots'>): string =>
  [p.name, p.maitre_ouvrage, p.selected_lot_name, ...(p.mes_lots ?? []).map((l) => l.nom)].filter(Boolean).join(' ')

export interface EtatDuLot { sens: 'bleu' | 'ambre' | 'vert'; mot: string }

/** Où en est un lot. Son mémoire est rédigé quand il a passé l'étape 5 du serveur. `modifie` : son dossier a changé depuis son analyse
 *  (lib/dossierModifie.ts). */
export function etatDuLot(lot: LotSuivi, modifie = false): EtatDuLot {
  if (lot.activite === 'analyzing') return { sens: 'bleu', mot: 'Analyse en cours' }
  if (lot.activite === 'generating') return { sens: 'bleu', mot: 'Rédaction en cours' }
  if (lot.activite === 'error') return { sens: 'ambre', mot: 'À relancer' }
  if (modifie) return { sens: 'ambre', mot: 'Dossier modifié' }
  return { sens: 'vert', mot: lot.etape > 5 ? 'Mémoire rédigé' : 'Analysé' }
}

/** Les lots qui s'ouvrent sans nouvelle analyse : ceux qu'on a commencés, sauf quand leur première analyse s'est arrêtée. */
export const lotsOuvrables = (p: ProjetALots): string[] => (p.mes_lots ?? [])
  .filter((l) => l.activite !== 'error' || l.etape > 3 || p.lots_analyses?.includes(l.id)).map((l) => l.id)

/** Ceux dont la première analyse s'est arrêtée : l'écran des lots les coche d'avance ensemble, comme ils avaient été lancés. */
export const lotsARelancer = (p: ProjetALots): string[] => {
  const ouvrables = lotsOuvrables(p)
  return (p.mes_lots ?? []).filter((l) => l.activite === 'error' && !ouvrables.includes(l.id)).map((l) => l.id)
}

/** Les lots du dossier, puis ceux qu'on suit sans qu'il les cite : ajoutés à la main, ils ne vivent sinon que dans l'écran. */
export const avecLotsSuivis = <L extends LotOption>(lots: readonly L[], p: ProjetALots): (L | LotOption)[] => [
  ...lots,
  ...(p.mes_lots ?? []).flatMap(({ id, nom }) => (nom === null || lots.some((l) => l.id === id) ? [] : [{ id, nom }])),
]

/** Un lot du dossier n'est pas encore commencé (« !! » : un tableur protégé par un mot de passe, pas un lot). */
export const resteUnLot = (p: Pick<Project, 'lots_detectes' | 'mes_lots'>): boolean =>
  lotsConsultes(p.lots_detectes).some((l) => l.id !== '!!' && !p.mes_lots?.some((s) => s.id === l.id))

const nomCourt = ({ nom }: LotSuivi): string => nom === null ? TOUT_LE_DOSSIER : numeroDuLot(nom) ?? 'Un autre lot'

/** « 2 lots », « « Lot 02 — Façades » » ou « tout le dossier ». */
const designer = (lots: readonly LotSuivi[]): string =>
  lots.length > 1 ? `${lots.length} lots` : lots[0].nom ? `«\u00a0${lots[0].nom}\u00a0»` : 'tout le dossier'

/** Ce que Synorix fait des autres lots pendant qu'on travaille sur celui-ci : « Lot 02 : analyse en cours ». Null : rien, ou le lot
 *  ouvert en est, et son écran le dit déjà. */
export function ailleurs(p: ProjetALots): { sens: EtatDuLot['sens']; texte: string } | null {
  const lots = (p.mes_lots ?? []).filter((l) => l.activite !== null)
  if (lots.length === 0 || lots.some((l) => l.id === lotOuvert(p))) return null
  const { sens, mot } = etatDuLot(lots[0])
  return { sens, texte: `${lots.length > 1 ? `${lots.length} lots` : nomCourt(lots[0])}\u00a0: ${mot[0].toLowerCase()}${mot.slice(1)}` }
}

/** Synorix ne fait qu'une analyse ou une rédaction à la fois par appel d'offres : ce qui l'occupe, et la suite. Null : il est libre. */
export function phraseOccupe(p: ProjetALots, suite: string): string | null {
  const lots = (p.mes_lots ?? []).filter((l) => l.activite === 'analyzing' || l.activite === 'generating')
  if (lots.length === 0) return null
  return `Synorix ${lots[0].activite === 'generating' ? 'rédige le mémoire de' : 'analyse'} ${designer(lots)}. Vous pourrez ${suite} dès que ce sera fini.`
}

export type Travail = 'analyzing' | 'generating'

/** Ce que Synorix analyse ou rédige, lot par lot. */
export function travaux(p: Pick<Project, 'selected_lot' | 'mes_lots' | 'processing_status'>): Record<string, Travail> {
  const enCours: Record<string, Travail> = {}
  for (const { id, activite } of [...(p.mes_lots ?? []), { id: lotOuvert(p), activite: p.processing_status }]) {
    if (activite === 'analyzing' || activite === 'generating') enCours[id] = activite
  }
  return enCours
}

export interface Annonce { message: string; ton: 'succes' | 'attention' }

const FINS: Record<Travail, { faite: string; arretee: string }> = {
  analyzing: { faite: 'L’analyse est terminée', arretee: 'L’analyse s’est arrêtée avant la fin' },
  generating: { faite: 'Le mémoire est rédigé', arretee: 'La rédaction s’est arrêtée avant la fin' },
}

/** Ce qui vient de se terminer (`finis`) sur les autres lots que le lot ouvert, dont l'écran montre déjà la fin. */
export function annoncesDeFin(finis: Record<string, Travail>, p: ProjetALots): Annonce[] {
  const lots = autresLots(p).filter((l) => finis[l.id])
  const annoncer = (concernes: LotSuivi[], fin: 'faite' | 'arretee', ton: Annonce['ton']): Annonce[] =>
    concernes.length === 0 ? [] : [{ message: `${FINS[finis[concernes[0].id]][fin]}\u00a0: ${designer(concernes)}.`, ton }]
  return [
    ...annoncer(lots.filter((l) => l.activite !== 'error'), 'faite', 'succes'),
    ...annoncer(lots.filter((l) => l.activite === 'error'), 'arretee', 'attention'),
  ]
}
