// ─── Auth & Users ─────────────────────────────────────────────────────────────

export type UserRole = 'admin' | 'member'

export interface User {
  id: string
  clerk_id?: string
  email: string
  name: string
  phone?: string
  role: UserRole
  organization_id: string
  created_at: string
}

// ─── Organization ─────────────────────────────────────────────────────────────

export type PlanType = 'essentiel' | 'pro' | 'business' | 'starter' | 'enterprise' | 'free'

export interface Organization {
  id: string
  name: string
  siret?: string
  siret_verified?: boolean
  naf_code?: string
  effectif_tranche?: string
  forme_juridique?: string
  capital_social?: number
  greffe_rcs?: string
  email_contact?: string
  telephone?: string
  address?: string
  logo_url?: string
  presentation?: string
  historique?: string
  activites?: string
  organigramme?: string
  moyens_informatiques?: string
  vehicules?: string
  materiel?: string
  fournisseurs?: string
  plan: PlanType
  trial_granted?: boolean  // C15 — pilote l'écran « premier DCE offert »
  created_at: string
}

// ─── Documents (coffre-fort) ──────────────────────────────────────────────────

export type DocumentType =
  | 'urssaf'
  | 'kbis'
  | 'decennale'
  | 'rc_civile'
  | 'qualibat'
  | 'pro_btp'
  | 'cibtp'
  | 'fiscal'
  | 'dc1'
  | 'dc2'
  | 'rib'
  | 'caces'
  | 'amiante_ss4'
  | 'declaration_honneur'
  | 'pouvoir'
  | 'organigramme_doc'
  | 'chiffre_affaires'
  | 'effectifs'
  | 'attestation_travaux'
  | 'rge'
  | 'trc'
  | 'dommages_ouvrage'
  | 'dume'
  | 'autre'

// « valid » = document reconnu, et daté s'il doit l'être (backend/services/vault_classifier.py) — jamais « fichier reçu ».
export type DocumentStatus = 'valid' | 'expiring_soon' | 'expired' | 'unverified' | 'unclassified'

export type VaultCategory =
  | 'attestations_sociales_fiscales'
  | 'documents_legaux'
  | 'assurances'
  | 'qualifications'
  | 'references_moyens'
  | 'autres'
  | 'unclassified'

export interface Document {
  id: string
  organization_id: string
  type: DocumentType
  category: VaultCategory
  file_url: string
  file_name: string
  issued_date?: string | null
  expiry_date?: string | null
  /** La date de fin que Synorix surveille : celle qui est saisie, sinon celle que donne la date d'émission (Kbis : 3 mois). */
  valable_jusqu_au?: string | null
  /** La suivante est déjà au coffre-fort : plus rien n'est à renouveler (services/vault_classifier.py, `remplacees`). */
  remplacee?: boolean
  status: DocumentStatus
  uploaded_at: string
}

// ─── Team Members ─────────────────────────────────────────────────────────────

export interface TeamMember {
  id: string
  organization_id: string
  name: string
  role: string
  specialite?: string
  experience_years?: number
  certifications?: string
  cv_url?: string
  experience_resume?: string
}

// ─── References ───────────────────────────────────────────────────────────────

export type ReferenceStatus = 'gagné' | 'perdu' | 'en_cours'

export interface Reference {
  id: string
  organization_id: string
  intitule: string
  adresse?: string
  maitre_ouvrage?: string
  maitre_oeuvre?: string
  lot?: string
  montant_ht?: number
  annee?: number
  statut: ReferenceStatus
  is_reference: boolean
  description?: string
  client_type?: 'public' | 'prive_pro' | 'particulier'
  client_adresse?: string
  mode_intervention?: 'direct' | 'sous_traitance' | 'cotraitance'
  /** Migration 0031 : un particulier n'apparaît que par ses initiales sur les fiches et dans le mémoire, sauf si coché. */
  client_nom_complet?: boolean
  created_at: string
}

export type FamilleQualification = 'qualification' | 'rge' | 'systeme_management' | 'assurance'

export interface Qualification {
  id: string
  organization_id: string
  famille: FamilleQualification
  intitule: string
  organisme?: string | null
  numero?: string | null
  perimetre?: string | null
  date_obtention?: string | null
  date_fin?: string | null
  document_id?: string | null
}

// ─── Projects ─────────────────────────────────────────────────────────────────

export type ProjectStatus = 'brouillon' | 'en_cours' | 'analyzed' | 'sans_suite' | 'soumis' | 'gagné' | 'perdu'

export interface SousCritere {
  nom: string
  /** null : le règlement classe ses critères sans les pondérer. */
  poids: number | null
}

export interface CritereJugement extends SousCritere {
  sous_criteres: SousCritere[]
}

export interface ConditionsPaiement {
  delai_jours?: number
  avance_pct?: number | null
  acomptes?: string | null
}

export interface VisiteSite {
  obligatoire: boolean
  details?: string | null
}

/** La visite du site dans les champs critiques ; « aucune » : le dossier dit qu'il n'y en a pas. */
export type StatutVisite = 'obligatoire' | 'facultative' | 'aucune' | 'non_mentionnee'

/** `reglement` : ce que le règlement écrit d'une visite qu'une autre pièce, celle de la source, exige avant l'offre. */
export interface VisiteLue { statut: StatutVisite; date: string | null; /** Le règlement en propose plusieurs ; `periode` : le premier et le dernier. */ jours?: string[]; periode?: boolean; /** Celui qu’un additif ouvre en plus de ceux du règlement (« visite complémentaire »). */ ajoute?: string; /** « à 14 h », « de 9 h à 12 h » : celle de chaque jour, quand le règlement l’écrit. */ heures?: Record<string, string>; /** Les périodes sans visite, premier et dernier jour. */ sans?: [string, string][]; /** Un critère de jugement porte sur elle. */ notee?: boolean; /** L’acheteur l’a répondu à un candidat, pour ce lot : il la recommande ; la faire entre dans l’analyse des offres. */ conseillee?: boolean; compte?: boolean; /** Jusqu’à quand elle se demande, et se fait : un délai avant la remise, ou un jour ; « annonce » : prévenir, tant de temps avant elle. */ limites?: { quoi: 'demande' | 'annonce' | 'visite'; delai?: string; jours?: number | null; date?: string }[]; reglement?: 'conseillée' | 'facultative' | 'aucune'; /** « lots 1 à 7 et 9 » : les seuls pour qui le règlement l’exige, et celui-ci n’en est pas. */ exigee_pour?: string }

export interface InfosMarche {
  objet?: string
  maitre_ouvrage?: string
  maitre_oeuvre?: string
  lots?: string[]
  date_limite_reponse?: string
  /** L'heure de remise, seulement si un additif l'a changée ; celle du règlement est dans les champs critiques. */
  heure_limite_reponse?: string | null
  duree_marche?: string
  montant_estime?: string
  type_procedure?: string
  // Conditions financières
  conditions_paiement?: ConditionsPaiement | null
  penalites_retard?: string | null
  retenue_garantie_pct?: number | null
  caution_remplacante?: boolean | null
  validite_offres_jours?: number | null
  // Conditions d'exécution
  visite_site?: VisiteSite | null
  variantes_autorisees?: boolean | null
  conditions_sous_traitance?: string | null
  assurances_specifiques?: string[]
  /** Questions à poser à l'acheteur (absent : pas encore préparées ; liste vide : rien à poser). */
  points_a_eclaircir?: PointAEclaircir[]
  /** Les faits qu'un additif de l'acheteur a changés, par leur nom ici (« visite_site.date » : la date de la visite). */
  additifs?: Record<string, ChangementAdditif>
  /** L'avis de la veille d'où vient l'AO (conservé après l'analyse). */
  source_avis?: { id_boamp?: string | null; url_avis?: string | null; url_dossier?: string | null } | null
}

/** Où se lit un fait du marché : sa pièce, l'extrait qui le dit, et la page si l'analyse l'a repérée. */
export interface SourceFait {
  document: string
  page: number | null
  excerpt: string | null
}

/** L'additif qui change un fait et le passage qui le dit, et la valeur que donnait le dossier (null : il ne la donnait pas). */
export interface ChangementAdditif {
  source: SourceFait
  avant: unknown
}

export interface PointAEclaircir {
  question: string
  pourquoi: string | null
  source_document: string | null
  source_page: number | null
  extrait: string | null
}

/** Une question préparée dont une réponse publiée de l'acheteur parle déjà : le passage à voir avant de la poser. */
export interface QuestionRepondue {
  question: string
  document: string
  page: number | null
  extrait: string
  /** Ce que l'acheteur répond, tel qu'il l'écrit ; null quand sa réponse ne se détache pas de la question. */
  reponse?: string | null
}

/** Les pièces que le règlement annonce et que Synorix ne reconnaît pas parmi les fichiers déposés. `question` : null s'il n'y en a pas. */
export interface PiecesAnnoncees {
  document: string | null
  page: number | null
  pieces: string[]
  question: PointAEclaircir | null
}

export interface LotOption {
  id: string             // "lot1", "lot1a", "lot_nom_maconnerie", etc.
  nom: string            // "Lot 1 — Gros œuvre" (auto-detected)
  user_label?: string    // user override saved via PATCH /lots/{id}/rename
  confidence?: number    // 0–100 detection confidence (kept server-side; not displayed)
  sources?: string[]     // ["excel", "rc_text", "filename", "error"]
  tranches?: string[]    // ["Tranche ferme: Existant école", ...] (AMÉLIORATION 7)
  hors_consultation?: boolean  // le règlement le liste, mais n'attribue pas ce lot dans cette consultation (backend/services/lots_consultes.py)
}

/** Un lot auquel l'entreprise répond : où il en est, et ce que Synorix en fait (backend/services/lots_suivis.py, `mes_lots`). */
export interface LotSuivi {
  /** « lot1 » ; « all » : le dossier entier. */
  id: string
  /** « Lot 1 — Gros œuvre » ; null pour le dossier entier. */
  nom: string | null
  /** Son étape, numérotée comme `current_step`. */
  etape: number
  /** L'analyse ou la rédaction en cours, ou la dernière si elle s'est arrêtée avant la fin ; null sinon. */
  activite: 'analyzing' | 'generating' | 'error' | null
}

/** Une pièce du dossier qui n'est plus celle que l'analyse a lue (backend/services/pieces_lues.py). « type » : la même pièce, sous un
 *  autre type. */
export interface PieceChangee { nom: string; quoi: 'version' | 'ajout' | 'type' | 'retrait' }

/** Les pièces demandées au dépôt d'un AO, comptées par le serveur comme à l'étape Pièces ; les tableaux de prix à part, hors du total. */
export interface PiecesAO {
  total: number
  pretes: number
  a_joindre: number
  a_renouveler: number
  a_confirmer: number
  a_relire: number
  tableaux_a_remplir: number
  tableaux_a_relire: number
}

/** Ce que la liste « Mes AO » affiche en plus de l'étape (GET /projects ; null ailleurs ; chaque champ null = la donnée n'existe pas). */
export interface AvancementAO {
  unites: { analyses: number; memoires: number }
  pieces: PiecesAO | null
  plan_valide_le: string | null
  memoire_ecrit_le: string | null
  /** Les questions à poser à l'acheteur pour le lot ouvert ; null tant que rien n'est lu. */
  questions: number | null
}

export interface Project {
  /** 1.14 — échéance unique (date saisie ou RC, avec l'heure du RC), calculée par le serveur. */
  echeance?: { date: string; heure: string | null } | null
  /** Ce que dit le dossier, quand l'échéance en est une autre (remise reportée, avis) ; null sinon. */
  echeance_dossier?: { date: string; heure: string | null } | null
  id: string
  organization_id: string
  name: string
  status: ProjectStatus
  deadline?: string
  maitre_ouvrage?: string
  current_step: 1 | 2 | 3 | 4 | 5 | 6
  completed_steps?: Record<string, boolean>
  criteres_jugement?: CritereJugement[]
  infos_marche?: InfosMarche
  lots_detectes?: LotOption[]
  selected_lot?: string
  selected_lot_name?: string
  /** Le lot ouvert (ou le dossier entier) a été analysé. Tant que non, Plan, Rédiger et Déposer n’ont rien de réel à montrer (G9). */
  dossier_lu?: boolean
  /** Les lots déjà analysés, sans le dossier entier. */
  lots_analyses?: string[]
  /** Les lots auxquels on répond, dans l'ordre de leur numéro. `selected_lot` est celui que montrent tous les écrans. */
  mes_lots?: LotSuivi[]
  /** Ce que l'acheteur a changé depuis l'analyse de chaque lot (« all » : le dossier entier) ; un lot à jour n'y est pas. `en_lecture` :
   *  Synorix lit encore une pièce, la réponse suivra. Null dans la liste des appels d'offres. */
  depuis_l_analyse?: { en_lecture: boolean; lots: Record<string, PieceChangee[]> } | null
  /** Le plan du mémoire de ce lot est validé. Null dans la liste des appels d'offres. */
  plan_valide?: boolean | null
  processing_status?: string
  processing_progress?: number
  processing_detail?: string
  created_at: string
  updated_at: string
  depose_at?: string | null
  avancement?: AvancementAO | null
}

// ─── Project Documents (DCE) ──────────────────────────────────────────────────

/** Les types que le serveur sait poser (PROJECT_DOC_TYPES, backend/models/project.py ; tests/types-pieces.test.ts compare). */
export type ProjectDocumentType =
  | 'rc' | 'cctp' | 'ccap' | 'ccp' | 'pieces_reunies' | 'additif' | 'plan' | 'diagnostic' | 'notice' | 'dt' | 'pgc_sps' | 'planning'
  | 'avis' | 'information' | 'autre'
  | 'dc1_template' | 'dc2_template' | 'acte_engagement_template' | 'dpgf_template' | 'bpu_template' | 'dqe_template'
  | 'cadre_reponse' | 'attestation_visite_template' | 'dc4_template'

export interface ProjectDocument {
  id: string
  project_id: string
  type: ProjectDocumentType
  file_url: string
  file_name: string
  extracted_text?: string
  file_size?: number
  page_count?: number
  pdf_preview_url?: string
  related_lots?: string[] | null   // ["all"] | ["info"] | ["5"] | null (untagged)
  en_lecture?: boolean             // pas encore ouverte : son type n'est encore que celui de son nom
  uploaded_at: string
}

// ─── Compliance Matrix ────────────────────────────────────────────────────────

export type ComplianceStatus = 'couvert' | 'non_couvert' | 'partiel' | 'a_generer' | 'expire'
export type ComplianceCategory = 'candidature' | 'offre' | 'technique' | 'planning' | 'criteres_notation'

export interface ComplianceItem {
  id: string
  project_id: string
  exigence_text: string
  source_document: string
  source_page?: number | null
  source_excerpt?: string
  status: ComplianceStatus
  category: ComplianceCategory
  priority: 'obligatoire' | 'souhaitée'
  suggestion_ia?: string
  created_at: string
}

// ─── Candidature Checklist ────────────────────────────────────────────────────

export type ChecklistStatus = 'present' | 'manquant' | 'expire' | 'expiration_proche' | 'warning' | 'non_applicable'
// C12 — confirmation de signature portée par ChecklistItem (voir plus bas)
export type ChecklistSourceKind = 'vault' | 'dce_template'

/** Le format demandé pour un tableau de prix (serveur : services/format_des_prix.py). */
export type FormatDePrix = 'tableur' | 'pdf'
/** Ce que Synorix écrit d'avance dans un formulaire Word de l'acheteur (GET /projects/{id}/formulaires/{pièce}/apercu). */
export interface FormulairePrerempli {
  remplis: string[]
  /** Les champs de « Mon entreprise » à remplir pour en écrire davantage. */
  a_renseigner: string[]
  /** « Lot 03 – Peinture », quand l’acte d’engagement de l’acheteur n’a aucune place pour le dire. */
  lot_a_ecrire?: string
  /** La case de l’avance est à cocher par l’entreprise : vide, l’acheteur écrit qu’il y lira une renonciation (services/case_avance.py). */
  avance_a_cocher?: boolean
}

/** Ce que porte le tableau de prix que Synorix prépare quand le dossier n'a pas de trame (GET /projects/{id}/checklist/{ligne}/tableau-vierge/apercu). */
export interface TableauPropose {
  /** Les lignes à chiffrer reprises du cahier des charges ; 0 : le tableau est vierge. */
  ouvrages: number
  quantites: number
  /** Chiffrées à part, hors du total. */
  options: number
}

/** Le total des tableaux de prix déposés : écrit, ou non, dans l'acte d'engagement déposé (GET /checklist, GET /export/detail). */
export interface MontantOffre {
  total_ht: number
  tableaux: string[]
  ecrit: boolean
}

export interface FormatDemande {
  /** Demandés, tous. */
  formats: FormatDePrix[]
  /** Apprécié en plus. */
  souhaite?: FormatDePrix | null
  /** Refusé en toutes lettres. */
  exclu?: FormatDePrix | null
  document?: string | null
  page?: number | null
  /** L'autre version, une fois la première déposée. */
  reste?: FormatDePrix | null
}

/** Contrôle de forme d'un tableau de prix rempli (`services/dpgf_checker.py`) : des faits, jamais un avis sur un prix. */
export interface TableauDePrix {
  valid: boolean
  /** À relire. */
  warnings: string[]
  /** Ce qui n'a pas été vérifié ou compté. */
  notes: string[]
  total_ht: number | null
  /** Lignes à chiffrer ; 0 : la forme n'est pas vérifiée. */
  nb_lignes: number
  nb_lignes_remplies: number
  nb_lignes_vides: number
}

export interface ChecklistItem {
  id: string
  project_id: string
  document_type_required: string
  source_kind: ChecklistSourceKind
  linked_document_id?: string
  template_project_doc_id?: string
  /** La pièce de l'acheteur dont une annexe est ce formulaire : sa page seule se télécharge. */
  modele_annexe?: string | null
  completed_project_doc_id?: string
  status: ChecklistStatus
  /** B7 — formulaire rempli déposé, à relire avant le dépôt (fait du serveur) ; pourquoi : `motif`. */
  a_relire?: boolean
  motif?: string | null
  /** Le tableau de prix déposé sur la ligne : ses lignes, son total, ce qui est à relire. */
  tableau?: TableauDePrix | null
  montant_offre?: MontantOffre | null
  /** Dans l'acte d'engagement déposé, les montants en toutes lettres qu'aucun nombre n'y redit. */
  montants_en_lettres?: number[]
  /** Sur la ligne d'un tableau de prix : le format que l'acheteur demande, d'où il se lit, et ce qui reste à joindre. */
  format_demande?: FormatDemande | null
  /** Le cadre de réponse en tableur que Synorix remplit de renvois au mémoire : combien de questions, et celles qui restent. */
  cadre?: { remplies: number; restantes: string[] } | null
  /** Sur la ligne du mémoire : les fichiers Word de l'acheteur où Synorix l'écrit. */
  cadres?: string[]
  details?: string
  source_in_rc?: string
  signature_confirmed?: boolean
  /** « Je confirme avoir signé » demandé pour cette pièce (règle serveur :
   *  DC1, DC2, DUME, AE seulement si le RC l'exige ; déclaration sur l'honneur). */
  signature_required?: boolean
  /** Le règlement veut signé ce tableau de prix, ce mémoire ou ce pouvoir : dit sur sa ligne, sans case à cocher. */
  signature_demandee?: boolean
  /** « Jointe » : fait vérifié par le serveur sur le plan du ZIP (nom, date de fin). */
  jointe?: boolean
  /** Rangée avec l'offre dans le dossier à télécharger, et non avec la candidature. */
  avec_l_offre?: boolean
  piece_nom?: string | null
  valable_jusqu_au?: string | null
  /** Le formulaire ou le tableau de prix rempli déposé sur la ligne, « À relire » compris : son nom de fichier. */
  depot_nom?: string | null
  /** « Déposé le … par … » : instant UTC (avec « Z ») et nom de l'auteur du geste. */
  depose_le?: string | null
  depose_par?: string | null
  /** Source de la lecture dans le RC : document, page, article (intitulé qui précède
   *  l'extrait) et exigence d'origine (pour « Voir dans le DCE »). */
  source_document?: string | null
  source_page?: number | null
  source_article?: string | null
  source_exigence_id?: string | null
  /** Lecture du RC (serveur) : pièce demandée à tous, « si concerné » ou facultative. */
  obligation?: 'obligatoire' | 'si_concerne' | 'facultatif'
  /** Le règlement impose le modèle de l'acheteur, pas le formulaire national (serveur). */
  modele_acheteur?: boolean
  /** L'attestation d'acceptation du dossier, demandée sans modèle : Synorix en prépare la page (GET /checklist/{id}/attestation) */
  attestation_preparee?: boolean
  /** Lecture du RC (serveur) : remise au dépôt ou par l'attributaire. */
  phase?: 'depot' | 'attribution'
  lot?: string | null
  document_group?: 'fournir' | 'completer' | 'synorix' | 'workflow'
}

// ─── Mémoire Technique ────────────────────────────────────────────────────────

/** Une partie du plan suivi à la rédaction d'un mémoire. Au plan de l'acheteur, elle porte son chapitre et son numéro (« 2.1 » ;
 *  vide quand elle ouvre le chapitre sous le même titre : son texte vient alors droit sous celui-ci). */
export interface PartieSuivie {
  partie: 'partie_a' | 'partie_b' | 'partie_c'
  sous_cle: string
  titre: string
  numero?: string
  chapitre?: { id: string; titre: string; numero: string }
}

export interface MemoireContent {
  preambule: string
  partie_a: {
    implantation: string
    historique: string
    engagement_qualitatif: string
    activites: string
    organigramme: string
    roles_missions: string
    moyens_informatiques: string
    vehicules: string
    materiel: string
    references: string
    fournisseurs: string
  }
  partie_b: {
    demarrage: string
    interlocuteur: string
    qualite_ouvrages: string
    respect_planning: string
    securite: string
    dechets: string
    environnement: string
  }
  partie_c: {
    methodologie: string
    effectifs: string
    materiels: string
    hygiene_securite: string
    mesures_environnementales: string
    gpa: string
    delai: string
  }
  /** E3 — parties que le patron a marquées « À refaire » (« partie_b.dechets » → 'a_refaire') ; absent = « Rédigée ».
   *  Clé technique tenue par le serveur : l'export ne la lit pas. */
  _etat_sections?: Record<string, 'a_refaire'>
  /** Plan suivi à la rédaction (titres du patron, ordre, parties ajoutées « ajout_<n> »). Posé par le serveur, lu par
   *  lib/memoireSections ; absent quand le mémoire a été rédigé sans plan. */
  _plan?: { parties: PartieSuivie[] }
}

export interface MemoireTechnique {
  id: string
  project_id: string
  content_json: MemoireContent
  version: number
  generated_at: string
  variables: {
    nb_ouvriers?: number
    delai?: string
    interlocuteur_id?: string
    particularites?: string
    /** Relu par `phasesRangees` (lib/planningTravaux.ts). */
    gantt_phases?: unknown
  }
  is_reference_template: boolean
  docx_export_url?: string
  /** Le titre du marché, celui de la page de garde du Word. */
  titre?: string | null
}

// ─── Memoire Template ─────────────────────────────────────────────────────────

export interface MemoireTemplate {
  id: string
  organization_id: string
  name: string
  corps_metier: string
  content_json: MemoireContent
  is_default: boolean
  created_from_project_id?: string
  created_at: string
}

// ─── API Responses ────────────────────────────────────────────────────────────

export interface ApiError {
  detail: string
}

export interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  size: number
}

// ─── Memoire Config ───────────────────────────────────────────────────────────

export interface CAEntry {
  annee: string
  montant: string
  montant_domaine?: string | null
  exercice_debut?: string | null
  exercice_fin?: string | null
  effectif_moyen?: number | null
}

export type CategorieEffectif = 'encadrement' | 'chef_equipe' | 'ouvrier' | 'administratif' | 'apprenti'
export interface LigneEffectif { categorie: CategorieEffectif; specialite?: string | null; effectif: number }

export type TypeHabilitation = 'sst' | 'caces' | 'habilitation_electrique' | 'amiante_ss3' | 'amiante_ss4' | 'travail_hauteur' | 'aipr' | 'autre'
export interface LigneHabilitation { type: TypeHabilitation; libelle?: string | null; nombre: number; valide_jusqu?: string | null }

/** Une ligne de matériel ou de véhicules. */
export interface LigneMoyen { quantite: number; designation: string; unite?: string | null; famille?: string | null }

export interface PosteCle {
  poste: string
  nom: string
  role: string
}

export interface MemoireConfig {
  id: string
  organization_id: string
  nom_entreprise?: string
  date_creation?: string
  gerant_nom?: string
  gerant_titre?: string
  zone_intervention?: string
  historique?: string
  activites?: string
  chiffre_affaires?: CAEntry[]
  organigramme_description?: string
  postes_cles?: PosteCle[]
  moyens_informatiques?: string
  vehicules?: string
  materiel?: string
  demarche_qualite?: string
  procedure_demarrage?: string
  gestion_securite?: string
  traitement_dechets?: string
  mesures_environnementales?: string
  fournisseurs_principaux?: string
  metiers?: string[]
  departements_intervention?: string[]
  effectifs_par_categorie?: LigneEffectif[]
  habilitations?: LigneHabilitation[]
  materiel_liste?: LigneMoyen[]
  vehicules_liste?: LigneMoyen[]
  sous_traitance_partenaires?: string
  sous_traitance_part_pct?: number
  sav_garantie?: string
  updated_at?: string
  created_at?: string
}

// ─── Dashboard Stats ──────────────────────────────────────────────────────────

export interface DashboardStats {
  projects_en_cours: number
  projects_soumis_ce_mois: number
  projects_gagnes: number
  taux_succes: number
  documents_expires: number
  documents_expirant_bientot: number
}
