import { useEffect, useState } from 'react'
import axios from 'axios'
import { chercherPassage, obtenirAncre } from '@/services/sources'
import type { ReponseSource } from '@/lib/ancre'
import type { SelectionSource } from '@/components/project/source/PanneauSource'

export type EtatSource =
  | { statut: 'chargement' }
  | { statut: 'pret'; reponse: ReponseSource }
  | { statut: 'echec' }

const TENTATIVES_MAX = 3

/** Ce que montre le panneau : l'ancre d'une exigence, ou le passage d'un fait. Le serveur répond 503 + Retry-After quand
 *  la recherche des positions est occupée : on réessaie, brièvement, avant de proposer « Réessayer ». */
export function useReponseSource(selection: SelectionSource): { etat: EtatSource; reessayer: () => void } {
  const [etat, setEtat] = useState<EtatSource>({ statut: 'chargement' })
  const [essai, setEssai] = useState(0)

  useEffect(() => {
    let annule = false
    let minuteur: ReturnType<typeof setTimeout> | null = null
    setEtat({ statut: 'chargement' })

    const charger = (tentative: number) => {
      const demande = selection.type === 'exigence' ? obtenirAncre(selection.id) : chercherPassage(selection.projetId, selection.source)
      demande
        .then((reponse) => { if (!annule) setEtat({ statut: 'pret', reponse }) })
        .catch((err) => {
          if (annule) return
          const occupe = axios.isAxiosError(err) && err.response?.status === 503
          if (occupe && tentative < TENTATIVES_MAX) {
            const brut = Number(err.response?.headers?.['retry-after'])
            const delai = Math.min(Math.max(Number.isFinite(brut) ? brut : 2, 1), 5) * 1000
            minuteur = setTimeout(() => charger(tentative + 1), delai)
            return
          }
          setEtat({ statut: 'echec' })
        })
    }
    charger(1)
    return () => { annule = true; if (minuteur) clearTimeout(minuteur) }
  }, [selection, essai])

  return { etat, reessayer: () => setEssai((n) => n + 1) }
}
