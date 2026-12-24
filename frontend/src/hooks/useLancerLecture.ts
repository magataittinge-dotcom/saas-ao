import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import axios from 'axios'
import { api } from '@/services/api'
import { useProgressStream } from '@/hooks/useProgressStream'
import { messageErreur } from '@/lib/erreurs'
import { relireApresLancement } from '@/lib/analyseEnCours'
import { sansJargonIA } from '@/lib/analyseLibelles'
import { TOUS } from '@/lib/choixLots'
import { MSG_PLAFOND_DUR, type Estimation } from '@/lib/coutAnalyse'
import { lancerAvecDevis } from '@/lib/lancementAnalyse'
import { portsAnalyse, type LotsAAnalyser } from '@/services/lancementAnalyse'
import type { Project } from '@/types'

/** Les refus que le serveur prononce avant `quota.consume` : dossier vide ou illisible (400), lot inconnu ou dossier trop
 *  volumineux (422), analyse déjà en cours (409), coût confirmé périmé (412), plafond de lancements (429), service d'IA
 *  indisponible (503). Le 402 (quota) ouvre la grille des offres. */
const REFUS_AVANT_DECOMPTE = [400, 409, 412, 422, 429, 503]

/** Après un refus du serveur au lancement : ni unité d'abonnement, ni appel d'offres offert ne sont décomptés. */
export const RIEN_DECOMPTE = 'Rien n’a été décompté : ni unité de votre abonnement, ni appel d’offres offert.'

/** Le lancement qui attend un « oui » : ce que la fenêtre de confirmation annonce (coût, phrase du serveur après un 412). */
export interface DemandeConfirmation {
  corps: LotsAAnalyser
  devis: Estimation
  phraseServeur: string | null
}

/**
 * Le geste « Lire ce dossier » : celui de l'écran Lots, partagé avec la carte « un seul lot » de l'écran Dépôt. Un seul
 * chemin pour les deux, donc les mêmes appels serveur (attente des pièces lues, coût annoncé, lecture détachée) et les
 * mêmes gardes de quota (le serveur refuse en 402 : la grille des offres s'ouvre). Rien ne part avant l'appel de `lancer` ; un
 * lancement refusé, annulé ou resté sans confirmation ne change pas le lot ouvert.
 */
export function useLancerLecture(project: Project) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [showPaywall, setShowPaywall] = useState(false)
  const [paywallMessage, setPaywallMessage] = useState<string | null>(null)
  const [analysisError, setAnalysisError] = useState<string | null>(null)
  const [isAnalyzing, setIsAnalyzing] = useState(false)
  // La demande est envoyée au serveur : l'analyse ne s'annule plus.
  const [envoyee, setEnvoyee] = useState(false)
  const [demande, setDemande] = useState<DemandeConfirmation | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  // Le flux de progression ne fait que remplir la fenêtre. La fin de la lecture des pièces, de la recherche des lots, ou l'échec
  // d'une analyse précédente y passent aussi : seule la réponse du serveur au lancement fait quitter l'écran.
  const analysisSse = useProgressStream(project.id, { enabled: isAnalyzing })

  // L'échec se montre là où est le doigt : au téléphone, « Analyser le dossier » est dans la barre du bas et le message de
  // l'étape, sous l'en-tête, restait 119 px au-dessus de l'écran (testeur débutant, 11/11 : « le bouton semble sans effet »).
  // Dès qu'un échec est dit, l'écran défile jusqu'à lui et le lecteur d'écran l'annonce (le message porte role="alert").
  useEffect(() => {
    if (!analysisError || typeof document === 'undefined') return
    const t = requestAnimationFrame(() => {
      const message = document.querySelector<HTMLElement>('main [data-message="erreur"]')
      message?.scrollIntoView({ block: 'center', behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
    })
    return () => cancelAnimationFrame(t)
  }, [analysisError])

  const annuler = () => {
    abortRef.current?.abort()
    setIsAnalyzing(false)
    setAnalysisError('Vous avez annulé l’analyse.')
  }

  /**
   * `confirme` : le coût que l'utilisateur vient de confirmer (null au premier passage : l'estimation précède alors le lancement).
   */
  const demarrer = async (corps: LotsAAnalyser, confirme: number | null) => {
    setAnalysisError(null)
    setDemande(null)
    setEnvoyee(false)
    setIsAnalyzing(true)
    const abort = new AbortController()
    abortRef.current = abort
    try {
      let ready = false
      while (!ready) {
        if (abort.signal.aborted) return
        const { data } = await api.get<{ total: number; extracted: number; ready: boolean }>(
          `/projects/${project.id}/extraction-status`,
        )
        if (data.ready) { ready = true } else { await new Promise((r) => setTimeout(r, 2000)) }
      }
      if (abort.signal.aborted) return
      // Le coût est annoncé AVANT le lancement : plus d'une analyse, rien ne part sans confirmation (1a-3).
      // L'analyse est DÉTACHÉE côté serveur (thread) : le POST répond « started » immédiatement et le run survit à
      // tout — navigation, reload, connexion coupée. On rejoint l'écran d'analyse, qui suit la progression via SSE.
      const { estimer, lancer: envoyer } = portsAnalyse(project.id, corps)
      const issue = await lancerAvecDevis({
        estimer,
        lancer: (cout) => { abort.signal.throwIfAborted(); setEnvoyee(true); return envoyer(cout) },
      }, confirme)
      if (issue.issue === 'lance') {
        await relireApresLancement(queryClient, project.id)
        navigate(`/projects/${project.id}/analysis`)
        return
      }
      if (abort.signal.aborted) return
      // Rien n'est parti : l'écran redevient celui d'avant le clic.
      setIsAnalyzing(false)
      if (issue.issue === 'plafond') {
        setAnalysisError(`${MSG_PLAFOND_DUR} ${RIEN_DECOMPTE}`)
        return
      }
      setDemande({ corps, devis: issue.devis, phraseServeur: issue.phraseServeur })
    } catch (err) {
      if (abort.signal.aborted) return
      setIsAnalyzing(false)
      // Jamais le message brut ni un objet sérialisé (Q-01) : la phrase du serveur quand il explique son refus, sinon la nôtre.
      const texte = sansJargonIA(await messageErreur(err, 'L’analyse n’a pas pu démarrer. Réessayez dans quelques minutes.'))
      // 1.2 — quota appliqué par le serveur : son refus ouvre le choix d'une offre
      if (axios.isAxiosError(err) && err.response?.status === 402) {
        setPaywallMessage(texte)
        setShowPaywall(true)
        return
      }
      // Le serveur a répondu par un refus : il refuse AVANT tout décompte (routers/analysis.py : estimation, garde de quota,
      // pré-vol IA en 503, lecture déjà en cours en 409, puis seulement `quota.consume`). On le dit. Sans réponse (coupure,
      // délai), on ne l'affirme pas.
      const refuse = axios.isAxiosError(err) && REFUS_AVANT_DECOMPTE.includes(err.response?.status ?? 0)
      setAnalysisError(refuse ? `${texte} ${RIEN_DECOMPTE}` : texte)
      // Sans réponse, l'analyse a pu partir : l'AO relu le montre.
      if (!refuse) void queryClient.invalidateQueries({ queryKey: ['projects', project.id], exact: true })
    }
  }

  /** `lotIds` : les lots à lire ; aucun : le dossier entier. `noms` : ceux des lots ajoutés à la main. */
  const lancer = (lotIds: readonly string[], noms?: Record<string, string>) =>
    demarrer({ lots: lotIds.length > 0 ? [...lotIds] : [TOUS], noms }, null)

  // La fenêtre de confirmation : « Lancer (N analyses) » relance avec le chiffre annoncé ; « Annuler » ne décompte rien.
  const confirmer = () => {
    if (demande) void demarrer(demande.corps, demande.devis.unites)
  }
  const refuser = () => setDemande(null)

  return {
    lancer, annuler: envoyee ? undefined : annuler, isAnalyzing, analysisError, analysisSse,
    demande, confirmer, refuser,
    showPaywall, paywallMessage, fermerPaywall: () => setShowPaywall(false),
  }
}

export type LectureEnCours = ReturnType<typeof useLancerLecture>
