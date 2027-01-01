// Ce que l'acheteur a changé au marché par ses additifs et ses réponses. Le serveur garde, pour chaque fait changé, l'additif, le
// passage qui le dit et la valeur que donnait le dossier (backend/services/additifs.py) ; ici, en quels mots. Pur, sans réseau.
import { dateLongue, listeCriteres, type ChampsCritiquesCarte, type SourceFait } from '@/lib/carteAO'
import type { ChangementAdditif, InfosMarche, Project } from '@/types'

type Infos = Pick<InfosMarche, 'additifs'> | null | undefined

/** L'additif qui change ce fait (« visite_site.date » : la date de la visite) ; null s'il vient du dossier. */
export const changement = (infos: Infos, fait: string): ChangementAdditif | null => infos?.additifs?.[fait] ?? null

/** La source d'un fait qu'un additif a changé : la première venue dans le dossier dirait l'ancienne valeur. */
export const sourceAdditif = (infos: Infos, fait: string): SourceFait | null => changement(infos, fait)?.source ?? null

const texte = (v: unknown): string | null => (typeof v === 'string' ? v.replace(/\s+/g, ' ').trim() : typeof v === 'number' ? String(v) : '') || null
const date = (v: unknown): string | null => { const t = texte(v); return t && dateLongue(t) }
/** L'IA rend un nombre, ou parfois un texte qui porte déjà son unité (« 4 mois »). */
const compte = (unite: string) => (v: unknown): string | null => { const t = texte(v); return t && (/^\d+([.,]\d+)?$/.test(t) ? `${t.replace('.', ',')}\u00a0${unite}` : t) }
const ouiNon = (oui: string, non: string) => (v: unknown): string | null => (typeof v === 'boolean' ? (v ? oui : non) : null)

/** Les faits du marché qu'un additif change (`_FAITS`, backend/services/additifs.py), dans l'ordre où ils comptent. */
const FAITS: Record<string, [libelle: string, dire: (valeur: unknown) => string | null]> = {
  date_limite_reponse: ['Remise des offres', date],
  heure_limite_reponse: ['Heure de remise des offres', texte],
  date_limite_questions: ['Questions à l’acheteur jusqu’au', date],
  'visite_site.obligatoire': ['Visite du site', ouiNon('Obligatoire', 'Facultative')],
  'visite_site.date': ['Date de la visite', date],
  criteres_jugement: ['Critères de jugement', (v) => (Array.isArray(v) ? listeCriteres(v) || null : null)],
  variantes_autorisees: ['Variantes', ouiNon('Autorisées', 'Non autorisées')],
  validite_offres_jours: ['Validité de l’offre', compte('jours')],
  duree_marche: ['Délai d’exécution', texte],
  penalites_retard: ['Pénalités de retard', texte],
  retenue_garantie_pct: ['Retenue de garantie', compte('%')],
  'conditions_paiement.delai_jours': ['Délai de paiement', compte('jours')],
  'conditions_paiement.avance_pct': ['Avance', compte('%')],
}

/** `quoi` : ce qui présente `avant` quand la valeur s'y ajoute sans la remplacer (une date de visite de plus) ; sinon « Avant ». */
export interface PointChange { fait: string; libelle: string; valeur: string; avant: string | null; quoi?: string; source: SourceFait }

/** L'heure à écrire avec le jour de la remise, celui du moment et celui d'avant : la même si elle n'a pas changé ; aucune quand un autre
 *  additif l'a changée, car elle a alors sa ligne et sa source. */
function heuresDeRemise(infos: InfosMarche | null | undefined, lue: string | null): [duMoment: string | null, dAvant: string | null] {
  const [jour, heure] = [changement(infos, 'date_limite_reponse'), changement(infos, 'heure_limite_reponse')]
  if (!heure) return [lue, lue]
  return jour?.source.document === heure.source.document ? [texte(infos?.heure_limite_reponse), texte(heure.avant)] : [null, null]
}

/** Les faits changés : leur valeur du moment, celle du dossier, et le passage de l'additif. */
export function pointsChanges(projet: Pick<Project, 'infos_marche' | 'criteres_jugement'>, champs?: ChampsCritiquesCarte | null): PointChange[] {
  const infos = projet.infos_marche
  const valeurs = { ...infos, criteres_jugement: projet.criteres_jugement } as Record<string, unknown>
  const heures = heuresDeRemise(infos, champs?.date_limite_remise?.value?.heure ?? null)
  return Object.entries(FAITS).flatMap(([fait, [libelle, dire]]) => {
    const trace = changement(infos, fait)
    const [cle, partie] = fait.split('.')
    const valeur = dire(partie ? (valeurs[cle] as Record<string, unknown> | null | undefined)?.[partie] : valeurs[cle])
    if (!trace || !valeur || (fait === 'heure_limite_reponse' && heures[0])) return []
    const visite = fait === 'visite_site.date' ? champs?.visite_site?.value : null
    if (visite?.ajoute) {
      const autres = (visite.jours ?? []).filter((j) => j !== visite.ajoute).map(dateLongue)
      return [{ fait, libelle: 'Date de visite ajoutée', valeur: dateLongue(visite.ajoute), avant: autres.join(', ') || null,
        quoi: autres.length > 1 ? 'Déjà proposés' : 'Déjà proposé', source: trace.source }]
    }
    const [duMoment, dAvant] = fait === 'date_limite_reponse' ? heures : [null, null]
    const avant = dire(trace.avant)
    const avec = (jour: string, heure: string | null) => (heure ? `${jour} · ${heure}` : jour)
    return [{ fait, libelle, valeur: avec(valeur, duMoment), avant: avant && avec(avant, dAvant), source: trace.source }]
  })
}

export interface ExigencesDAdditif { piece: string; nombre: number }

/** Les exigences que chaque additif apporte, dans l'ordre de leurs noms. */
export function exigencesDesAdditifs(exigences: readonly { source_document?: string | null }[], pieces: readonly { type: string; file_name: string }[]): ExigencesDAdditif[] {
  return pieces.filter((p) => p.type === 'additif').map((p) => p.file_name)
    .sort((a, b) => a.localeCompare(b, 'fr', { numeric: true }))
    .map((piece) => ({ piece, nombre: exigences.filter((e) => e.source_document === piece).length }))
    .filter((e) => e.nombre > 0)
}
