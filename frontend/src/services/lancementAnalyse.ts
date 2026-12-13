import { api } from '@/services/api'
import type { Estimation } from '@/lib/coutAnalyse'
import type { PortsLancement } from '@/lib/lancementAnalyse'

/** Les deux appels serveur du lancement, avec le même corps (`{}` ou `{ lots: [...] }`). */
export function portsAnalyse(projectId: string, corps: { lots?: string[] }): PortsLancement {
  return {
    estimer: async () => (await api.post<Estimation>(`/projects/${projectId}/analyze/estimation`, corps)).data,
    lancer: (coutConfirme) => api.post(`/projects/${projectId}/analyze`, { ...corps, cout_confirme: coutConfirme }, { timeout: 60_000 }),
  }
}
