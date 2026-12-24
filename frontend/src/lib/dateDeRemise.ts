// La date de remise que l'utilisateur indique : l'acheteur l'a reportée, ou le règlement ne la donne pas. Fonctions pures ; les
// champs et le dialogue sont dans components/common/DateDeRemise.tsx, l'enregistrement dans hooks/useProject.ts.
import { dateDepuisSaisie, heureDepuisSaisie, saisieDepuisDate } from '@/components/ui/champ'
import { echeanceAO, etatEcheance, STATUTS_EN_COURS, type EcheanceSource } from '@/lib/echeance'
import type { Project } from '@/types'

export type ProjetRemise = Pick<Project, 'id' | 'name' | 'status' | 'deadline' | 'echeance' | 'echeance_dossier' | 'infos_marche'>

/** Les deux champs, tels qu'ils sont tapés. */
export interface SaisieRemise { date: string; heure: string }
export type ErreursRemise = Partial<SaisieRemise>
export interface Remise { date: string; heure: string | null }

export const saisieDepuisRemise = (r: EcheanceSource | null | undefined): SaisieRemise => ({ date: saisieDepuisDate(r?.date), heure: r?.heure ?? '' })

/** Ce qui part au serveur, ou l'erreur à montrer sous le champ. Une remise déjà passée est refusée : l'année est souvent en cause. */
export function lireSaisieRemise(saisie: SaisieRemise, maintenant: Date = new Date()): { remise: Remise } | { erreurs: ErreursRemise } {
  const date = dateDepuisSaisie(saisie.date)
  const heure = heureDepuisSaisie(saisie.heure)
  const erreurs: ErreursRemise = {}
  if (!date) erreurs.date = 'Écrivez la date comme 12/03/2027.'
  if (!heure && saisie.heure.trim()) erreurs.heure = 'Écrivez l’heure comme 12h00.'
  if (!date || erreurs.heure) return { erreurs }
  const { etat, jours } = etatEcheance({ date, heure }, maintenant)
  if (etat === 'passee') return { erreurs: jours === 0 ? { heure: 'Cette heure est déjà passée.' } : { date: 'Cette date est déjà passée.' } }
  return { remise: { date, heure } }
}

/** « L'acheteur a reporté la date » se propose pour un AO encore ouvert dont on connaît la date. */
export const peutReporter = (p: ProjetRemise): boolean => STATUTS_EN_COURS.includes(p.status) && echeanceAO(p) !== null
