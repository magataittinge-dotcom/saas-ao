import { api } from './api'
import type { Document, ProjectDocument } from '@/types'

export interface Remplacement { ancienne: string; nouvelle: string }
/** `dit_par_le_nom` : « RC modifié.pdf » et « RC.pdf », même arrivés ensemble (services/version_de_piece.py). */
export interface RemplacementPropose extends Remplacement { dit_par_le_nom?: boolean }
export interface FichierEcarte { nom: string; raison: 'format' | 'vide' | 'illisible' }

/** Les pièces ajoutées, ce que le dépôt a trouvé déjà au dossier, et ce qu'il a laissé dehors (schemas/document.py, `ConstatDepot`). */
export type ReponseDepot = { deja_presentes?: string[]; remplacements?: RemplacementPropose[]; ecartes?: FichierEcarte[] }
  & (ProjectDocument | { documents: ProjectDocument[]; extracted_count: number })

export const uploadService = {
  // Upload to vault (coffre-fort). `type` : un type du coffre-fort, ou celui d'une ligne d'AO, que le serveur traduit.
  uploadVaultDocument: async (
    file: File,
    type: string,
    issuedDate?: string,
    expiryDate?: string,
  ): Promise<Document> => {
    const formData = new FormData()
    formData.append('file', file)
    formData.append('type', type)
    if (issuedDate) formData.append('issued_date', issuedDate)
    if (expiryDate) formData.append('expiry_date', expiryDate)

    const { data } = await api.post<Document>('/documents', formData)
    return data
  },

  // Upload DCE file for a project. Le serveur dit ce qu'est la pièce (`_detect_doc_type`, backend/routers/projects.py).
  uploadProjectDocument: async (
    projectId: string,
    file: File,
    onUploadProgress?: (progress: { loaded: number; total: number }) => void,
  ): Promise<ReponseDepot> => {
    const formData = new FormData()
    formData.append('file', file)

    const { data } = await api.post<ReponseDepot>(
      `/projects/${projectId}/documents`,
      formData,
      {
        timeout: 30 * 60 * 1000,
        onUploadProgress: onUploadProgress
          ? (e) => onUploadProgress({ loaded: e.loaded ?? 0, total: e.total ?? file.size })
          : undefined,
      },
    )
    return data
  },
}
