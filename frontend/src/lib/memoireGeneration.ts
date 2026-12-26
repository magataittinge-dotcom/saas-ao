// Charge utile du POST /projects/:id/memoire/generate : une seule fonction, pour que l'écran de préparation
// puisse changer d'ordre sans jamais changer ce qui part au serveur (couvert par memoire-ecran.test.tsx).
import type { PreflightSelection } from '@/components/project/MemoirePreflight'
import { phasesRangees, type PhaseTravaux } from '@/lib/planningTravaux'

export interface VariablesMemoire {
  nb_ouvriers: string
  delai: string
  chef_chantier_nom: string
  chef_chantier_qualification: string
  conducteur_travaux_nom: string
  conducteur_travaux_qualification: string
  materiel_specifique: string
  particularites: string
  /** AAAA-MM-JJ : le jour où l'entreprise a visité le site ; vide, le mémoire ne dit pas qu'elle y est allée. */
  visite_le: string
  /** Le planning des travaux ; vide, le mémoire n'en porte pas. */
  gantt_phases: PhaseTravaux[]
}

export const VARIABLES_VIDES: VariablesMemoire = {
  nb_ouvriers: '',
  delai: '',
  chef_chantier_nom: '',
  chef_chantier_qualification: '',
  conducteur_travaux_nom: '',
  conducteur_travaux_qualification: '',
  materiel_specifique: '',
  particularites: '',
  visite_le: '',
  gantt_phases: [],
}

/** Les valeurs déjà données, relues du mémoire (le serveur les range avec lui à chaque rédaction réussie) : après un
 *  rechargement, Rédiger ne demande pas de les ressaisir. Rien d'enregistré, ou une valeur d'un autre type : champ vide. */
export function variablesDuMemoire(rangees: Record<string, unknown> | null | undefined): VariablesMemoire {
  const v = { ...VARIABLES_VIDES }
  if (!rangees) return v
  v.gantt_phases = phasesRangees(rangees.gantt_phases)
  for (const cle of Object.keys(v) as (keyof VariablesMemoire)[]) {
    const valeur = rangees[cle]
    if (cle === 'gantt_phases') continue
    if (cle === 'nb_ouvriers' && typeof valeur === 'number' && Number.isFinite(valeur)) v[cle] = String(valeur)
    else if (cle !== 'nb_ouvriers' && typeof valeur === 'string') v[cle] = valeur
  }
  return v
}

export function corpsGeneration(variables: VariablesMemoire, preflight: PreflightSelection) {
  return {
    nb_ouvriers: variables.nb_ouvriers ? parseInt(variables.nb_ouvriers) : undefined,
    delai: variables.delai || undefined,
    chef_chantier_nom: variables.chef_chantier_nom || undefined,
    chef_chantier_qualification: variables.chef_chantier_qualification || undefined,
    conducteur_travaux_nom: variables.conducteur_travaux_nom || undefined,
    conducteur_travaux_qualification: variables.conducteur_travaux_qualification || undefined,
    materiel_specifique: variables.materiel_specifique || undefined,
    particularites: variables.particularites || undefined,
    visite_le: variables.visite_le || undefined,
    profile_overrides: preflight.profile_overrides || undefined,
    reference_ids: preflight.reference_ids || undefined,
    update_profile: preflight.update_profile || undefined,
    include_organigramme: preflight.include_organigramme || undefined,
    gantt_phases: variables.gantt_phases.length > 0 ? variables.gantt_phases : undefined,
    annexe_document_ids: preflight.annexe_document_ids || undefined,
  }
}
