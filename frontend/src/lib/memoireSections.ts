// Structure du mémoire technique : ses chapitres et leurs sections, dans l'ordre du document. La même lecture que le
// serveur (backend/services/structure_memoire.py) : trois parties A, B et C au plan habituel, les chapitres de
// l'acheteur quand le plan suivi les porte.
import type { PartieSuivie } from '@/types'

export type PartieId = 'partie_a' | 'partie_b' | 'partie_c'

export interface SectionMemoire {
  part: PartieId
  cle: string
  titre: string
  /** Son texte vient droit sous le titre de son chapitre, qui est aussi le sien : aucun titre de section. */
  ouvre?: true
}

export const TITRES_PARTIES: Record<PartieId, string> = {
  partie_a: 'PARTIE A — PRÉSENTATION GÉNÉRALE',
  partie_b: 'PARTIE B — PRÉSENTATION DE LA PRESTATION',
  partie_c: 'PARTIE C — MÉTHODOLOGIE MISE EN ŒUVRE',
}

export const PARTIES: readonly PartieId[] = ['partie_a', 'partie_b', 'partie_c']

export const SECTIONS_MEMOIRE: readonly SectionMemoire[] = [
  { part: 'partie_a', cle: 'implantation', titre: '1. Implantation géographique' },
  { part: 'partie_a', cle: 'historique', titre: '2. Historique' },
  { part: 'partie_a', cle: 'engagement_qualitatif', titre: '3. Engagement qualitatif' },
  { part: 'partie_a', cle: 'activites', titre: '4. Nos activités' },
  { part: 'partie_a', cle: 'organigramme', titre: '5. Organigramme' },
  { part: 'partie_a', cle: 'roles_missions', titre: "6. Rôles et missions de l’équipe d’encadrement" },
  { part: 'partie_a', cle: 'moyens_informatiques', titre: '7. Moyens informatiques' },
  { part: 'partie_a', cle: 'vehicules', titre: '8. Véhicules' },
  { part: 'partie_a', cle: 'materiel', titre: '9. Matériel' },
  { part: 'partie_a', cle: 'references', titre: '10. Références chantiers' },
  { part: 'partie_a', cle: 'fournisseurs', titre: '11. Fournisseurs' },
  { part: 'partie_b', cle: 'demarrage', titre: '1. Démarrage du chantier' },
  { part: 'partie_b', cle: 'interlocuteur', titre: '2. Interlocuteur dédié' },
  { part: 'partie_b', cle: 'qualite_ouvrages', titre: '3. Qualité des ouvrages' },
  { part: 'partie_b', cle: 'respect_planning', titre: '4. Respect du planning' },
  { part: 'partie_b', cle: 'securite', titre: '5. Dispositions relatives à la sécurité' },
  { part: 'partie_b', cle: 'dechets', titre: '6. Traitement des déchets' },
  { part: 'partie_b', cle: 'environnement', titre: '7. Environnement' },
  { part: 'partie_c', cle: 'methodologie', titre: '1. Méthodologie détaillée' },
  { part: 'partie_c', cle: 'effectifs', titre: '2. Effectifs dédiés au chantier' },
  { part: 'partie_c', cle: 'materiels', titre: '3. Matériels dédiés' },
  { part: 'partie_c', cle: 'hygiene_securite', titre: '4. Hygiène et sécurité' },
  { part: 'partie_c', cle: 'mesures_environnementales', titre: '5. Mesures environnementales' },
  { part: 'partie_c', cle: 'gpa', titre: '6. Garantie de parfait achèvement (GPA)' },
  { part: 'partie_c', cle: 'delai', titre: '7. Délai de travaux' },
]

/** Titres des parties tels qu'affichés à l'écran (le texte enregistré et le Word les portent en capitales). */
export const TITRES_PARTIES_SOMMAIRE: Record<PartieId, string> = {
  partie_a: 'Partie A — Présentation générale',
  partie_b: 'Partie B — Présentation de la prestation',
  partie_c: 'Partie C — Méthodologie mise en œuvre',
}

export const ID_PARTIE: Record<PartieId, string> = { partie_a: 'partie-a', partie_b: 'partie-b', partie_c: 'partie-c' }

export interface ChapitreMemoire {
  /** Son ancre à l'écran : « partie-a », « chapitre-att_1f… ». */
  id: string
  /** Son titre dans le texte de l'éditeur, comme dans le Word : « PARTIE A — … », « 2. Moyens humains et matériels ». */
  titre: string
  /** Son titre à l'écran : « Partie A — Présentation générale », « 2. Moyens humains et matériels ». */
  lisible: string
  sections: readonly SectionMemoire[]
}

type AvecPlan = { _plan?: unknown } | null | undefined
type PartieDeChapitre = Required<PartieSuivie>

/** Les parties du plan suivi, dans l'ordre ; null pour un mémoire écrit sans plan. */
function partiesSuivies(contenu: AvecPlan): PartieSuivie[] | null {
  const parties = (contenu?._plan as { parties?: unknown } | undefined)?.parties
  if (!Array.isArray(parties)) return null
  return (parties as (PartieSuivie | null)[]).filter((p): p is PartieSuivie => (
    !!p && PARTIES.includes(p.partie) && typeof p.sous_cle === 'string' && typeof p.titre === 'string'))
}

const aSonChapitre = (p: PartieSuivie): p is PartieDeChapitre => {
  const c = p.chapitre
  return typeof p.numero === 'string' && !!c && [c.id, c.titre, c.numero].every((v) => typeof v === 'string')
}

/** Les parties d'un mémoire qui suit les chapitres de l'acheteur (chacune porte le sien) ; null au plan habituel. */
function partiesDeLAcheteur(contenu: AvecPlan): PartieDeChapitre[] | null {
  const suivies = partiesSuivies(contenu)
  return suivies && suivies.length > 0 && suivies.every(aSonChapitre) ? suivies : null
}

function chapitresDeLAcheteur(parties: readonly PartieDeChapitre[]): ChapitreMemoire[] {
  const parChapitre = new Map<string, PartieDeChapitre[]>()
  for (const p of parties) parChapitre.set(p.chapitre.id, [...(parChapitre.get(p.chapitre.id) ?? []), p])
  return [...parChapitre].map(([id, siennes]) => {
    const titre = `${siennes[0].chapitre.numero}. ${siennes[0].chapitre.titre}`
    return {
      id: `chapitre-${id}`, titre, lisible: titre,
      sections: siennes.map((p): SectionMemoire => ({
        part: p.partie, cle: p.sous_cle, ...(p.numero ? { titre: `${p.numero} ${p.titre}` } : { titre, ouvre: true }),
      })),
    }
  })
}

/**
 * Les chapitres d'un mémoire et leurs sections, rédigées ou non, dans l'ordre du document (sans le préambule) : ceux de
 * l'acheteur si chaque partie du plan suivi en porte un ; sinon les parties A, B et C, avec les titres du patron
 * (renumérotés dans chacune, parties ajoutées comprises) ou, sans plan, les 25 sections du modèle.
 */
export function chapitresDuContenu(contenu: AvecPlan): ChapitreMemoire[] {
  const deLAcheteur = partiesDeLAcheteur(contenu)
  if (deLAcheteur) return chapitresDeLAcheteur(deLAcheteur)
  const suivies = partiesSuivies(contenu)
  return PARTIES.map((part) => ({
    id: ID_PARTIE[part], titre: TITRES_PARTIES[part], lisible: TITRES_PARTIES_SOMMAIRE[part],
    sections: suivies
      ? suivies.filter((p) => p.partie === part).map((p, i) => ({ part, cle: p.sous_cle, titre: `${i + 1}. ${p.titre}` }))
      : SECTIONS_MEMOIRE.filter((s) => s.part === part),
  }))
}

/** Les sections d'un mémoire, dans l'ordre du document ; sans plan suivi, les 25 du modèle, telles quelles. */
export function sectionsDuContenu(contenu: AvecPlan): readonly SectionMemoire[] {
  return partiesSuivies(contenu) ? chapitresDuContenu(contenu).flatMap((c) => c.sections) : SECTIONS_MEMOIRE
}

// ── Sommaire (1.9) : construit depuis les vrais titres du document ─────────────

/** Sections reprises en annexe de la vue document (même texte, identifiants propres). */
const ANNEXES_MEMOIRE: readonly { cle: 'engagement_qualitatif' | 'references'; titre: string }[] = [
  { cle: 'engagement_qualitatif', titre: 'Certifications' },
  { cle: 'references', titre: 'Références similaires' },
]

export interface EntreeSommaire {
  id: string
  titre: string
  enfants: EntreeSommaire[]
  /** La section que l'entrée ouvre (« partie_b.dechets ») : ses sous-critères et son état se disent là. */
  section?: string
}

type ContenuMemoire = { preambule?: string; _plan?: unknown } & Partial<Record<PartieId, unknown>>

const redige = (c: ContenuMemoire, part: PartieId, cle: string) => {
  const v = (c[part] as Record<string, unknown> | undefined)?.[cle]
  return typeof v === 'string' && v.trim().length > 0
}

/** Les annexes de la vue document. Aucune quand le mémoire suit les chapitres de l'acheteur : il n'a demandé que les siens, et le
 *  Word n'en imprime pas. */
export const annexesDuContenu = (contenu: ContenuMemoire) => (
  partiesDeLAcheteur(contenu) ? [] : ANNEXES_MEMOIRE.filter((a) => redige(contenu, 'partie_a', a.cle)))

/** Le sommaire du mémoire : chaque entrée mène à la section de même nom (seules les sections rédigées). */
export function sommaireMemoire(contenu: ContenuMemoire): EntreeSommaire[] {
  const entrees: EntreeSommaire[] = [{ id: 'preambule', titre: 'Préambule', enfants: [] }]
  for (const c of chapitresDuContenu(contenu)) {
    const redigees = c.sections.filter((s) => redige(contenu, s.part, s.cle))
    const ouverture = redigees.find((s) => s.ouvre)
    entrees.push({
      id: c.id,
      titre: c.lisible,
      enfants: redigees.filter((s) => !s.ouvre)
        .map((s) => ({ id: `sec-${s.cle}`, titre: s.titre, enfants: [], section: `${s.part}.${s.cle}` })),
      ...(ouverture && { section: `${ouverture.part}.${ouverture.cle}` }),
    })
  }
  const annexes = annexesDuContenu(contenu).map((a) => ({ id: `annexe-${a.cle}`, titre: a.titre, enfants: [] }))
  if (annexes.length > 0) entrees.push({ id: 'annexes', titre: 'Annexes', enfants: annexes })
  return entrees
}
