import { espacesFr } from '@/lib/espacesFr'
import { developper } from '@/lib/lexique'
import type { LotOption } from '@/types'

// R8 — d'où vient un lot : une phrase que le patron comprend, jamais un mot isolé (« FICHIER »).
// Le serveur note la provenance de chaque lot dans `sources` (backend/services/lot_detector.py).
export const ETIQUETTES_SOURCE_LOT: Readonly<Record<string, string>> = {
  excel: 'Vu dans le tableau des prix',
  rc_table: 'Vu dans le règlement',
  rc_text: 'Vu dans le règlement',
  filename: 'Vu dans le nom d’une pièce',
  nom_de_plan: 'Vu dans le nom d’une pièce',
  ia_fallback: 'Complété par IA',
}

/** Étiquettes distinctes, dans l'ordre d'arrivée, des sources connues (hors filet IA, affiché à part). */
export function etiquettesSourceLot(sources: readonly string[] | null | undefined): string[] {
  const phrases = (sources ?? []).filter((s) => s !== 'ia_fallback').map((s) => ETIQUETTES_SOURCE_LOT[s]).filter(Boolean)
  return [...new Set(phrases)]
}

/** R9 — lots cités dans le dossier mais non proposés : le serveur donne les comptes, jamais les noms. */
export interface LotsEcartes {
  /** Cités dans le dossier, mais qui ne figurent pas dans la liste des lots du règlement. */
  hors_liste: number
  /** Cités sans intitulé exploitable. */
  sans_intitule: number
  /** Le plafond de lectures assistées de l'entreprise était atteint : la liste vient de la lecture directe des pièces. */
  ia_plafond?: 'jour' | 'mois'
  /** Une pièce (« le règlement ») écrit que le marché n'est pas alloti, une autre (« le CCAP ») le découpe en lots. */
  non_alloti?: { selon: string; lots_selon: string }
  /** La phrase du règlement qui n'attribue ici qu'une partie des lots de l'opération (`hors_consultation` marque les autres). */
  autre_consultation?: { phrase: string }
  /** Combien de lots au plus une même entreprise peut demander, ou se voir attribuer (backend/services/lots_au_plus.py). */
  lots_au_plus?: { presenter: number | null; attribuer: number | null; phrase: string }
}

/** Ceux que cette consultation attribue. Le règlement liste souvent toute l'opération : les lots déjà attribués, ou d'une autre consultation. */
export const lotsConsultes = <L extends Pick<LotOption, 'hors_consultation'>>(lots: readonly L[] | null | undefined): L[] => (lots ?? []).filter((l) => !l.hors_consultation)

/** Pourquoi les autres lots de l'opération sont repliés : les mots de l'acheteur. */
export const phraseAutreConsultation = (e: Partial<LotsEcartes> | null | undefined): string => {
  const phrase = e?.autre_consultation?.phrase.trim()
  return phrase ? `Le règlement écrit\u00a0: «\u00a0${espacesFr(phrase)}\u00a0»` : 'Le règlement ne les attribue pas dans cette consultation.'
}

/** La limite du règlement, à connaître avant de choisir : ce qu'elle empêche, puis les mots de l'acheteur. */
export function limiteDeLots(e: Partial<LotsEcartes> | null | undefined): { titre: string; texte: string } | null {
  const dite = e?.lots_au_plus
  if (!dite) return null
  const { presenter, attribuer, phrase } = dite
  const lots = (n: number): string => `${n} ${n > 1 ? 'lots' : 'lot'}`
  return {
    titre: presenter ? `Vous pouvez répondre à ${lots(presenter)} au plus` : `L’acheteur attribue ${lots(attribuer!)} au plus à une même entreprise`,
    texte: `Le règlement écrit\u00a0: «\u00a0${espacesFr(phrase)}\u00a0»`,
  }
}

/** Ce que les pièces se disputent sur les lots, à lire avant d'en choisir un. */
export function phraseNonAlloti(e: Partial<LotsEcartes> | null | undefined): string | null {
  const dites = e?.non_alloti
  if (!dites) return null
  const [selon, lotsSelon] = [dites.selon, dites.lots_selon].map((p) => espacesFr(p.replace(/'/g, '’').replace('le CCAP', `le cahier des ${developper('CCAP')}`)))
  return `${selon.charAt(0).toUpperCase()}${selon.slice(1)} écrit que ce marché n’est pas alloti, alors que ${lotsSelon} le découpe en lots. L’analyse prépare la question à poser à l’acheteur.`
}

/** Une ligne sobre sous le compte des lots (null quand rien n'est écarté). Aucun nom de lot : le serveur n'en donne pas. */
export function phraseLotsEcartes(e: Partial<LotsEcartes> | null | undefined): string | null {
  const horsListe = Math.max(0, Math.trunc(e?.hors_liste ?? 0))
  const sansIntitule = Math.max(0, Math.trunc(e?.sans_intitule ?? 0))
  const phrases: string[] = []
  if (horsListe > 0) {
    phrases.push(horsListe === 1
      ? '1 autre lot cité dans le dossier ne figure pas dans la liste du règlement : il n’est pas proposé.'
      : `${horsListe} autres lots cités dans le dossier ne figurent pas dans la liste du règlement : ils ne sont pas proposés.`)
  }
  if (sansIntitule > 0) {
    phrases.push(sansIntitule === 1
      ? '1 autre lot cité sans intitulé n’est pas proposé.'
      : `${sansIntitule} autres lots cités sans intitulé ne sont pas proposés.`)
  }
  if (e?.ia_plafond === 'jour' || e?.ia_plafond === 'mois') {
    phrases.push(`Le plafond de lectures assistées du ${e.ia_plafond === 'mois' ? 'mois' : 'jour'} est atteint : la liste vient de la lecture directe des pièces. Vous pouvez ajouter un lot à la main.`)
  }
  return phrases.length ? phrases.join(' ') : null
}
