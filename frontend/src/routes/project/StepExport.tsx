import { useState, useEffect, useMemo, useRef } from 'react'
import { heureParis, jourCourtParis, jourLongParis } from '@/lib/dateParis'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'
import { Archive, FileDown } from 'lucide-react'
import { api } from '@/services/api'
import { verrouLancement } from '@/lib/verrouLancement'
import type { ChecklistItem, Project } from '@/types'
import DocumentViewer, { type ViewableDocument } from '@/components/project/DocumentViewer'
import EchecAction from '@/components/common/EchecAction'
import { MettreAJourStatut } from '@/components/common/MettreAJourStatut'
import { DemandeDejaDite, SignatureCommune, phraseSourceSignature } from '@/components/project/SignatureLigne'
import { demandeCommune, demandeDeSignature } from '@/lib/passageLu'
import { GabaritEtape, BandeResume, BarreEtape, BilanBarre, ActionsBarreTel, SectionEtape, EtatElement, AnalyseNonFaite, SqueletteBandeEtape, SqueletteSectionEtape } from '@/components/etape'
import { Bouton } from '@/components/ui/bouton'
import { Carte } from '@/components/ui/carte'
import { EtatErreur } from '@/components/ui/etats'
import { Message } from '@/components/ui/message'
import { cartePrix, cartesPieces, comptesDuDossier, quatreAuPlus, rangerParEtat } from '@/lib/resumePieces'
import ExigencesDuDossier, { type ExigenceExport } from '@/components/project/ExigencesDuDossier'
import {
  ligneEtatDossier, lignesDuScore, lireAvertissementsExport, phraseAVerifier, phraseDepot, phraseHorsDossier, resumeExigences, type GroupeExigences,
} from '@/lib/exportDossier'
import { messageErreur } from '@/lib/erreurs'
import { Sigle } from '@/components/common/Sigle'
import { noteDepot } from '@/lib/statutPiece'
import { EtatDePiece } from '@/components/project/LignePiece'
import { nomARemplir, nomLot } from '@/lib/nomsPieces'
import { espacesFr } from '@/lib/espacesFr'
import ControleFichiers from '@/components/project/ControleFichiers'
import { estTableauDePrix } from '@/components/project/LigneARemplir'
import { ecartsDeMontant } from '@/components/project/ControleTableau'
import TableauxDePrix from '@/components/project/TableauxDePrix'
import { enregistrerFichier, seLitDansUnOnglet } from '@/lib/fichierPiece'
import { depassements, nbPages, type LongueurMemoire } from '@/lib/longueurMemoire'
import { cadreAVerifier, lectureCadre, type CadreAcheteur } from '@/lib/cadreAcheteur'
import { LigneCadre } from '@/components/memoire/LigneCadre'
import { libellePassagesACompleter } from '@/lib/passagesACompleter'
import { echeanceAO, etatEcheance, type EcheanceSource } from '@/lib/echeance'
import { useMedia } from '@/hooks/useMedia'
import { lotOuvert, pourLeLot } from '@/lib/lotsSuivis'
import { boutonsExport, etatAO } from '@/lib/etatAO'
import { enumerer } from '@/lib/depotDossier'
import { lectureDetailExport } from '@/lib/prechargementAO'

const TITRE = 'Export du dossier'
const UTILITE = 'Le dossier de réponse, rangé dans l’ordre du règlement.'
/** Où un geste a échoué : le message se pose là, à côté de son bouton (jury, tour 1). */
type Lieu = 'dossier' | 'formats' | 'exigences'

// ─── Types ──────────────────────────────────────────────────────────────────


// Exactement ce que le ZIP contient (même plan que l'archive, côté serveur)
interface PieceZip {
  dossier: string
  nom: string
  genre: string
  document_projet_id: string | null
}

interface ProjectDocumentExportItem {
  id: string
  file_name: string
  type: string
  pdf_preview_url: string | null
}

interface MemoireExportInfo extends LongueurMemoire {
  version: number
  generated_at: string
  sections_count: number
  passages_a_completer: number
}

interface ExportDetail {
  compliance_total: number
  compliance_confirmed: number
  compliance_with_source: number
  checklist_total: number
  checklist_present: number
  has_memoire: boolean
  compliance_items: ExigenceExport[]
  /** Les mêmes lignes qu'à l'étape Pièces (GET /checklist). */
  checklist_items: ChecklistItem[]
  project_documents: ProjectDocumentExportItem[]
  pieces_zip: PieceZip[]
  memoire_info: MemoireExportInfo | null
  naming_convention: string | null
  /** Le nombre de caractères que le règlement accorde au nom d'un fichier. */
  naming_longueur?: number | null
  naming_archive?: boolean
  naming_lot?: boolean
  sans_word?: string | null
}

// ─── Ce qui entoure le téléchargement ───────────────────────────────────────

const DOSSIERS_ZIP: Record<string, string> = {
  '01_Candidature': 'Candidature',
  '02_Offre': 'Offre',
  '03_Annexes': 'Annexes',
}

/** La date de remise, pour la phrase du dépôt (A12) : « 12 novembre », « 14 h » ou « 14 h 30 », et si elle est passée. */
export function remiseDe(source: EcheanceSource | null, maintenant: Date = new Date()): { jour: string; heure: string | null; passee: boolean } | null {
  if (!source?.date) return null
  const e = etatEcheance(source, maintenant)
  const [h, m] = source.heure && e.limite ? heureParis(e.limite).split(':') : []
  return { jour: jourLongParis(source.date), heure: h ? `${Number(h)} h${m && m !== '00' ? ` ${m}` : ''}` : null, passee: e.etat === 'passee' }
}

/**
 * B1 — après le téléchargement du dossier, et seulement après : le dossier est sur l'ordinateur, il reste à le déposer
 * (hors Synorix), puis à le dire ici. « Je l'ai déposé » ouvre le dialogue de statut du socle (PATCH /projects/{id}).
 */
export function SuiteDepot({ telecharge, phrase, avertissements, onDepose }: {
  telecharge: boolean
  phrase: string
  /** Pièces écartées et points signalés par le serveur au dernier téléchargement. */
  avertissements: readonly string[]
  onDepose: () => void
}) {
  if (!telecharge) return null
  return (
    <Message ton="succes" titre="Dossier téléchargé" action={<Bouton variante="secondaire" onClick={onDepose}>Je l’ai déposé</Bouton>}>
      <p>{phrase}</p>
      {avertissements.length > 0 && (
        <ul className="mt-2 space-y-0.5" aria-label="À noter avant le dépôt">
          {avertissements.map((a) => <li key={a}>{a}</li>)}
        </ul>
      )}
    </Message>
  )
}

type LignePiece = { details?: string | null; document_type_required: string; source_kind?: string; a_relire?: boolean; motif?: string | null }

/** Ce que le dossier contient sans que l'entreprise ait rien joint : le mémoire, le planning et les notes qui en sont tirés, le cadre de réponse qui y
 *  renvoie, et le cahier de l'acheteur que le règlement demande. */
const SANS_ELLE = new Set(['memoire', 'planning', 'note', 'cadre', 'acheteur'])

/** Le nom d'une pièce. Un formulaire de l'acheteur : son nom, comme sur Pièces ; une pièce du coffre : son libellé, sinon son type. */
export const titrePiece = (item: LignePiece): string =>
  item.source_kind === 'dce_template' ? nomARemplir(item)
    : (item.details || item.document_type_required).trim()

/** Le fichier de la pièce, sa date de validité, puis qui l'a déposé et quand ; rien encore, `null`. */
export const faitsPiece = (item: Pick<ChecklistItem, 'depot_nom' | 'piece_nom' | 'depose_le' | 'depose_par'>, validite: string | null): string | null =>
  [item.depot_nom ?? item.piece_nom, validite, noteDepot(item)].filter(Boolean).join(' · ') || null

/** B7 — pourquoi un formulaire est « À relire » : une note sous le nom. */
export const notePiece = (item: LignePiece): string | null => (item.a_relire && item.motif ? espacesFr(item.motif) : null)

/** La marque que le serveur pose dans le Word et le PDF (règlement UE 2024/1689, article 50) : dite à côté des deux boutons. */
export function NoteMarqueIA() {
  return (
    <p className="max-w-prose text-xs text-fg-2">
      Le Word et le PDF portent, dans leurs propriétés, la marque des textes rédigés par une IA : le règlement européen l’impose.
      Elle ne se voit pas dans le document et ne nomme pas Synorix.{' '}
      <Link to="/verifier-un-document" target="_blank" rel="noopener noreferrer" className="underline underline-offset-4 hover:text-fg">
        Vérifier un document<span className="sr-only"> (nouvel onglet)</span>
      </Link>
    </p>
  )
}

// ─── Main component ─────────────────────────────────────────────────────────

interface Props { project: Project }

export default function StepExport({ project }: Props) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  // B1 — « Je l'ai déposé » n'apparaît qu'après un téléchargement réussi du dossier
  const [telecharge, setTelecharge] = useState(false)
  const [statutOuvert, setStatutOuvert] = useState(false)
  // Au téléphone, c'est la barre du bas qui porte « Télécharger » : l'en-tête ne monte pas le sien.
  const tel = useMedia('(max-width: 768px)')
  const [viewerIndex, setViewerIndex] = useState<number | null>(null)

  // les mêmes lectures que le préchargement d'un AO (lib/prechargementAO.ts) : au clic, elles sont souvent déjà là
  const requeteDetail = useQuery(lectureDetailExport<ExportDetail>(project.id))
  const { data: detail, isLoading } = requeteDetail

  // 1.16 — un livrable qui ne se télécharge pas : on le dit, avec « Réessayer »
  const [echec, setEchec] = useState<{ lieu: Lieu; message: string; relancer: () => void } | null>(null)
  // Le dossier n'a pas pu être téléchargé : son message est sous l'en-tête ; la page y revient (jury, tour 3 : au téléphone,
  // le bouton est dans la barre du bas, et le message restait à demi sous la barre du haut).
  useEffect(() => {
    if (echec?.lieu === 'dossier') document.querySelector('main [data-message="erreur"]')?.scrollIntoView({ block: 'center' })
  }, [echec])
  // Avertissements du dernier ZIP (pièces écartées, livrables à finaliser)
  const [avertissementsZip, setAvertissementsZip] = useState<string[] | null>(null)

  // Export « 0/N » (décision du 25/10) : l'utilisateur confirme les exigences,
  // une à une ou par groupe ; Synorix ne pose jamais « confirmée » tout seul.
  const { mutate: confirmer, isPending: confirmationEnCours } = useMutation({
    mutationFn: async (action: { item: ExigenceExport; confirmee: boolean } | { groupe: GroupeExigences }) => {
      if ('groupe' in action) {
        await api.post(`/projects/${project.id}/compliance/confirmer-groupe`, { groupe: action.groupe, lot: lotOuvert(project) })
      } else {
        await api.patch(`/projects/${project.id}/compliance/${action.item.id}`, { confirmee: action.confirmee })
      }
    },
    onMutate: () => setEchec(null),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['export-detail', project.id] }),
    onError: async (err, action) => setEchec({
      lieu: 'exigences', message: await messageErreur(err, "La confirmation n’a pas été enregistrée."),
      relancer: () => confirmer(action),
    }),
  })

  // Chaque fichier est celui du lot affiché : si un autre s'est ouvert entre-temps, le serveur refuse au lieu de donner le sien.
  // Le nom vient du serveur : il porte le lot, deux dossiers d'un même appel d'offres ne se confondent pas.
  const params = pourLeLot(project)
  const { mutate: exportDocx, isPending: isExportingDocx } = useMutation({
    mutationFn: async () => enregistrerFichier(
      await api.get<Blob>(`/projects/${project.id}/export/docx`, { params, responseType: 'blob' }), 'Mémoire technique'),
    onMutate: () => setEchec(null),
    onError: async (err) => setEchec({
      lieu: 'formats', message: await messageErreur(err, "Le mémoire en Word n’a pas pu être téléchargé."),
      relancer: () => exportDocx(),
    }),
  })

  // C13a — PDF fidèle : la version dépôt (le Word reste pour la retouche)
  const { mutate: exportPdf, isPending: isExportingPdf } = useMutation({
    mutationFn: async () => enregistrerFichier(
      await api.get<Blob>(`/projects/${project.id}/memoire/export-pdf`, { params, responseType: 'blob', timeout: 180_000 }), 'Mémoire technique'),
    onMutate: () => setEchec(null),
    onError: async (err) => setEchec({
      lieu: 'formats', message: await messageErreur(err, "Le mémoire en PDF n’a pas pu être téléchargé."),
      relancer: () => exportPdf(),
    }),
  })

  // Le mémoire s'écrit dans le Word que l'acheteur donne à remplir ; l'entreprise peut garder la mise en page habituelle.
  const requeteCadre = useQuery<CadreAcheteur | null>({ ...lectureCadre(project.id, params), enabled: Boolean(detail?.has_memoire) })
  const { mutate: choisirMiseEnPage, isPending: miseEnPageEnCours } = useMutation({
    mutationFn: (cadre: boolean) => api.put(`/projects/${project.id}/memoire/mise-en-page`, { cadre }, { params }),
    onMutate: () => setEchec(null),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['export-detail', project.id] }),
    onError: async (err, cadre) => setEchec({
      lieu: 'formats', message: await messageErreur(err, 'La mise en page n’a pas été enregistrée.'),
      relancer: () => choisirMiseEnPage(cadre),
    }),
  })

  const { mutate: exportZip, isPending: isExportingZip } = useMutation({
    mutationFn: async () => {
      const response = await api.get<Blob>(`/projects/${project.id}/export/zip`, { params, responseType: 'blob' })
      enregistrerFichier(response, 'Dossier de réponse')
      // Pièces écartées et points signalés par le serveur (X-Export-Warnings)
      setAvertissementsZip(lireAvertissementsExport(response.headers['x-export-warnings']))
      setTelecharge(true)
    },
    onMutate: () => { setEchec(null); setAvertissementsZip(null) },
    onError: async (err) => setEchec({
      lieu: 'dossier', message: await messageErreur(err, "Le dossier n’a pas pu être téléchargé. Rien n’est perdu."),
      relancer: () => telechargerDossier(),
    }),
  })
  // Un seul dossier à la fois : un double clic ne télécharge pas deux dossiers (lib/verrouLancement).
  const verrouZip = useRef(verrouLancement()).current
  const telechargerDossier = () => {
    if (!verrouZip.prendre()) return
    exportZip(undefined, { onSettled: verrouZip.rendre })
  }

  // ── Viewable documents for the DocumentViewer ────────────────────────────
  const reglesDeNom = detail && [
    !detail.naming_convention && detail.naming_lot && 'Le numéro du lot est dans chaque nom, comme le règlement le demande.',
    !detail.naming_convention && detail.naming_longueur && `Noms de ${detail.naming_longueur} caractères au plus, comme le règlement le demande.`,
    detail.naming_archive && 'L’archive porte votre numéro SIREN, comme le règlement le demande.',
  ].filter(Boolean).join(' ')
  const viewableDocs: ViewableDocument[] = useMemo(() => {
    if (!detail) return []
    // Documents remplis du ZIP : la visionneuse montre les PDF et les images (un Word, un tableur se téléchargent sur leur ligne)
    return detail.pieces_zip.flatMap((d) => (d.document_projet_id && seLitDansUnOnglet(d.nom)
      ? [{ id: d.document_projet_id, name: d.nom, source: 'project' as const }]
      : []))
  }, [detail])

  // ── Chargement, puis erreur : le titre de l'étape reste ; une panne n'est jamais un squelette sans fin ──
  // Dossier non analysé (AO neuf) : rien n'est su. Synorix le dit une fois, avec l'action qui fait avancer ; ni case, ni
  // pastille, ni section vide (jury, tour 1 : « À joindre : Aucune » et « Prêt » sur un dossier que personne n'a lu).
  if (!project.dossier_lu) {
    return (
      <GabaritEtape titre={TITRE} utilite={UTILITE}>
        <AnalyseNonFaite project={project} viendra={['Les pièces demandées', 'Le mémoire technique', 'Les tableaux de prix']} />
      </GabaritEtape>
    )
  }
  if (isLoading) {
    return (
      // la bande dans `resume` (là où sera la vraie), la section dans les sections : rien ne descend à l'arrivée du dossier
      <GabaritEtape titre={TITRE} utilite={UTILITE}
        resume={<div role="status" aria-busy="true"><span className="sr-only">Chargement du dossier</span><SqueletteBandeEtape /></div>}>
        <SqueletteSectionEtape />
      </GabaritEtape>
    )
  }
  if (requeteDetail.isError || !detail) {
    return (
      <GabaritEtape titre={TITRE} utilite={UTILITE}>
        <EtatErreur
          titre="Le dossier n’a pas pu s’ouvrir"
          detail="La connexion au serveur a échoué. Vos pièces et votre mémoire ne sont pas touchés."
          onReessayer={() => { void requeteDetail.refetch() }} enCours={requeteDetail.isFetching}
        />
      </GabaritEtape>
    )
  }

  // ── Computed values ───────────────────────────────────────────────────────
  // Export « 0/N » (décision du 25/10) : les exigences ne sont plus un point de
  // contrôle « couvert / non couvert » — Synorix les relève avec leur source,
  // l'utilisateur les confirme s'il le souhaite.
  const resumeDesExigences = resumeExigences(
    detail.compliance_total, detail.compliance_with_source, detail.compliance_confirmed)
  // Pièces : les lignes du score du serveur (à fournir et à compléter), avec les états et les comptes de l'étape Pièces ; les
  // tableaux de prix, à part. Une pièce facultative n'est pas comptée.
  const sourceEcheance = echeanceAO(project)
  const echeance = sourceEcheance?.date?.slice(0, 10) ?? null
  const piecesVisibles = lignesDuScore(detail.checklist_items).filter((p) => p.status !== 'non_applicable')
  const lignesPrix = detail.checklist_items.filter(estTableauDePrix)
  const { pieces: comptes, tableaux } = comptesDuDossier(detail.checklist_items, echeance)

  const mem = detail.memoire_info
  const cadre = requeteCadre.data
  // le cadre a sa page de garde, ses marges et ses consignes : le compte de pages est celui de la mise en page habituelle
  const pages = mem && (cadre?.rempli ? `Environ ${nbPages(mem.pages)}` : nbPages(mem.pages))
  const signature = demandeCommune(detail.checklist_items)          // dite une fois, au-dessus des pièces
  const memoireASigner = detail.checklist_items.map((i) => (i.document_type_required === 'memoire_technique' ? phraseSourceSignature(i, signature) : null)).find(Boolean)
  const offreASigner = signature && detail.checklist_items.some((i) => i.document_type_required === 'memoire_technique' && demandeDeSignature(i.source_in_rc) === signature)
  // UNE phrase pour le mémoire, la même que sur Rédiger (lib/passagesACompleter.ts, compte du serveur)
  const passages = mem ? libellePassagesACompleter(mem.passages_a_completer) : null
  // Rien à télécharger encore (AO neuf) : le bouton attend, il ne propose pas un dossier vide.
  const dossierVide = detail.pieces_zip.length === 0 && !detail.has_memoire

  // Aucune pièce de l'entreprise n'est encore jointe : le dossier ne contiendrait que le mémoire. L'écran le dit, et son action devient
  // « Réunir les pièces » ; le téléchargement reste possible, au trait (jury, tour 1 : un aplat « Télécharger » sur un
  // dossier que l'écran déclarait lui-même sans pièce).
  const aucunePieceJointe = comptes.total + tableaux.total > 0 && detail.pieces_zip.every((p) => SANS_ELLE.has(p.genre))
  const contient = (...genres: string[]) => detail.pieces_zip.some((p) => genres.includes(p.genre))
  const notes = detail.pieces_zip.filter((p) => p.genre === 'note').length
  const tirees = [contient('planning') && 'le planning', notes > 0 && (notes > 1 ? 'les notes demandées à part' : 'la note demandée à part')]
  const sansElle = [detail.has_memoire && 'le mémoire technique', ...tirees, contient('cadre', 'acheteur') && 'les documents de l’acheteur']
    .filter((n): n is string => !!n)
  // Les pièces déposées sont déjà signées ; ce que Synorix écrit dans l'archive ne l'est pas.
  const aSigner = memoireASigner ? ['le mémoire technique', ...(offreASigner ? tirees.filter((n): n is string => !!n) : [])] : []
  const depot = phraseDepot(remiseDe(sourceEcheance), aSigner)
  const allerAuxPieces = () => navigate(`/projects/${project.id}/verification`)
  // Un AO terminé (gagné, perdu…) : aucune action de préparation en bouton principal (lib/etatAO.ts).
  const boutons = boutonsExport(project, aucunePieceJointe)

  // Le téléchargement du dossier, écrit une fois : dans l'en-tête sur ordinateur, dans la barre du bas au téléphone. C'est
  // le seul bouton « Télécharger le dossier » de la page ; les autres disent ce qu'ils téléchargent.
  const boutonTelecharger = (
    <Bouton variante={boutons.telecharger} onClick={telechargerDossier} disabled={dossierVide} enCours={isExportingZip} libelleEnCours="Préparation du dossier…" className="max-[768px]:flex-1">
      {/* au téléphone, deux boutons se partagent la barre : le libellé seul, il garde ses marges */}
      <Archive aria-hidden className="max-[768px]:hidden" />
      Télécharger le dossier
    </Bouton>
  )
  const boutonPieces = boutons.reunirPieces
    ? <Bouton variante="principal" onClick={allerAuxPieces} className="max-[768px]:flex-1">Réunir les pièces</Bouton>
    : null

  // ── Les deux formats du mémoire : deux boutons visibles à côté du mémoire, à toutes les largeurs.
  const FORMATS = [
    { libelle: 'Mémoire en Word', enCours: isExportingDocx, lancer: () => exportDocx() },
    { libelle: 'Mémoire en PDF', enCours: isExportingPdf, lancer: () => exportPdf() },
  ]
  const formatsMemoire = () => FORMATS.map((f) => (
    <Bouton key={f.libelle} variante="secondaire" onClick={f.lancer} disabled={!detail.has_memoire} enCours={f.enCours} libelleEnCours="Préparation…">
      <FileDown aria-hidden /> {f.libelle}
    </Bouton>
  ))

  // ── Barre du bas : l'état du dossier ; au téléphone, l'action de l'écran (au pouce).
  const resteDuMemoire = mem ? [passages && 'à compléter', depassements(mem).length > 0 && 'à resserrer'].filter(Boolean).join(' et ') : 'à rédiger'
  const etatDossier = ligneEtatDossier({ pieces: comptes, tableaux, memoire: resteDuMemoire })
  const bottomBar = (
    <BarreEtape className="justify-between gap-3">
      <BilanBarre bureau={<p role="status" className="text-sm text-fg-2">{etatDossier}</p>} />
      <ActionsBarreTel className="max-[768px]:flex-1">{tel ? <>{boutonTelecharger}{boutonPieces}</> : null}</ActionsBarreTel>
    </BarreEtape>
  )

  // Ce qui reste hors du dossier, puis ce qui y part et reste à vérifier : deux phrases, jamais un seul compte.
  const phrasePieces = [phraseHorsDossier(comptes, tableaux), phraseAVerifier(comptes, tableaux)].filter(Boolean).join(' ') || null
  // UN message à la fois sous l'en-tête, du plus pressant au moins pressant : le téléchargement qui n'a pas abouti, le
  // dossier qui se prépare, le dossier téléchargé, puis les pièces qui restent à joindre.
  const echecIci = (lieu: Lieu) => (echec && echec.lieu === lieu ? (
    <EchecAction
      message={echec.message}
      onReessayer={() => { const relancer = echec.relancer; setEchec(null); relancer() }}
      onFermer={() => setEchec(null)}
    />
  ) : null)
  const messageEnTete = echecIci('dossier') ?? (isExportingZip ? (
    <Message ton="info">
      Synorix rassemble vos pièces et met le mémoire en page. Comptez une vingtaine de secondes : le téléchargement démarre seul, vous pouvez rester sur cette page.
    </Message>
  ) : telecharge ? (
    <SuiteDepot telecharge={telecharge && etatAO(project) !== 'termine'} phrase={depot} avertissements={avertissementsZip ?? []} onDepose={() => setStatutOuvert(true)} />
  ) : aucunePieceJointe ? (
    <Message ton="attention">
      Aucune pièce n’est encore jointe : pour l’instant, le dossier ne contient que {sansElle.length > 0 ? enumerer(sansElle) : 'ce que vous y déposerez'}. {phrasePieces}
    </Message>
  ) : phrasePieces ? (
    <Message ton="attention" action={<Bouton variante="secondaire" onClick={allerAuxPieces}>Réunir les pièces</Bouton>}>
      {phrasePieces}
    </Message>
  ) : null)

  // ── Render ────────────────────────────────────────────────────────────────
  return (
    <DemandeDejaDite.Provider value={signature}>
      <GabaritEtape
        titre={TITRE}
        utilite={UTILITE}
        actionPrincipale={tel ? undefined : (
          <div className="flex flex-wrap items-center justify-end gap-2">
            {boutonTelecharger}
            {boutonPieces}
          </div>
        )}
        message={messageEnTete ?? undefined}
        resume={<BandeResume libelle="L’état du dossier" cartes={quatreAuPlus([
          // Chaque fait une fois (jury, tour 3) : seules les cases qui comptent quelque chose (plus de « Prêtes : aucune ·
          // À renouveler : aucune » sous la bande) ; le nombre de pièces à joindre se dit sans pastille (le message du dessus
          // et la liste le disent) ; les passages à compléter se lisent dans la section du mémoire, à côté de ses boutons.
          ...cartesPieces(piecesVisibles, echeance).filter((c) => c.valeur !== '0')
            .map((c) => ({ ...c, rien: 'Aucune' as const, etat: c.libelle === 'À joindre' ? 'neutre' as const : c.etat })),
          { libelle: 'Mémoire technique', valeur: pages ?? 'À rédiger', etat: resteDuMemoire || cadreAVerifier(cadre) ? 'a-verifier' as const : 'pret' as const,
            detail: mem ? `Version ${mem.version}, rédigée le ${jourCourtParis(mem.generated_at)}` : undefined },
          ...cartePrix(tableaux),
        ])} />}
        barre={bottomBar}
      >
        {/* ── Pièces demandées : mêmes lignes et même règle que le résumé ── */}
        <SectionEtape titre="Pièces demandées"
          description={piecesVisibles.length === 0 ? undefined : 'Toute pièce déposée part dans le dossier, sauf celle dont la validité est passée.'}>
          {piecesVisibles.length > 0 && <SignatureCommune items={detail.checklist_items} />}
          {piecesVisibles.length === 0 ? (
            <p className="text-sm text-fg-2">La liste des pièces apparaît après l’analyse du <Sigle code="RC" />.</p>
          ) : (
            <Carte sansMarge className="overflow-hidden">
              {/* Un état, dit une fois, puis ses pièces (jury, tour 1 : quatorze fois « À joindre » ne triait rien). La carte
                  coupe ce qui dépasse de ses coins (tour 3 : la bande du premier état sortait à angles droits). */}
              <ul aria-label="Pièces demandées">
                {rangerParEtat(piecesVisibles, echeance).map((g) => (
                  <li key={`${g.statut.mot}-${g.statut.perimee}`} className="border-t border-bord first:border-t-0">
                    <div className="flex min-h-11 items-center gap-2 bg-surface-1 px-4 sm:px-5">
                      <EtatDePiece statut={g.statut} texte={g.statut.mot} />
                      <span className="text-xs text-fg-3">· {g.pieces.length}</span>
                      {/* le geste de la liste, une fois par état : ces pièces se traitent à l'étape Pièces */}
                      {!g.statut.code.startsWith('pret') && boutons.reunirPieces && (
                        <Bouton variante="lien" className="ml-auto" onClick={allerAuxPieces}>Les réunir à l’étape Pièces</Bouton>
                      )}
                    </div>
                    <ul>
                      {g.pieces.map(({ item, validite }) => (
                        <li key={item.id} className="min-h-11 border-t border-bord px-4 py-2.5 sm:px-5">
                          <p className="break-words text-sm font-medium text-fg">{[titrePiece(item), nomLot(item.lot)].filter(Boolean).join(' · ')}</p>
                          {notePiece(item) && <p className="max-w-prose text-xs text-fg-2">{notePiece(item)}</p>}
                          {faitsPiece(item, validite) && <p className="break-words text-xs text-fg-3">{faitsPiece(item, validite)}</p>}
                          {/* dernier écran avant le dépôt : un acte d'engagement sans son montant s'y voit encore */}
                          {ecartsDeMontant(item).map((ecart) => <p key={ecart} className="max-w-prose break-words text-xs text-fg-2">{ecart}</p>)}
                          {phraseSourceSignature(item, signature) && <p className="text-xs text-fg-3">{phraseSourceSignature(item, signature)}</p>}
                        </li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
            </Carte>
          )}
        </SectionEtape>

        {/* ── Mémoire technique ── */}
        <SectionEtape titre="Mémoire technique">
          <Carte className="flex flex-wrap items-center justify-between gap-x-6 gap-y-4">
            {mem ? (
              <>
                <div className="min-w-0 flex-1 basis-64">
                  <p className="text-sm font-medium text-fg">Mémoire technique, version {mem.version}</p>
                  <p className="mt-0.5 text-sm text-fg-2">
                    {pages}, {mem.sections_count} sections · rédigé le {jourCourtParis(mem.generated_at)}
                  </p>
                  {passages && <EtatElement etat="a-verifier" texte={passages} className="mt-1.5" />}
                  {depassements(mem).map((dit) => <EtatElement key={dit} etat="a-verifier" texte={dit} className="mt-1.5" />)}
                  {!resteDuMemoire && !cadreAVerifier(cadre) && <EtatElement etat="pret" className="mt-1.5" />}
                  <LigneCadre requete={requeteCadre} onChoisir={choisirMiseEnPage} enCours={miseEnPageEnCours} />
                  {memoireASigner && <p className="mt-1.5 text-sm text-fg-2">{memoireASigner}</p>}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {formatsMemoire()}
                  <Bouton variante="lien" className="px-2" onClick={() => navigate(`/projects/${project.id}/memoire`)}>Voir le mémoire</Bouton>
                </div>
              </>
            ) : (
              <>
                <div className="min-w-0 flex-1 basis-64">
                  <p className="text-sm font-medium text-fg">Le mémoire technique reste à rédiger</p>
                  <p className="mt-0.5 text-sm text-fg-2">Il se rédige à partir du plan, puis rejoint le dossier.</p>
                </div>
                <Bouton variante="secondaire" onClick={() => navigate(`/projects/${project.id}/plan`)}>Aller au plan du mémoire</Bouton>
              </>
            )}
          </Carte>
          {/* l'échec d'un format se lit sous ses boutons : il ne sépare plus le titre de sa carte (jury, tour 3) */}
          {echecIci('formats')}
          {mem && <NoteMarqueIA />}
        </SectionEtape>

        <TableauxDePrix projectId={project.id} lignes={lignesPrix} echeance={echeance} ajout={params} />

        {/* ── Exigences relevées, confirmées par l'utilisateur (export « 0/N ») ── */}
        <SectionEtape titre="Exigences relevées"
          description={detail.compliance_items.length > 0 ? `${resumeDesExigences}. Cochez celles que vous avez vérifiées, ou confirmez tout un groupe.` : resumeDesExigences}>
          {echecIci('exigences')}
          <Carte sansMarge>
            <ExigencesDuDossier
              items={detail.compliance_items}
              onConfirmer={(item, confirmee) => confirmer({ item, confirmee })}
              onConfirmerGroupe={(groupe) => confirmer({ groupe })}
              enCours={confirmationEnCours}
            />
          </Carte>
        </SectionEtape>

        {/* ── Contenu du dossier : exactement ce qui part ── */}
        <SectionEtape
          titre="Contenu du dossier"
          description={(detail.naming_convention || reglesDeNom) && <>
            {detail.naming_convention && <>Pièces nommées selon le <Sigle code="RC" />&nbsp;: {detail.naming_convention.replace('{lot}', 'Lot').replace('{entreprise}', 'Entreprise').replace('{piece}', 'Pièce')}. </>}
            {reglesDeNom}
          </>}
        >
          {detail.sans_word && <p className="mb-3 text-sm text-fg-2">Word n’est pas dans les formats admis&nbsp;: vos pièces Word partent en PDF. Règlement&nbsp;: «&nbsp;{espacesFr(detail.sans_word)}&nbsp;»</p>}
          {/* B9 — les fichiers à relire avant le dépôt (jamais bloquant ; rien à relire : rien à l'écran) */}
          <ControleFichiers projectId={project.id} />
          {detail.pieces_zip.length === 0 ? (
            <p className="text-sm text-fg-2">Les pièces apparaissent ici dès qu’elles sont jointes au dossier.</p>
          ) : (
            <Carte sansMarge className="max-h-[360px] overflow-y-auto">
              <ul aria-label="Contenu du dossier">
                {detail.pieces_zip.map((d) => {
                  const indexApercu = viewableDocs.findIndex((v) => v.id === d.document_projet_id)
                  return (
                    <li key={`${d.dossier}/${d.nom}`} className="flex min-h-[52px] items-center gap-3 border-t border-bord px-4 py-1 first:border-t-0 sm:px-5">
                      <span className="min-w-0 flex-1 truncate text-sm font-medium text-fg">{d.nom}</span>
                      <span className="shrink-0 text-xs text-fg-3">{DOSSIERS_ZIP[d.dossier] ?? d.dossier}</span>
                      {indexApercu >= 0 && <Bouton variante="lien" onClick={() => setViewerIndex(indexApercu)}>Aperçu</Bouton>}
                    </li>
                  )
                })}
              </ul>
            </Carte>
          )}
        </SectionEtape>

        {/* A12 — la dernière étape se lit en fin de page, à toutes les largeurs (elle flottait sous le bouton de l'en-tête) */}
        <p data-phrase-depot="" className="text-sm text-fg-2">{depot}</p>
      </GabaritEtape>

      <MettreAJourStatut projet={project} ouvert={statutOuvert} onOuvert={setStatutOuvert} />

      {viewerIndex !== null && viewableDocs.length > 0 && (
        <DocumentViewer
          projectId={project.id}
          documents={viewableDocs}
          initialIndex={viewerIndex}
          onClose={() => setViewerIndex(null)}
        />
      )}
    </DemandeDejaDite.Provider>
  )
}
