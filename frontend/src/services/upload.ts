import { api } from './api'
import type { Document, ProjectDocument, DocumentType, ProjectDocumentType } from '@/types'

export interface Remplacement { ancienne: string; nouvelle: string }

/** Les pièces ajoutées, et ce que le dépôt a trouvé déjà au dossier (schemas/document.py, `ConstatDepot`). */
export type ReponseDepot = { deja_presentes?: string[]; remplacements?: Remplacement[] }
  & (ProjectDocument | { documents: ProjectDocument[]; extracted_count: number; warnings?: string[] })

export const uploadService = {
  // Upload to vault (coffre-fort)
  uploadVaultDocument: async (
    file: File,
    type: DocumentType,
    issuedDate?: string,
    expiryDate?: string,
  ): Promise<Document> => {
    const formData = new FormData()
    formData.append('file', file)
    formData.append('type', type)
    if (issuedDate) formData.append('issued_date', issuedDate)
    if (expiryDate) formData.append('expiry_date', expiryDate)

    const { data } = await api.post<Document>('/documents', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
    return data
  },

  // Upload DCE file for a project
  uploadProjectDocument: async (
    projectId: string,
    file: File,
    type: ProjectDocumentType,
    onUploadProgress?: (progress: { loaded: number; total: number }) => void,
  ): Promise<ReponseDepot> => {
    const formData = new FormData()
    formData.append('file', file)
    formData.append('type', type)

    const { data } = await api.post<ReponseDepot>(
      `/projects/${projectId}/documents`,
      formData,
      {
        headers: { 'Content-Type': 'multipart/form-data' },
        timeout: 30 * 60 * 1000,
        onUploadProgress: onUploadProgress
          ? (e) => onUploadProgress({ loaded: e.loaded ?? 0, total: e.total ?? file.size })
          : undefined,
      },
    )
    return data
  },
}
