import { useCallback, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useLocation } from 'react-router-dom'
import { Lock, RefreshCw } from 'lucide-react'
import { api } from '@/services/api'
import { useCompleteStep } from '@/hooks/useProject'
import CandidatureSectionVault from '@/components/project/CandidatureSectionVault'
import CandidatureSectionTemplates from '@/components/project/CandidatureSectionTemplates'
import TableauxDePrix from '@/components/project/TableauxDePrix'
import EquipeDossier from '@/components/project/EquipeDossier'
import { ActionsBarre, BilanBarre, BoutonSuite } from '@/components/project/BarreEtape'
import { ListePieces } from '@/components/project/LignePiece'
import { GabaritEtape, BarreEtape, SectionEtape, ActionsBarreTel } from '@/components/etape'
import { EtapeSansAnalyse } from '@/components/project/EtapeSansAnalyse'
import { SqueletteListe } from '@/components/project/SqueletteListe'
import { actionEtape } from '@/lib/intelligence/action'
import { Bouton } from '@/components/ui/bouton'
import { EtatErreur } from '@/components/ui/etats'
import { Message } from '@/components/ui/message'
import { comptesDetailles, comptesTableaux, phraseComptesUtiles, phraseResumePieces } from '@/lib/resumePieces'
import VaultPickerModal from '@/components/project/VaultPickerModal'
import PanneauSource, { type SelectionSource } from '@/components/project/source/PanneauSource'
import { piecesComptees } from '@/components/project/NonConcerne'
import { comptesPieces } from '@/lib/statutPiece'
import { echeanceAO } from '@/lib/echeance'
import type { Project, ChecklistItem, Document } from '@/types'
import { messageActualisation, type EtatActualisation } from '@/lib/actualisation'
import { nomLot } from '@/lib/nomsPieces'
import { relireAO } from '@/lib/relireAO'

interface Props { project: Project }

export default function StepVerification({ project }: Props) {
  const navigate = useNavigate()
  const location = useLocation()
  const queryClient = useQueryClient()
  // Ouvre le coffre-fort en conservant le chemin de retour vers CETTE étape.
  const openVaultPage = () =>
    navigate(`/vault?returnTo=${encodeURIComponent(location.pathname)}`)
  const completeStep = useCompleteStep(project.id)
  const isAlreadyDone = project.completed_steps?.['4'] === true
  const decisionPrise = project.completed_steps?.['3'] === true || project.status === 'sans_suite'

  const requetePieces = useQuery({
    queryKey: ['checklist', project.id],
    queryFn: async () => {
      const { data } = await api.get<ChecklistItem[]>(`/projects/${project.id}/checklist`)
      return data
    },
  })
  const { isLoading } = requetePieces
  const items = useMemo(() => requetePieces.data ?? [], [requetePieces.data])

  const [pickerItem, setPickerItem] = useState<ChecklistItem | null>(null)

  // « Voir dans le DCE » : le passage du RC d'où la signature (ou la condition) a été lue.
  // Le panneau est celui de l'analyse : il lit l'ancre de l'exigence d'origine côté serveur.
  const [selection, setSelection] = useState<SelectionSource | null>(null)
  const fermerSelection = useCallback(() => setSelection(null), [])
  const ouvrirSource = useCallback((item: ChecklistItem) => {
    if (!item.source_exigence_id) return
    setSelection({ type: 'exigence', id: item.source_exigence_id, titre: item.source_document ?? undefined })
  }, [])

  // Typologie 4 groupes (document_group) : à fournir / à compléter / produit
  // par Synorix / workflow dédié. Le score ne compte que fournir + completer.
  const groups = useMemo(() => {
    const g: Record<'fournir' | 'completer' | 'synorix' | 'workflow', ChecklistItem[]> = {
      fournir: [], completer: [], synorix: [], workflow: [],
    }
    for (const item of items) {
      const key = (item.document_group as keyof typeof g) in g ? (item.document_group as keyof typeof g) : 'fournir'
      g[key].push(item)
    }
    return g
  }, [items])

  const vaultItems = groups.fournir
  const templateItems = groups.completer

  // Complétion = pièces sous responsabilité de l'entreprise (fournir + completer),
  // hors « Non concerné » (comme le score du serveur).
  const scored = piecesComptees([...vaultItems, ...templateItems])
  // « Prêt » : fait vérifié par le serveur (plan du ZIP), comme à l'Export. Les pièces
  // « Si concerné », « Facultatif » et « Pour l'attribution » ne sont pas à joindre maintenant.
  const echeance = echeanceAO(project)?.date?.slice(0, 10) ?? null
  // UN SEUL calcul des comptes (résumé, barre du bas, liste) : prêtes + à joindre + à renouveler = pièces demandées au dépôt
  const comptes = comptesDetailles(scored, echeance)
  const { aJoindre, pretes } = comptesPieces(scored, echeance)
  const tableaux = comptesTableaux(groups.workflow)

  // ── Mutations ───────────────────────────────────────────────────
  const refresh = () => relireAO(queryClient, project.id)

  // R18 — « Actualiser » dit ce qu'il a fait : en cours, à jour, ou combien de pièces au lieu de combien.
  const [actualisation, setActualisation] = useState<EtatActualisation | null>(null)
  const nombreDePieces = (liste: ChecklistItem[]): number => {
    const suivies = liste.filter((i) => ['fournir', 'completer'].includes(i.document_group ?? 'fournir'))
    const c = comptesPieces(piecesComptees(suivies), echeance)
    return c.aJoindre + c.pretes
  }
  const actualiser = async () => {
    const avant = aJoindre + pretes
    setActualisation({ etat: 'en_cours' })
    try {
      await api.post(`/projects/${project.id}/checklist/regenerate`)
      await refresh()
      const apres = nombreDePieces(queryClient.getQueryData<ChecklistItem[]>(['checklist', project.id]) ?? [])
      setActualisation({ etat: 'fait', avant, apres })
    } catch {
      setActualisation({ etat: 'echec' })
    }
  }

  const handleLinkVaultDoc = async (doc: Document) => {
    if (!pickerItem) return
    await api.put(
      `/projects/${project.id}/checklist/${pickerItem.id}/link`,
      { document_id: doc.id },
    )
    await refresh()
  }

  // « Choisir » → téléverser un NOUVEAU fichier pour cette pièce : on l'ajoute
  // au coffre-fort (avec le type de la pièce) puis on le rattache à l'exigence.
  const handleUploadNewVaultDoc = async (file: File) => {
    if (!pickerItem) return
    const fd = new FormData()
    fd.append('file', file)
    fd.append('type', pickerItem.document_type_required || 'autre')
    const { data: doc } = await api.post<Document>('/documents', fd)
    await api.put(
      `/projects/${project.id}/checklist/${pickerItem.id}/link`,
      { document_id: doc.id },
    )
    await refresh()
  }

  const TITRE = 'Réunir les pièces'
  const UTILITE = 'Ce que le règlement demande : les pièces de votre coffre-fort et les formulaires de l’acheteur à compléter. Synorix les range dans le dossier de candidature.'

  // ── Chargement → erreur → rien à montrer → contenu (une erreur n'est jamais « le dossier n'est pas lu ») ──
  if (isLoading) return (
    <GabaritEtape titre={TITRE} utilite={UTILITE}>
      <div aria-busy="true"><SqueletteListe parFamilles phrase="Synorix ouvre la liste des pièces demandées par le règlement." /></div>
    </GabaritEtape>
  )

  if (requetePieces.isError && requetePieces.data === undefined) return (
    <GabaritEtape titre={TITRE} utilite={UTILITE}>
      <EtatErreur
        titre="Les pièces n’ont pas pu se charger"
        detail="Vos pièces et votre coffre-fort restent en place. Si un nouvel essai ne suffit pas, rechargez la page."
        // la carte à la largeur de sa phrase (jury, tour 3 : 1 200 px pour deux lignes)
        className="max-w-3xl"
        onReessayer={() => { void requetePieces.refetch() }}
        enCours={requetePieces.isFetching}
      />
    </GabaritEtape>
  )

  // La liste des pièces est établie par Synorix à la fin de la lecture du dossier : vide, c'est que le dossier n'est pas lu.
  if (items.length === 0) return (
    <GabaritEtape titre={TITRE} utilite={UTILITE}>
      {/* Le même état que Lots et Décider d'un AO sans analyse : Synorix le dit, une action, celle qui fait avancer l'AO. */}
      <EtapeSansAnalyse project={project} cas={actionEtape(project).segment === 'upload' ? 'sans-depot' : 'analyse-non-lancee'} viendra={['Les pièces à réunir']}>
        Les pièces à réunir apparaîtront ici : Synorix les relève dans le règlement pendant l’analyse du dossier.
      </EtapeSansAnalyse>
    </GabaritEtape>
  )

  // ── L'action de l'étape : en tête à l'ordinateur, dans la barre du bas au téléphone (la même place qu'à Dépôt, Lots, Décider) ──
  const suite = () => (
    <BoutonSuite
      etape="Plan"
      onClick={() =>
        isAlreadyDone
          ? navigate(`/projects/${project.id}/plan`)
          : completeStep.mutate(4, {
              onSuccess: () => navigate(`/projects/${project.id}/plan`),
            })
      }
      enCours={completeStep.isPending}
      enCoursLibelle="Validation…"
    />
  )
  const bilan = phraseComptesUtiles(comptes, tableaux)
  const bottomBar = (
    <BarreEtape>
      <BilanBarre bureau={null} tel={bilan ? <span className="truncate">{bilan}</span> : undefined} />
      <ActionsBarre>
        <ActionsBarreTel>{suite()}</ActionsBarreTel>
      </ActionsBarre>
    </BarreEtape>
  )

  // ── Render ──────────────────────────────────────────────────────

  return (
    <div className={selection ? 'grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]' : undefined}>
      <div className="min-w-0">
        <GabaritEtape
          titre="Réunir les pièces"
          utilite={UTILITE}
          actionPrincipale={suite()}
          message={messageActualisation(actualisation) && actualisation?.etat !== 'en_cours' ? (
            <Message ton={actualisation?.etat === 'echec' ? 'erreur' : 'succes'} onFermer={() => setActualisation(null)}>
              {messageActualisation(actualisation)}
            </Message>
          ) : undefined}
          barre={bottomBar}
        >
          {/* Le résumé : une phrase de faits, et les deux gestes rares de la liste en liens (plus de cases « Aucune », plus de jauge vide). */}
          <div data-resume-pieces="" className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1">
            <p className="text-base text-fg">{phraseResumePieces(comptes, tableaux)}</p>
            <p className="flex flex-wrap items-center gap-x-5">
              {/* La liste se recalcule à la demande (par exemple après l'ajout d'une pièce au coffre-fort). */}
              <Bouton variante="lien" onClick={() => { void actualiser() }} enCours={actualisation?.etat === 'en_cours'} libelleEnCours="Actualisation…">
                <RefreshCw aria-hidden size={14} strokeWidth={1.5} />
                Actualiser la liste
              </Bouton>
              <Bouton variante="lien" onClick={openVaultPage}>
                <Lock aria-hidden size={14} strokeWidth={1.5} />
                Ouvrir le coffre-fort
              </Bouton>
            </p>
            {/* La décision n'est pas prise (jury, tour 1 : l'état ne se lisait que dans trois ronds gris du fil) : l'écran le dit,
                avec le geste. Une phrase du résumé, pas une alerte de plus : une alerte à la fois dans un AO. */}
            {!decisionPrise && (
              <p data-decision-a-prendre="" className="flex basis-full flex-wrap items-baseline gap-x-2 text-sm text-fg-2">
                <span>La décision n’est pas encore prise : vous pouvez déjà réunir les pièces.</span>
                <Bouton asChild variante="lien"><Link to={`/projects/${project.id}/analysis`}>Revenir à Décider</Link></Bouton>
              </p>
            )}
          </div>

          <CandidatureSectionVault
            items={vaultItems}
            onPickFromVault={(item) => setPickerItem(item)}
            onOpenVault={openVaultPage}
            onOpenSource={ouvrirSource}
            echeance={echeance}
          />

          <CandidatureSectionTemplates items={templateItems} onOpenSource={ouvrirSource} echeance={echeance} />

          {/* B3 — les habilitations et qualifications que le dossier cite, en face du profil (rien si le dossier n'en cite pas) */}
          <EquipeDossier projectId={project.id} onSource={(id, titre) => setSelection({ type: 'exigence', id, titre })} />

          <TableauxDePrix projectId={project.id} lignes={groups.workflow} echeance={echeance} onOpenSource={ouvrirSource} />

          <SynorixJalonSection items={groups.synorix} />

          {pickerItem && (
            <VaultPickerModal
              item={pickerItem}
              onClose={() => setPickerItem(null)}
              onLink={handleLinkVaultDoc}
              onUploadNew={handleUploadNewVaultDoc}
            />
          )}
        </GabaritEtape>
      </div>
      {selection && (
        <PanneauSource
          key={selection.type === 'exigence' ? selection.id : 'champ'}
          selection={selection}
          onFermer={fermerSelection}
        />
      )}
    </div>
  )
}

// ── Rédigé avec Synorix (le mémoire technique) : rien à joindre ici ─
function SynorixJalonSection({ items }: { items: ChecklistItem[] }) {
  if (items.length === 0) return null
  return (
    <SectionEtape titre="Rédigé avec Synorix" description="Ces pièces se préparent à l’étape Rédiger : rien à joindre ici.">
      <ListePieces>
        {items.map((i) => (
          <div key={i.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-5 py-3 max-sm:px-4">
            <span className="min-w-0 flex-1 basis-56 break-words font-semibold text-fg">{i.details ?? ''}</span>
            {nomLot(i.lot) && <span className="text-sm text-fg-2">{nomLot(i.lot)}</span>}
            <span className="shrink-0 text-sm text-fg-2">À l’étape Rédiger</span>
          </div>
        ))}
      </ListePieces>
    </SectionEtape>
  )
}
