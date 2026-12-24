// Projets INVENTÉS pour les tests de « Synorix Intelligence » (aucun texte de DCE client).
import type { FicheAction } from '@/lib/intelligence/action'
import type { PiecesAO, Project } from '@/types'

/** Vendredi 23 octobre 2026, 9 h (heure locale). */
export const MAINTENANT = new Date(2026, 9, 23, 9, 0, 0)

export function projet(id: string, over: Partial<Project> = {}): Project {
  return {
    id, organization_id: 'org-test', name: `AO ${id}`, status: 'en_cours', current_step: 1,
    created_at: '2026-10-01T09:00:00', updated_at: '2026-10-20T09:00:00', ...over,
  }
}

/** Les comptes de pièces que le serveur envoie à Mes AO : rien, sauf ce qui est dit ; le total suit. */
export function comptesPieces(over: Partial<Omit<PiecesAO, 'total'>> = {}): PiecesAO {
  const p = { pretes: 0, a_joindre: 0, a_renouveler: 0, a_confirmer: 0, a_relire: 0, tableaux_a_remplir: 0, tableaux_a_relire: 0, ...over }
  return { ...p, total: p.pretes + p.a_joindre + p.a_renouveler + p.a_confirmer + p.a_relire }
}

/** Remise le `date` (AAAA-MM-JJ) à 12 h. */
export const remise = (date: string) => ({ echeance: { date, heure: '12h00' } })

/** Tous les textes affichés d'une fiche, pour les contrôles de ton. */
export const textesFiche = (f: FicheAction) =>
  [f.etiquette, f.titre, f.meta, f.statut?.texte, f.quand, f.texte, f.cta?.libelle, f.second?.libelle].filter(Boolean) as string[]
