import { useCallback, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useLocation } from 'react-router-dom'
import { Lock, RefreshCw } from 'lucide-react'
import { api } from '@/services/api'
import { useChecklist } from '@/hooks/useChecklist'
import { useCompleteStep } from '@/hooks/useProject'
import AutresPieces from '@/components/project/AutresPieces'
import CandidatureSectionVault from '@/components/project/CandidatureSectionVault'
import CandidatureSectionTemplates from '@/components/project/CandidatureSectionTemplates'
import PiecesAjoutees from '@/components/project/PiecesAjoutees'
import TableauxDePrix from '@/components/project/TableauxDePrix'
import SignatureLigne, { DemandeDejaDite, SignatureCommune } from '@/components/project/SignatureLigne'
import EquipeDossier from '@/components/project/EquipeDossier'
import { ActionsBarre, BilanBarre, BoutonSuite } from '@/components/project/BarreEtape'
import { ListePieces } from '@/components/project/LignePiece'
import { GabaritEtape, BarreEtape, SectionEtape, ActionsBarreTel } from '@/components/etape'
import { EtapeSansAnalyse } from '@/components/project/EtapeSansAnalyse'
import { SqueletteListe } from '@/components/project/SqueletteListe'
import { actionEtape, aMemoire } from '@/lib/intelligence/action'
import { Bouton } from '@/components/ui/bouton'
import { PastilleEtat } from '@/components/ui/pastille'
import { EtatErreur } from '@/components/ui/etats'
import { Message } from '@/components/ui/message'
import { demandeDe } from '@/lib/statutPiece'
import { phraseCadresAVenir } from '@/lib/cadreAcheteur'
import { demandeCommune } from '@/lib/passageLu'
import { comptesDuDossier, phraseComptesUtiles, phraseResumePieces } from '@/lib/resumePieces'
import VaultPickerModal from '@/components/project/VaultPickerModal'
import PanneauSource, { type SelectionSource } from '@/components/project/source/PanneauSource'
import { echeanceAO } from '@/lib/echeance'
import type { Project, ChecklistItem, Document } from '@/types'
import { messageActualisation, type EtatActualisation } from '@/lib/actualisation'
import { estAjoutee, nomLot } from '@/lib/nomsPieces'
import { relireAO, relireCoffre } from '@/lib/relireAO'
import { uploadService } from '@/services/upload'

interface Props { project: Project }

export default function StepVerification({ project }: Props) {
  const navigate = useNavigate()
  const location = useLocation()
  const queryClient = useQueryClient()
  // Ouvre le coffre-fort en conservant le chemin de retour vers CETTE étape.
  const openVaultPage = () =>
    navigate(`/vault?returnTo=${encodeURIComponent(location.pathname)}`)
  const completeStep = useCompleteStep(project)
  const isAlreadyDone = project.completed_steps?.['4'] === true
  const decisionPrise = project.completed_steps?.['3'] === true || project.status === 'sans_suite'

  const requetePieces = useChecklist(project.id)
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
    for (const item of items.filter((i) => !estAjoutee(i))) {
      const key = (item.document_group as keyof typeof g) in g ? (item.document_group as keyof typeof g) : 'fournir'
      g[key].push(item)
    }
    return g
  }, [items])

  // Ce que le dépôt exige d'abord, rangé par famille ; le reste (à l'attribution, selon le cas) à la fin de l'étape
  const auDepot = (i: ChecklistItem) => demandeDe(i) === 'a-joindre'
  const vaultItems = groups.fournir.filter(auDepot)
  const templateItems = groups.completer.filter(auDepot)
  const autres = [...groups.completer, ...groups.fournir].filter((i) => !auDepot(i))
  const ajoutees = items.filter(estAjoutee)

  // « Prêt » : fait vérifié par le serveur (plan du ZIP), comme à l'Export. Les pièces
  // « Si concerné », « Facultatif » et « Pour l'attribution » ne sont pas à joindre maintenant.
  const echeance = echeanceAO(project)?.date?.slice(0, 10) ?? null
  // UN SEUL calcul des comptes (résumé, barre du bas, fil des étapes, Décider, Déposer)
  const { pieces: comptes, tableaux } = comptesDuDossier(items, echeance)

  // ── Mutations ───────────────────────────────────────────────────
  const refresh = () => relireAO(queryClient, project.id)

  // R18 — « Actualiser » dit ce qu'il a fait : en cours, à jour, ou combien de pièces au lieu de combien.
  const [actualisation, setActualisation] = useState<EtatActualisation | null>(null)
  const actualiser = async () => {
    const avant = comptes.total
    setActualisation({ etat: 'en_cours' })
    try {
      await api.post(`/projects/${project.id}/checklist/regenerate`)
      await refresh()
      const { pieces } = comptesDuDossier(queryClient.getQueryData<ChecklistItem[]>(['checklist', project.id]) ?? [], echeance)
      setActualisation({ etat: 'fait', avant, apres: pieces.total })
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

  // « Choisir » → la fiche de « Mon entreprise » qui répond à cette pièce : le serveur la fabrique, la range au coffre-fort et la joint.
  const handleJoindreFiche = async () => {
    if (!pickerItem) return
    await api.post(`/projects/${project.id}/checklist/${pickerItem.id}/fiche`)
    void relireCoffre(queryClient)
    await refresh()
  }

  // « Choisir » → un NOUVEAU fichier pour cette pièce : il entre au coffre-fort (avec le type de la pièce), puis se rattache à
  // la ligne. Si le rattachement échoue, il est déjà dans la liste du dialogue : il se choisit, sans second dépôt.
  const handleUploadNewVaultDoc = async (file: File) => {
    if (!pickerItem) return
    const doc = await uploadService.uploadVaultDocument(file, estAjoutee(pickerItem) ? 'autre' : pickerItem.document_type_required || 'autre')
    void relireCoffre(queryClient)
    await handleLinkVaultDoc(doc)
  }

  const TITRE = 'Réunir les pièces'
  const UTILITE = 'Ce que le dossier demande : les pièces de votre coffre-fort et les formulaires de l’acheteur à compléter. Synorix les range dans le dossier de candidature.'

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
  // Mémoire écrit, le client est revenu joindre ses pièces : la suite est l'export, pas le plan.
  const memoireEcrit = aMemoire(project)
  const allerALaSuite = () => navigate(`/projects/${project.id}/${memoireEcrit ? 'export' : 'plan'}`)
  const suite = () => (
    <BoutonSuite
      etape={memoireEcrit ? 'Export' : 'Plan'}
      onClick={() => (isAlreadyDone ? allerALaSuite() : completeStep.mutate(4, { onSuccess: allerALaSuite }))}
      enCours={completeStep.isPending}
      enCoursLibelle="Validation…"
    />
  )
  const bilan = phraseComptesUtiles(comptes, tableaux)
  const bottomBar = (
    <BarreEtape>
      <BilanBarre bureau={null} tel={bilan ? <span className="line-clamp-2">{bilan}</span> : undefined} />
      <ActionsBarre>
        <ActionsBarreTel>{suite()}</ActionsBarreTel>
      </ActionsBarre>
    </BarreEtape>
  )

  // ── Render ──────────────────────────────────────────────────────

  return (
    <DemandeDejaDite.Provider value={demandeCommune(items)}>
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
            <SignatureCommune items={items} />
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

          <PiecesAjoutees projectId={project.id} lot={project.selected_lot ?? ''} items={ajoutees} echeance={echeance} onPickFromVault={setPickerItem} />

          <SynorixJalonSection items={groups.synorix} ecrit={memoireEcrit} onOpenSource={ouvrirSource} />

          <AutresPieces items={autres} onPickFromVault={setPickerItem} onOpenSource={ouvrirSource} echeance={echeance} />

          {pickerItem && (
            <VaultPickerModal
              item={pickerItem}
              onClose={() => setPickerItem(null)}
              onLink={handleLinkVaultDoc}
              onUploadNew={handleUploadNewVaultDoc}
              onJoindreFiche={handleJoindreFiche}
            />
          )}
        </GabaritEtape>
      </div>
      {selection && (
        <PanneauSource selection={selection} onFermer={fermerSelection} />
      )}
    </div>
    </DemandeDejaDite.Provider>
  )
}

/** Ce qu'une pièce demandée à part reprend du mémoire. */
const TIREES_DU_MEMOIRE: Record<string, string> = {
  planning: 'Dans son propre fichier, d’après le calendrier de votre mémoire. Le vôtre prend sa place si vous l’ajoutez avec «\u00a0Ajouter une pièce\u00a0».',
  extrait_memoire: 'Dans son propre fichier, avec ce qu’en dit votre mémoire. Le vôtre prend sa place si vous l’ajoutez sous le même nom avec «\u00a0Ajouter une pièce\u00a0».',
}

// ── Rédigé avec Synorix (le mémoire technique, le planning et les notes demandés à part) : rien à joindre ici ─
export function SynorixJalonSection({ items, ecrit, onOpenSource }: { items: ChecklistItem[]; ecrit: boolean; onOpenSource: (item: ChecklistItem) => void }) {
  if (items.length === 0) return null
  return (
    <SectionEtape titre="Rédigé avec Synorix" description="Ces pièces se préparent à l’étape Rédiger : rien à joindre ici.">
      <ListePieces>
        {items.map((i) => (
          <div key={i.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-5 py-3 max-sm:px-4">
            <div className="min-w-0 flex-1 basis-56 break-words">
              <span className="font-semibold text-fg">{i.details ?? ''}</span>
              {phraseCadresAVenir(i.cadres) && <p className="text-sm text-fg-2">{phraseCadresAVenir(i.cadres)}</p>}
              {TIREES_DU_MEMOIRE[i.document_type_required] && i.phase !== 'attribution' && (
                <p className="text-sm text-fg-2">{TIREES_DU_MEMOIRE[i.document_type_required]}{i.signature_demandee && ' Synorix ne le signe pas\u00a0: signez-le, puis ajoutez-le ainsi.'}</p>
              )}
              <SignatureLigne item={i} onOpenSource={onOpenSource} />
            </div>
            {nomLot(i.lot) && <span className="text-sm text-fg-2">{nomLot(i.lot)}</span>}
            {ecrit && i.document_type_required === 'memoire_technique'
              ? <PastilleEtat sens="vert">Rédigé</PastilleEtat>
              : <span className="shrink-0 text-sm text-fg-2">À l’étape Rédiger</span>}
          </div>
        ))}
      </ListePieces>
    </SectionEtape>
  )
}
