import { api } from '@/services/api'
import type { Estimation } from '@/lib/coutAnalyse'
import type { PortsLancement } from '@/lib/lancementAnalyse'

/** Les lots à analyser (« all » : le dossier entier), et le nom de ceux que le dossier ne nomme pas (ajoutés à la main). Le
 *  lancement ouvre le premier. */
export interface LotsAAnalyser { lots: string[]; noms?: Record<string, string> }

/** Les deux appels serveur du lancement, avec le même corps. */
export function portsAnalyse(projectId: string, corps: LotsAAnalyser): PortsLancement {
  return {
    estimer: async () => (await api.post<Estimation>(`/projects/${projectId}/analyze/estimation`, corps)).data,
    lancer: (coutConfirme) => api.post(`/projects/${projectId}/analyze`, { ...corps, cout_confirme: coutConfirme }, { timeout: 60_000 }),
  }
}
