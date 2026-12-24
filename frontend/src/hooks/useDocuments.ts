import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { relireCoffre } from '@/lib/relireAO'
import { api } from '@/services/api'
import type { Document } from '@/types'

export const lectureCoffre = {
  queryKey: ['documents'],
  queryFn: async () => (await api.get<Document[]>('/documents')).data,
}

export const useDocuments = () => useQuery(lectureCoffre)

/** Ce qui n'est pas envoyé ne change pas ; une date envoyée vide (`null`) s'efface. */
export interface DocumentUpdatePayload {
  type?: string
  category?: string
  issued_date?: string | null
  expiry_date?: string | null
}

export function useUpdateDocument() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: async ({ id, payload }: { id: string; payload: DocumentUpdatePayload }) => {
      const { data } = await api.patch<Document>(`/documents/${id}`, payload)
      return data
    },
    onSuccess: () => { void relireCoffre(queryClient) },
  })
}

export function useDeleteDocument() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: async (id: string) => {
      await api.delete(`/documents/${id}`)
    },
    onSuccess: () => { void relireCoffre(queryClient) },
  })
}
