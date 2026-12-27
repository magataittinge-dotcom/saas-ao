import { useAvisAttente } from '@/hooks/useAvisAttente'
import { useState, useRef, useMemo, useCallback, useEffect } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { Pencil } from 'lucide-react'
import axios from 'axios'
import { memoireDepuisReponse } from '@/lib/memoireLecture'
import { api } from '@/services/api'
import { libellePassagesACompleter } from '@/lib/passagesACompleter'
import FormulaireMemoire from '@/components/project/FormulaireMemoire'
import BarreEtape, { BoutonSuite } from '@/components/project/BarreEtape'
import { type PreflightSelection } from '@/components/project/MemoirePreflight'
import { corpsGeneration, variablesDuMemoire, type VariablesMemoire } from '@/lib/memoireGeneration'
import ProgressDisplay, { type StepDescriptor } from '@/components/common/ProgressDisplay'
import { useChecklist } from '@/hooks/useChecklist'
import { useProgressStream } from '@/hooks/useProgressStream'
import SubscriptionWall from '@/components/common/SubscriptionWall'
import PlanningDuMemoire from '@/components/memoire/PlanningDuMemoire'
import RelectureMemoire from '@/components/memoire/RelectureMemoire'
import {
  ActionsBarreTel, BandeResume, BilanBarre, GabaritEtape, SectionEtape, type CarteResume,
} from '@/components/etape'
import { Bouton } from '@/components/ui/bouton'
import { EtatErreur } from '@/components/ui/etats'
import { Message } from '@/components/ui/message'
import { Squelette, SqueletteLignes } from '@/components/ui/squelette'
import { carteLimite, carteLongueur, resteDeLaPlace, type LongueurMemoire } from '@/lib/longueurMemoire'
import { ETAT_A_VERIFIER, ETAT_PRET, horsDuPlanDemande, versLeDossier, type SourcePlan, type VuePlan } from '@/lib/planMemoire'
import type { Project, MemoireTechnique, MemoireContent, Reference } from '@/types'
import { referencesRetrouvees, sectionsBreves } from '@/lib/memoireControles'
import { partieDuPlanning, phasesRangees } from '@/lib/planningTravaux'
import { sectionsDuContenu, sommaireMemoire } from '@/lib/memoireSections'
import SommaireMemoire from '@/components/memoire/SommaireMemoire'
import ControlesTexte from '@/components/memoire/ControlesTexte'
import { DocumentView } from '@/components/memoire/DocumentMemoire'
import EditeurMemoire from '@/components/memoire/EditeurMemoire'
import ConfirmationRefaire, { type CibleRefaire } from '@/components/memoire/RefaireSection'
import { etatsDuMemoire, type EtatPartie, type EtatsSections } from '@/lib/memoireEtats'
import { useSourceChamp } from '@/hooks/useSourceChamp'
import { useMedia } from '@/hooks/useMedia'
import { autresLots, phraseOccupe, pourLeLot } from '@/lib/lotsSuivis'
import type { RattachementCriteres } from '@/lib/memoireCriteres'
import { pourcent } from '@/lib/utils'
import type { CriticalFieldsPayload } from '@/components/project/CriticalBanner'
import { avertirAvantRedaction } from '@/lib/usageIA'
import { parCommandes, planningDemande } from '@/lib/formeMarche'

export { DocumentView }

const MEMOIRE_GEN_STEPS: StepDescriptor[] = [
  { key: 'preparing',  label: 'Synorix relit votre dossier',     estimated_s: 3 },
  { key: 'generating', label: 'Synorix rédige chaque partie',    estimated_s: 120 },
  { key: 'finalizing', label: 'Synorix met le mémoire en forme', estimated_s: 5 },
]

const TITRE = 'Rédiger le mémoire'

/** Le plan que la rédaction suivra. Celui de l'acheteur l'est même sans validation, comme tout plan dont le mémoire a une limite de pages
 *  (services/plan_dossier, `_plan_suivi`). */
function cartePlan(plan: VuePlan | null): CarteResume {
  if (!plan) return { libelle: 'Plan', valeur: 'Plan du modèle', detail: 'Le plan du modèle sera suivi.' }
  const n = plan.resume.parties
  const carte = { libelle: 'Plan', valeur: `${n} partie${n > 1 ? 's' : ''}`, etat: ETAT_A_VERIFIER }
  if (horsDuPlanDemande(plan)) return { ...carte, detail: 'Votre plan ne suit pas celui que l’acheteur demande.' }
  if (plan.valide) return { ...carte, etat: ETAT_PRET, detail: 'Plan validé\u00a0: la rédaction le suit.' }
  const suite = plan.chapitres.length > 0 ? 'la rédaction suivra quand même ses chapitres'
    : plan.limite_pages ? 'la rédaction suivra quand même ses parties' : 'le plan du modèle sera suivi'
  return { ...carte, detail: `Plan non validé\u00a0: ${suite}.` }
}

/** Les cartes de l'écran de préparation : le plan et la longueur que la rédaction suivra, le poids dans la note, ce qu'elle décompte. */
export function cartesPreparation(plan: VuePlan | null, techPct: number, voir?: (s: SourcePlan) => void): CarteResume[] {
  return [
    cartePlan(plan),
    plan ? carteLimite(plan, voir) : { libelle: 'Longueur', valeur: 'Celle du plan' },
    techPct > 0
      ? { libelle: 'Poids dans la note', valeur: `${techPct} %`, detail: 'Pondération hors prix relevée dans le règlement.' }
      : { libelle: 'Poids dans la note', valeur: 'Non précisé', detail: 'Le règlement ne donne pas de pondération.' },
    { libelle: 'Abonnement', valeur: '1 unité', detail: 'Un mémoire décompte 1 unité, au succès de la rédaction.' },
  ]
}

/**
 * Les cartes du mémoire rédigé : avancement, critères traités, parties à refaire, longueur. `passages` : le compte du
 * serveur (celui de l'Export) ; la carte « Rédaction » dit alors la même phrase que l'Export, mot pour mot.
 */
export function cartesRedaction({ version, completionPct, rattachement, nbARefaire, longueur, passages }: {
  version: number
  completionPct: number
  passages?: number | null
  rattachement: RattachementCriteres | undefined
  nbARefaire: number
  longueur: CarteResume
}): CarteResume[] {
  const total = rattachement?.sous_criteres.length ?? 0
  const traites = rattachement?.sous_criteres.filter((s) => s.traite).length ?? 0
  const aCompleter = libellePassagesACompleter(passages)
  return [
    {
      // tout est rédigé : la case le dit en mots, sans jauge pleine (jury, tour 3 : « 100 % » et une barre pleine au-dessus
      // de « 135 passages à compléter » se contredisaient)
      libelle: 'Rédaction', valeur: completionPct >= 100 ? 'Toutes les parties' : `${completionPct} %`,
      jauge: completionPct >= 100 ? undefined : { rempli: completionPct, total: 100 },
      etat: aCompleter ? ETAT_A_VERIFIER : undefined, detail: aCompleter ?? `Version ${version}`,
    },
    total > 0
      ? {
        libelle: 'Critères du règlement', valeur: `${traites} sur ${total}`, etat: traites === total ? ETAT_PRET : ETAT_A_VERIFIER,
        jauge: traites === total ? undefined : { rempli: traites, total }, detail: traites === total ? 'Chaque sous-critère est traité.' : `${total - traites} à couvrir`,
      }
      : { libelle: 'Critères du règlement', valeur: 'Non détaillés', detail: 'Le règlement ne détaille pas de sous-critères.' },
    nbARefaire > 0
      ? { libelle: 'Parties à refaire', valeur: String(nbARefaire), etat: ETAT_A_VERIFIER, detail: 'Marquées « À refaire » dans le sommaire.' }
      : { libelle: 'Parties à refaire', valeur: 'Aucune', rien: 'Aucune', etat: ETAT_PRET, detail: 'Toutes les parties sont rédigées.' },
    longueur,
  ]
}

interface Props { project: Project }

/** Après l'échec d'une rédaction : ce qui s'est passé et que rien n'est décompté (même phrase que le serveur, routers/memoire.py). */
const ECHEC_REDACTION = 'La rédaction du mémoire s’est arrêtée avant la fin. Rien n’a été décompté de votre abonnement.'

export default function StepMemoire({ project }: Props) {
  const navigate = useNavigate()
  const avisAttente = useAvisAttente('mémoire')
  // Au téléphone, l'action principale est portée par la barre du bas (« Suivant : Export ») : l'en-tête ne la monte pas, pour
  // que le bouton de suite garde l'aplat (il le cède dès qu'un autre bouton principal est monté, même caché).
  const tel = useMedia('(max-width: 768px)')
  const queryClient = useQueryClient()
  // Le lot de cet écran, joint à chaque demande : ce qui s'écrit ici va dans son mémoire, même si un autre lot s'ouvre entre-temps.
  const params = pourLeLot(project)
  const [showPaywall, setShowPaywall] = useState(false)
  const [paywallMessage, setPaywallMessage] = useState<string | null>(null)
  // Ce que l'utilisateur a saisi ici ; rien encore : les valeurs rangées avec le mémoire (relues après un rechargement).
  const [saisie, setSaisie] = useState<VariablesMemoire | null>(null)
  const [showEditor, setShowEditor] = useState(false)
  const [editedContent, setEditedContent] = useState<MemoireContent | null>(null)
  const [genError, setGenError] = useState<string | null>(null)
  // La rédaction lancée s'est arrêtée avant la fin (pas un refus au lancement) : le geste devient « Relancer la rédaction ».
  const [echecRun, setEchecRun] = useState(false)
  // Run DÉTACHÉ : `running` couvre le lancement local ; après un reload,
  // project.processing_status === 'generating' reprend le relais (même
  // architecture que l'analyse).
  const [running, setRunning] = useState(false)
  const [activeSection, setActiveSection] = useState('preambule')
  const docRef = useRef<HTMLDivElement | null>(null)

  // Le mémoire. 204 = pas encore de mémoire (R31) : un état normal. Toute autre panne est une ERREUR, jamais « pas de
  // mémoire » : l'écran ne propose pas de rédiger par-dessus un mémoire qu'il n'a pas su lire (audit F-03).
  const requeteMemoire = useQuery({
    queryKey: ['memoire', project.id, project.selected_lot],
    queryFn: async () => {
      const res = await api.get<MemoireTechnique | ''>(`/projects/${project.id}/memoire`, { params })
      return memoireDepuisReponse<MemoireTechnique>(res.status, res.data)
    },
    retry: false,
  })
  const { data: memoire, isLoading } = requeteMemoire
  const variables = saisie ?? variablesDuMemoire(memoire?.variables)

  // « N passages à compléter avant le dépôt » et la longueur : une seule source, les comptes du serveur que lit aussi
  // l'Export (`memoire_info` du détail d'export, même calcul serveur), par leur lecture légère (le détail pesait
  // 194 Ko pour ces quelques nombres) ; la clé commence par celle du détail : ce qui le relit relit aussi les comptes. Elle
  // part avec le mémoire, sans l'attendre (`null` sans mémoire).
  const { data: comptesExport, isError: comptesEnEchec } = useQuery({
    queryKey: ['export-detail', project.id, 'memoire-info'],
    queryFn: async () => (await api.get<({ passages_a_completer: number } & LongueurMemoire) | null>(`/projects/${project.id}/export/memoire-info`)).data,
  })

  // Fetch profile stats
  const { data: profileStats } = useQuery({
    queryKey: ['memoire-config-stats'],
    queryFn: async () => {
      const { data } = await api.get<{ filled: number; total: number; nom_entreprise: string | null }>('/memoire-config/stats')
      return data
    },
  })

  // E1 — sous-critères du RC rattachés aux parties (calcul serveur, sans IA) ; la clé commence par celle du
  // mémoire : toute modification enregistrée la relit. Elle part avec le mémoire, sans l'attendre (sans mémoire : 200,
  // listes vides).
  const { data: rattachement } = useQuery({
    queryKey: ['memoire', project.id, 'criteres'],
    queryFn: async () => (await api.get<RattachementCriteres>(`/projects/${project.id}/memoire/criteres`)).data,
    retry: false,
  })
  // Source des critères dans le règlement (même requête que le bandeau de l'analyse) : « Voir dans le dossier ». Elle part
  // avec le mémoire, sans l'attendre (le dossier est lu : la lecture existe).
  const { data: champsCritiques } = useQuery({
    queryKey: ['critical-fields', project.id],
    queryFn: async () => (await api.get<CriticalFieldsPayload>(`/projects/${project.id}/critical-fields`)).data,
    retry: false,
  })
  const sourceCriteres = champsCritiques?.fields.criteres?.source ?? null
  const usage = avertirAvantRedaction(champsCritiques?.fields.usage_ia)
  const source = useSourceChamp(project.id)

  const displayContent: MemoireContent | null = editedContent ?? memoire?.content_json ?? null
  // 1.9 — sommaire tiré des vrais titres (chaque entrée mène à la section de même nom)
  const sommaire = useMemo(() => (displayContent ? sommaireMemoire(displayContent) : []), [displayContent])
  const criteres = useMemo(() => project.criteres_jugement ?? [], [project.criteres_jugement])

  // B4 — l'état du plan (validé ou non) : lu seulement, pour le dire en tête de l'écran. Sans plan, le modèle standard est suivi.
  const { data: pieces, isError: piecesIllisibles } = useChecklist(project.id)
  const { data: plan } = useQuery({
    queryKey: ['plan-memoire', project.id, project.selected_lot],
    queryFn: async () => (await api.get<VuePlan>(`/projects/${project.id}/plan-memoire`, { params })).data,
    retry: false,
  })

  // Poids total hors prix : la part de la note que le mémoire peut capter
  const techPct = useMemo(
    () => Math.round(criteres.filter((c) => !c.nom.toLowerCase().includes('prix')).reduce((s, c) => s + (c.poids ?? 0), 0)),
    [criteres],
  )

  // Part des sections qui portent un texte
  const completionPct = useMemo(() => {
    if (!displayContent) return 0
    const allSections: string[] = []
    const a = displayContent.partie_a as Record<string, string>
    const b = displayContent.partie_b as Record<string, string>
    const c = displayContent.partie_c as Record<string, string>
    const parts = [a, b, c]
    for (const part of parts) {
      if (!part) continue
      for (const val of Object.values(part)) allSections.push(val)
    }
    if (displayContent.preambule) allSections.push(displayContent.preambule)
    const filled = allSections.filter((v) => v && v.trim().length > 10).length
    return allSections.length > 0 ? Math.round((filled / allSections.length) * 100) : 0
  }, [displayContent])

  // Contrôles du texte (1.3) : deux contrôles calculés sur le texte, rien d'inventé
  const { data: references = [] } = useQuery({
    queryKey: ['references'],
    queryFn: async () => (await api.get<Reference[]>('/references')).data,
  })
  const breves = useMemo(
    () => (displayContent && resteDeLaPlace(comptesExport) ? sectionsBreves(displayContent, sectionsDuContenu(displayContent)) : null),
    [displayContent, comptesExport],
  )
  const controleRefs = useMemo(
    () => (displayContent
      ? { ...referencesRetrouvees(displayContent, references.filter((r) => r.is_reference)), partie: Boolean(displayContent.partie_a?.references?.trim()) }
      : null),
    [displayContent, references],
  )

  // C9a — dernière sélection du pre-flight (overrides locaux, refs, propagation)
  const preflightRef = useRef<PreflightSelection>({
    profile_overrides: null, reference_ids: null, update_profile: false,
    include_organigramme: false, annexe_document_ids: null,
  })
  const handlePreflightChange = useCallback((sel: PreflightSelection) => {
    preflightRef.current = sel
  }, [])

  const { mutate: generate, isPending: isGenerating } = useMutation({
    mutationFn: () =>
      api.post<{ status: string }>(`/projects/${project.id}/memoire/generate`, corpsGeneration(variables, preflightRef.current), { params, timeout: 60_000 }),
    onSuccess: () => {
      // Contrat détaché : le POST rend "started" immédiatement, le run
      // continue côté serveur (survit navigation/reload/proxy).
      setGenError(null)
      setRunning(true)
      queryClient.invalidateQueries({ queryKey: ['projects', project.id] })
    },
    onError: (err) => {
      const detail = axios.isAxiosError(err) ? err.response?.data?.detail : null
      const texte = typeof detail === 'string' ? detail : 'La rédaction n’a pas pu démarrer. Rien n’est décompté ; réessayez dans un instant.'
      // 1.2 — quota appliqué par le serveur : son refus ouvre le choix d'une offre
      if (axios.isAxiosError(err) && err.response?.status === 402) {
        setPaywallMessage(texte)
        setShowPaywall(true)
        return
      }
      setGenError(texte)
    },
  })

  // E3 — « Rédigée » / « À refaire » : le choix du patron, tenu par le serveur (clé à part du JSON du mémoire).
  const etats = etatsDuMemoire(memoire?.content_json)
  const { mutate: definirEtat } = useMutation({
    mutationFn: async (c: { part: string; cle: string; etat: EtatPartie }) =>
      (await api.put<{ etats: EtatsSections }>(`/projects/${project.id}/memoire/sections/${c.part}/${c.cle}/etat`, { etat: c.etat }, { params })).data,
    onSuccess: (data) => {
      queryClient.setQueryData<MemoireTechnique | null | undefined>(['memoire', project.id, project.selected_lot], (ancien) =>
        ancien ? { ...ancien, content_json: { ...ancien.content_json, _etat_sections: data.etats } } : ancien)
    },
    onError: () => setGenError('Ce choix n’a pas pu être enregistré. Réessayez dans un instant.'),
  })

  // E2 — « Refaire cette partie » : confirmation, puis même suivi que la génération.
  const [aRefaire, setARefaire] = useState<CibleRefaire | null>(null)
  const { mutate: refaire, isPending: envoiRefaire } = useMutation({
    mutationFn: (c: CibleRefaire) =>
      api.post<{ status: string }>(`/projects/${project.id}/memoire/sections/${c.part}/${c.cle}/refaire`, {}, { params, timeout: 60_000 }),
    onSuccess: () => {
      setGenError(null)
      setARefaire(null)
      setRunning(true)
      queryClient.invalidateQueries({ queryKey: ['projects', project.id] })
    },
    onError: (err) => {
      setARefaire(null)
      const msg = axios.isAxiosError(err) ? err.response?.data?.detail : null
      setGenError(typeof msg === 'string' ? msg : 'Cette partie n’a pas pu être lancée. Réessayez dans un instant.')
    },
  })

  // Le run est détaché : l'état vivant est porté par processing_status
  // (reprise après reload) + le flux SSE (progression temps réel).
  const isRunning = isGenerating || running || project.processing_status === 'generating'
  const refaitUnePartie = envoiRefaire || (project.processing_detail ?? '').startsWith('refaire:')

  /** Le serveur a écrit dans le mémoire : son texte remplace celui que l'écran gardait. */
  const relireLeMemoire = () => {
    setEditedContent(null)
    queryClient.invalidateQueries({ queryKey: ['memoire', project.id] })
    queryClient.invalidateQueries({ queryKey: ['export-detail', project.id] })
  }
  const finRedaction = () => {
    setRunning(false)
    relireLeMemoire()
    queryClient.invalidateQueries({ queryKey: ['projects', project.id] })
  }
  const memoireSse = useProgressStream(project.id, {
    // Abonné une fois la demande acceptée : l'état rattrapé est alors celui de CETTE rédaction, jamais d'une précédente.
    enabled: isRunning && !isGenerating,
    onComplete: finRedaction,
    // Rédaction finie (ou en échec) avant l'abonnement : l'écran relit l'état final au lieu d'attendre une fin déjà passée.
    onRienEnCours: (fin) => {
      if (fin === 'completed') { finRedaction(); return }
      setRunning(false)
      queryClient.invalidateQueries({ queryKey: ['projects', project.id] })
    },
  })

  // Échec du run détaché → statut error explicite + relance possible,
  // jamais d'attente infinie ni de régression d'étape.
  useEffect(() => {
    if (memoireSse.phase === 'error') {
      setRunning(false)
      setEchecRun(true)
      setGenError(memoireSse.detail || ECHEC_REDACTION)
      queryClient.invalidateQueries({ queryKey: ['projects', project.id] })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [memoireSse.phase])
  // Pendant l'envoi de la demande, le flux n'est pas encore suivi : l'attente part de zéro, jamais de l'état d'une rédaction
  // précédente (relancée sur le même écran, elle affichait « Terminé » jusqu'à la réponse).
  const flux = isGenerating ? { step: null, progress: 0, detail: '', phase: 'pending' as const } : memoireSse

  const { mutateAsync: saveEdits } = useMutation({
    scope: { id: `memoire-${project.id}` },      // l'un après l'autre : un envoi plus ancien n'arrive jamais en dernier
    mutationFn: (content: MemoireContent) =>
      api.patch(`/projects/${project.id}/memoire`, { content_json: content }, { params }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['memoire', project.id] })
      queryClient.invalidateQueries({ queryKey: ['export-detail', project.id] })
    },
  })

  // 1.8 — la vue document n'adopte le texte qu'une fois l'enregistrement
  // confirmé : si le serveur refuse, elle reste à l'état précédent et le
  // texte reste dans l'éditeur (message + « Réessayer »).
  const handleEditorSave = async (contenu: MemoireContent) => {
    await saveEdits(contenu)
    setEditedContent(contenu)
  }

  const handleTocNavigate = useCallback((sectionId: string) => {
    setActiveSection(sectionId)
    document.getElementById(sectionId)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [])

  // ── Chargement, puis erreur : le titre de l'étape reste, le formulaire de rédaction ne revient jamais par défaut ──

  if (isLoading) {
    return (
      <GabaritEtape titre={TITRE} utilite="Votre mémoire, partie par partie.">
        <div role="status" aria-busy="true" className="space-y-4">
          <span className="sr-only">Chargement du mémoire</span>
          {/* la bande de cases, à sa forme : une surface, des filets, aucune valeur écrite */}
          <div aria-hidden="true" className="grid grid-cols-2 divide-bord rounded-carte border border-bord bg-surface-0 md:grid-cols-4 md:divide-x">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="grid grid-cols-1 content-start gap-3 p-5 max-md:p-4">
                <Squelette className="h-4 w-24 max-w-full" />
                <Squelette className="h-6 w-16" />
              </div>
            ))}
          </div>
          <div className="rounded-carte border border-bord bg-surface-0 px-5 py-8 sm:px-10 sm:py-12">
            <div className="mx-auto max-w-[38rem] space-y-8">
              <Squelette className="h-6 w-2/5" />
              <SqueletteLignes lignes={5} />
              <SqueletteLignes lignes={4} />
            </div>
          </div>
        </div>
      </GabaritEtape>
    )
  }

  if (requeteMemoire.isError) {
    return (
      <GabaritEtape titre={TITRE} utilite="Votre mémoire, partie par partie.">
        <EtatErreur
          titre="Le mémoire n’a pas pu s’ouvrir"
          detail="La connexion au serveur a échoué. Votre mémoire n’est pas touché : il reviendra tel que vous l’avez laissé."
          onReessayer={() => { void requeteMemoire.refetch() }} enCours={requeteMemoire.isFetching}
        />
      </GabaritEtape>
    )
  }

  const hasMemoire = !!memoire
  const lotName = project.selected_lot_name || 'Lot unique'
  const echecRedaction = !isRunning && project.processing_status === 'error'
  // L'attente couvre la page, menu des lots compris : elle garde le chemin vers les autres lots.
  const versUnAutreLot = autresLots(project).length > 0
    && <Bouton variante="discret" onClick={() => navigate(`/projects/${project.id}/lots`)}>Passer à un autre lot</Bouton>

  // ── Formulaire de rédaction (aucun mémoire encore) ─────────────

  if (!hasMemoire) {
    return (
      <>
        <SubscriptionWall open={showPaywall} onClose={() => setShowPaywall(false)} feature="memoire" message={paywallMessage} />
        {isRunning && (
          <ProgressDisplay
            variant="modal"
            title="Synorix rédige votre mémoire"
            steps={MEMOIRE_GEN_STEPS}
            currentStep={flux.step ?? 'preparing'}
            progress={flux.progress}
            detail={flux.detail || 'Vous retrouverez le mémoire ici, partie par partie.'}
            phase={flux.phase}
            avis={avisAttente}
            autreAction={versUnAutreLot}
            onArrierePlan={() => navigate('/dashboard')}
          />
        )}

        <GabaritEtape
          titre={TITRE}
          utilite="Synorix rédige chaque partie du plan, à partir de votre dossier et de Mon entreprise."
          actionsSecondaires={
            <Bouton variante="secondaire" onClick={() => navigate(`/projects/${project.id}/plan`)}>Voir le plan</Bouton>
          }
          message={usage && (
            <Message ton="attention" titre={usage.valeur} action={usage.source && (
              <Bouton variante="lien" onClick={() => source.ouvrir(usage.source!)}>Voir dans le dossier</Bouton>
            )}>
              {usage.precision}
            </Message>
          )}
          resume={<BandeResume libelle="Résumé de la rédaction" cartes={cartesPreparation(plan ?? null, techPct, versLeDossier(source.ouvrir))} />}
          panneau={source.panneau}
        >
          {criteres.length > 0 && (
            <SectionEtape titre="Ce que le règlement note">
              <ul className="flex flex-wrap gap-x-5 gap-y-1 text-sm text-fg-2" aria-label="Critères relevés dans le règlement">
                {criteres.map((c) => (
                  <li key={c.nom}>{c.nom}{c.poids != null && <> · <span className="chiffres font-medium text-fg">{pourcent(c.poids)}</span></>}</li>
                ))}
              </ul>
            </SectionEtape>
          )}
          <SectionEtape titre="Vos informations pour ce mémoire">
            <FormulaireMemoire
              projectId={project.id}
              delaiDuDossier={champsCritiques?.fields.delai_execution?.value}
              parCommandes={parCommandes(champsCritiques?.fields.forme_marche)}
              planningDemande={piecesIllisibles || planningDemande(pieces, criteres)}
              visite={champsCritiques?.fields.visite_site?.value}
              variables={variables}
              onVariables={setSaisie}
              onPreflight={handlePreflightChange}
              stats={profileStats ?? null}
              hasMemoire={false}
              enCours={isRunning}
              attente={phraseOccupe(project, 'rédiger ce mémoire')}
              erreur={genError || echecRedaction
                ? (genError ?? (project.processing_detail || ECHEC_REDACTION))
                : null}
              echec={echecRun || (echecRedaction && !genError)}
              onGenerer={() => {
                setGenError(null)
                setEchecRun(false)
                generate()
              }}
              onVoirSource={source.ouvrir}
            />
          </SectionEtape>
        </GabaritEtape>
      </>
    )
  }

  // ── Le mémoire : la feuille au centre, le sommaire et les contrôles autour ─────────────────────

  const sommaireProps = {
    entrees: sommaire, activeSection, onNavigate: handleTocNavigate,
    criteres: rattachement, sourceCriteres, onOpenSource: source.ouvrir, etats,
  }
  const hotePlanning = partieDuPlanning(displayContent)
  const controlesProps = { references: controleRefs, breves, onAller: handleTocNavigate }

  return (
    <>
      <SubscriptionWall open={showPaywall} onClose={() => setShowPaywall(false)} feature="memoire" message={paywallMessage} />
      {isRunning && (
        <ProgressDisplay
          variant="modal"
          title={refaitUnePartie ? 'Synorix refait cette partie' : 'Synorix rédige votre mémoire'}
          steps={MEMOIRE_GEN_STEPS}
          currentStep={flux.step ?? 'preparing'}
          progress={flux.progress}
          detail={flux.detail || 'Vous retrouverez le mémoire ici, partie par partie.'}
          phase={flux.phase}
          avis={avisAttente}
          autreAction={versUnAutreLot}
          onArrierePlan={() => navigate('/dashboard')}
        />
      )}

      {aRefaire && (
        <ConfirmationRefaire
          cible={aRefaire} enCours={envoiRefaire}
          onConfirmer={() => refaire(aRefaire)} onAnnuler={() => setARefaire(null)}
        />
      )}

      {showEditor && displayContent && (
        <EditeurMemoire content={displayContent} projectId={project.id} lot={params.lot} onSave={handleEditorSave} onClose={() => setShowEditor(false)} />
      )}

      <GabaritEtape
        titre={TITRE}
        utilite={`${lotName} : relisez, retouchez, refaites une partie, puis passez à l’export.`}
        actionPrincipale={tel ? undefined : (
          <Bouton variante="principal" large onClick={() => navigate(`/projects/${project.id}/export`)}>Passer à l’export</Bouton>
        )}
        actionsSecondaires={
          <>
            <RelectureMemoire projectId={project.id} lot={params.lot} onRempli={relireLeMemoire} />
            <Bouton variante="secondaire" onClick={() => setShowEditor(true)}>
              <Pencil aria-hidden /> Modifier le texte
            </Bouton>
            <Bouton variante="lien" onClick={() => navigate(`/projects/${project.id}/plan`)}>Voir le plan</Bouton>
          </>
        }
        message={genError
          ? <Message ton="erreur" onFermer={() => setGenError(null)}>{genError}</Message>
          : echecRedaction
            ? <Message ton="erreur">La dernière rédaction n’a pas abouti. Le texte ci-dessous est celui d’avant ; refaites la partie voulue quand vous voulez.</Message>
            : undefined}
        resume={
          <BandeResume
            libelle="Résumé du mémoire"
            cartes={cartesRedaction({
              version: memoire!.version, completionPct, rattachement, nbARefaire: Object.keys(etats ?? {}).length,
              longueur: carteLongueur(comptesExport, comptesEnEchec, versLeDossier(source.ouvrir)), passages: comptesExport?.passages_a_completer,
            })}
          />
        }
        barre={
          <BarreEtape className="justify-between gap-3">
            <BilanBarre
              bureau={<span className="text-sm text-fg-2">Version {memoire!.version} · {completionPct}&nbsp;% rédigé</span>}
              tel={<span className="truncate text-sm text-fg-2">Version {memoire!.version}</span>}
            />
            <ActionsBarreTel>
              <BoutonSuite etape="Export" onClick={() => navigate(`/projects/${project.id}/export`)} />
            </ActionsBarreTel>
          </BarreEtape>
        }
      >
        {displayContent && (
          <div className="flex min-w-0 items-start gap-8">
            <div className="hidden shrink-0 self-stretch xl:block">
              <SommaireMemoire {...sommaireProps} />
            </div>

            <div className="min-w-0 flex-1 space-y-3">
              <div className="xl:hidden">
                <SommaireMemoire repliable {...sommaireProps} />
              </div>
              <DocumentView content={displayContent} project={project} titre={memoire?.titre} docRef={docRef} onRefaire={setARefaire} refaireDesactive={isRunning} etats={etats} onEtat={(c, e) => definirEtat({ ...c, etat: e })}
                apres={hotePlanning ? { [hotePlanning]: <PlanningDuMemoire projectId={project.id} params={params} phases={phasesRangees(memoire?.variables?.gantt_phases)} desactive={isRunning} onRange={relireLeMemoire} /> } : undefined} />
              {/* A14 — sous 1 024 px, les contrôles du texte passent sous le document, repliés */}
              <ControlesTexte repliable className="lg:hidden" {...controlesProps} />
            </div>

            {/* Les contrôles cèdent la place au dossier quand « Voir dans le dossier » est ouvert */}
            {!source.ouvert && <ControlesTexte className="hidden shrink-0 lg:block" {...controlesProps} />}
            {source.panneau}
          </div>
        )}
      </GabaritEtape>
    </>
  )
}
