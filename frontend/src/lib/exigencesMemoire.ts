// B4 — les exigences de contenu technique du règlement, reliées au paragraphe du mémoire qui en parle (serveur :
// services/exigences_memoire.py, bloc `exigences` de GET /projects/:id/memoire/relecture). Recoupement de mots,
// déterministe, sans IA : il dit « Abordée », jamais que le mémoire y répond. Ici : le contrat et les mots de l'écran.

export type StatutExigence = 'abordee' | 'a_verifier' | 'a_couvrir'

/** Où l'exigence (ou l'un de ses éléments) est abordée : l'ancre de la partie, son titre, le début du paragraphe. */
export interface LienExigence {
  statut: StatutExigence
  /** « Abordée », « À vérifier » (un passage s'en approche) ou « À couvrir ». */
  libelle: string
  /** « preambule » ou « sec-<clé> » : les ancres de l'écran du mémoire. */
  ancre: string | null
  section: string | null
  paragraphe: number | null
  extrait: string | null
}

export interface LigneExigence extends LienExigence {
  id: string
  texte: string
  source: { type: 'exigence'; id: string; document?: string | null; page?: number | null } | null
  /** Une exigence qui énumère (« le mémoire présente : a, b, c ») : chaque élément a son état. */
  elements: (LienExigence & { texte: string })[]
}

export interface BlocExigences {
  lignes: LigneExigence[]
  abordees: number
  a_verifier: number
  a_couvrir: number
}

/** « 5 exigences de contenu du règlement : 3 abordées, 1 à vérifier, 1 à couvrir. » ; toutes abordées : une phrase sobre. */
export function phraseExigences(b: Pick<BlocExigences, 'abordees' | 'a_verifier' | 'a_couvrir'>): string {
  const total = b.abordees + b.a_verifier + b.a_couvrir
  if (b.abordees === total) {
    return total > 1
      ? `Les ${total} exigences de contenu du règlement sont abordées dans le mémoire.`
      : 'L’exigence de contenu du règlement est abordée dans le mémoire.'
  }
  const faits = [
    b.abordees > 0 ? `${b.abordees} ${b.abordees > 1 ? 'abordées' : 'abordée'}` : null,
    b.a_verifier > 0 ? `${b.a_verifier} à vérifier` : null,
    b.a_couvrir > 0 ? `${b.a_couvrir} à couvrir` : null,
  ].filter(Boolean).join(', ')
  return `${total} ${total > 1 ? 'exigences' : 'exigence'} de contenu du règlement\u00a0: ${faits}.`
}

const ORDRE: readonly StatutExigence[] = ['a_couvrir', 'a_verifier', 'abordee']

/** Ce qui reste à couvrir d'abord, puis à vérifier, puis ce qui est abordé ; dans chaque groupe, l'ordre du règlement. */
export function rangerExigences<T extends { statut: StatutExigence }>(lignes: readonly T[]): T[] {
  return ORDRE.flatMap((statut) => lignes.filter((l) => l.statut === statut))
}
