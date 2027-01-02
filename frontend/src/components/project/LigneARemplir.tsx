import { useRef, useState } from 'react'
import { Download, ExternalLink, Upload } from 'lucide-react'
import { Link } from 'react-router-dom'
import FormatDuTableau from '@/components/project/FormatDuTableau'
import ControleTableau, { formeVerifiee, phraseLettres, phraseMontant } from '@/components/project/ControleTableau'
import { EtatDePiece, LignePiece } from '@/components/project/LignePiece'
import NonConcerneBouton, { estNonConcernee } from '@/components/project/NonConcerne'
import RetirerDepot from '@/components/project/RetirerDepot'
import RetirerPiece from '@/components/project/RetirerPiece'
import SignatureLigne, { phraseSourceSignature } from '@/components/project/SignatureLigne'
import EntreeFichier from '@/components/depot/EntreeFichier'
import { Bouton } from '@/components/ui/bouton'
import { MenuElement } from '@/components/ui/menu'
import { useGestesPiece } from '@/hooks/useGestesPiece'
import { usePrerempli } from '@/hooks/usePrerempli'
import { useTableauPropose } from '@/hooks/useTableauPropose'
import { useTotauxAVerifier } from '@/hooks/useTotauxAVerifier'
import { enumerer } from '@/lib/depotDossier'
import { lienChamp } from '@/lib/entreprise/champsFiche'
import { espacesFr } from '@/lib/espacesFr'
import { passageLu } from '@/lib/passageLu'
import { ouvrirPiece, seLitDansUnOnglet, telechargerAttestation, telechargerCadre, telechargerFormulaire, telechargerModele, telechargerPiece, telechargerTableauVierge } from '@/lib/fichierPiece'
import { estAjoutee, estCahier, nomARemplir, nomLot } from '@/lib/nomsPieces'
import { libelleSource } from '@/lib/resumeAO'
import { noteDepot, statutPiece, type StatutPiece } from '@/lib/statutPiece'
import { api } from '@/services/api'
import type { ChecklistItem, TableauPropose } from '@/types'

/** Ce que le serveur accepte d'un document rempli (routers/candidature.py). */
export const FORMATS_REMPLIS = '.pdf,.docx,.doc,.odt,.rtf,.xlsx,.xlsm,.xls,.ods'
/** Hors tableau de prix, une photo aussi : l'attestation de visite se signe sur le chantier. Elle est rangée en PDF. */
export const FORMATS_SIGNES = `${FORMATS_REMPLIS},.jpg,.jpeg,.png`

// Formulaires nationaux qui ne sont jamais dans le dossier de l'acheteur : la page du ministère (adresse stable), à télécharger,
// compléter puis déposer. Aucun numéro de formulaire : service-public (F32144, F32106) classe DC1, DC2 et DUME en « Modèle de document ».
const PAGE_OFFICIELLE = 'https://www.economie.gouv.fr/daj/formulaires-declaration-du-candidat'
const FORMULAIRES_OFFICIELS = new Set(['dc1_template', 'dc2_template', 'dc4_template', 'declaration_honneur'])
// Ceux que Synorix a, et préremplit (backend/assets/formulaires).
const OFFICIELS_PREREMPLIS = new Set(['dc1_template', 'dc2_template'])

// Le champ de « Mon entreprise » derrière un renseignement qui reste à donner (services/formulaire_prerempli.py) : le lien y mène.
const CHAMP_A_RENSEIGNER: Record<string, string> = {
  'nom de l’entreprise': 'raison_sociale', 'forme juridique': 'forme_juridique', 'adresse du siège': 'adresse_siege', 'nom du dirigeant': 'dirigeant',
  'fonction du dirigeant': 'fonction_dirigeant', 'e-mail': 'email', 'téléphone': 'tel', 'chiffre d’affaires': 'chiffres',
  'effectif moyen': 'chiffres',
}

/** La précision du serveur redit-elle le nom de la pièce (« DC1 — Lettre de candidature » sous « Lettre de candidature (DC1) ») ? */
export function redit(precision: string, nom: string): boolean {
  const mots = (t: string) => t.toLowerCase().replace(/[^a-z0-9àâçéèêëîïôùûü ]+/g, ' ').split(/\s+/).filter((m) => m.length > 2)
  const duNom = new Set(mots(nom))
  return mots(precision).every((m) => duNom.has(m))
}

/** « Déclaration de sous-traitance (DC4), avec les pièces du sous-traitant : RIB… », sous le nom de la ligne : « Avec les pièces… ». */
export function sansLeNom(precision: string, nom: string): string {
  const redite = precision.replace(/'/g, '’').startsWith(`${nom.replace(/'/g, '’')}, `)       // le serveur écrit « l'offre », l'écran « l’offre »
  const reste = redite ? precision.slice(nom.length + 2) : precision
  return reste.charAt(0).toUpperCase() + reste.slice(1)
}

export const estTableauDePrix = (item: Pick<ChecklistItem, 'document_group'>): boolean => item.document_group === 'workflow'

/** « Devis détaillé par bâtiment » : le prix que l'acheteur demande sans donner de tableau à remplir. */
export const estDevis = (item: Pick<ChecklistItem, 'document_group' | 'details'>): boolean => estTableauDePrix(item) && /^(une? )?devis\b/i.test(item.details ?? '')

/** L'état d'un tableau de prix, dans ses mots : il se remplit ; déposé, sa forme est vérifiée, relue par la personne, ou ni l'un ni l'autre. */
function etatTableau(item: ChecklistItem, statut: StatutPiece): string {
  if (statut.code === 'a-joindre') return 'À remplir'
  if (statut.code !== 'pret') return statut.texte
  return item.motif ? 'Relu' : formeVerifiee(item.tableau) ? 'Rempli et vérifié' : 'Déposé'
}

/** D'où vient le document à remplir, quand rien n'est encore déposé. */
function provenance(item: ChecklistItem, prerempli: boolean, tableauFourni?: string): string {
  if (estCahier(item)) return item.jointe ? 'Fichier de l’acheteur, joint tel quel' : item.signature_required ? 'Fichier de l’acheteur, à signer puis à déposer' : 'Fichier de l’acheteur'
  if (item.cadre) return `${item.cadre.restantes.length ? 'Prérempli' : 'Rempli'} avec les renvois à votre mémoire`
  if (estAjoutee(item)) return 'Ajoutée par vous'
  if (item.template_project_doc_id) return prerempli ? 'Modèle de l’acheteur, prérempli par Synorix' : 'Modèle de l’acheteur à compléter'
  if (item.modele_annexe) return `En annexe de «\u00a0${item.modele_annexe}\u00a0», à compléter`
  if (tableauFourni) return `Ce tableau n’est pas dans le dossier, qui contient «\u00a0${tableauFourni}\u00a0»\u00a0: demandez à l’acheteur lequel remettre.`
  if (item.attestation_preparee) return 'Préparée par Synorix, à votre nom\u00a0: relisez-la, datez-la et signez-la'
  if (item.modele_acheteur) return 'Modèle de l’acheteur, à lui demander s’il n’est pas dans le dossier'
  if (FORMULAIRES_OFFICIELS.has(item.document_type_required)) return `Modèle officiel (ministère de l’Économie)${prerempli ? ', prérempli par Synorix' : ''}`
  if (item.phase === 'attribution') return 'Document de l’acheteur, remis à l’entreprise retenue'
  if (estDevis(item)) return 'À établir par vous'
  return estTableauDePrix(item) ? 'Aucune trame repérée dans le dossier\u00a0: demandez-la à l’acheteur, ou déposez votre propre tableau.' : 'À demander au maître d’ouvrage'
}

/** Ce que porte le tableau que Synorix prépare faute de trame, et ce qui reste à y écrire. */
function resteDuTableau({ ouvrages, quantites, options }: TableauPropose): string {
  const suite = 'vos prix\u00a0: les totaux se calculent. Puis déposez-le ici.'
  if (!ouvrages) return `Synorix vous prépare un tableau vierge. Écrivez-y vos ouvrages, leurs quantités et ${suite}`
  const reprises = ouvrages > 1 ? `${ouvrages} lignes reprises` : '1 ligne reprise'
  const mesurees = quantites ? `, dont ${quantites} avec ${quantites > 1 ? 'leur quantité' : 'sa quantité'}` : ''
  const aPart = options ? ` ${options > 1 ? 'Les options s’y chiffrent' : 'L’option s’y chiffre'} à part, hors du total.` : ''
  return `Synorix vous prépare un tableau\u00a0: ${reprises} du cahier des charges${mesurees}.${aPart} Vérifiez ses lignes, complétez les quantités et ${suite}`
}

const QUESTIONS_DITES = 5

/** Les questions du cadre auxquelles l'entreprise répond elle-même. */
function resteDuCadre(restantes: string[]): string {
  const dites = restantes.slice(0, QUESTIONS_DITES).map((q) => `«\u00a0${espacesFr(q)}\u00a0»`).join(', ')
  const autres = restantes.length - QUESTIONS_DITES
  return `Téléchargez-le, complétez ${dites}${autres > 0 ? ` et ${autres} autre${autres > 1 ? 's' : ''}` : ''}, puis déposez-le ici.`
}

/**
 * Un document que l'acheteur demande de remplir : formulaire (DC1, acte d'engagement…) ou tableau de prix ; ou l'un de ses cahiers
 * (CCAP, CCTP), déjà joint, à déposer seulement s'il se rend signé. LA même ligne aux étapes Pièces et Déposer, avec tous ses
 * gestes : télécharger la trame, déposer le document rempli (bouton, ou fichier glissé sur la ligne), le relire, le retirer,
 * l'écarter. D'un tableau de prix, Synorix ne vérifie que la forme (lignes remplies, total lu, trame de l’acheteur respectée), jamais les prix.
 */
export default function LigneARemplir({ item, echeance, onOpenSource, tableauFourni }: {
  item: ChecklistItem
  /** Date limite de remise (AAAA-MM-JJ). */
  echeance?: string | null
  /** « Voir dans le dossier » : le passage du règlement d'où la ligne a été lue (étape Pièces). */
  onOpenSource?: (item: ChecklistItem) => void
  /** Un tableau de prix demandé dont le dossier n'a pas la trame : celui que l'acheteur a fourni à sa place. */
  tableauFourni?: string
}) {
  const { enCours, faire, changer, relire, refuser, concerner, signer, pied } = useGestesPiece(item)
  const entree = useRef<HTMLInputElement>(null)
  const [aRetirer, setARetirer] = useState<'fichier' | 'piece' | null>(null)

  const prix = estTableauDePrix(item)
  const ecartee = estNonConcernee(item)
  const depot = item.completed_project_doc_id
  const trame = item.template_project_doc_id
  const statut = statutPiece(item, echeance)
  // Un formulaire porte son nom usuel, puis la précision du serveur si elle ajoute quelque chose, sans redire ce nom.
  const nom = espacesFr(nomARemplir(item))
  const precision = sansLeNom(espacesFr((item.details ?? '').trim()), nom)
  const cahier = estCahier(item)
  const ajoutee = estAjoutee(item)
  const cadre = item.cadre
  const remplace = depot || item.jointe
  const officiel = !item.modele_annexe && !item.modele_acheteur && OFFICIELS_PREREMPLIS.has(item.document_type_required)
  const formulaire = trame ?? (officiel ? item.document_type_required : undefined)
  const totaux = useTotauxAVerifier(item.project_id, prix && !depot && !ecartee ? trame : undefined)
  // Sans trame, et sans qu'un autre document soit à demander à l'acheteur : Synorix prépare un tableau.
  const propose = useTableauPropose(item.project_id, prix && item.document_type_required === 'dpgf_template' && !trame && !depot && !ecartee
    && !tableauFourni && !item.modele_acheteur && item.phase !== 'attribution' ? item.id : undefined)
  const { remplis, a_renseigner: aRenseigner, lot_a_ecrire: lotAEcrire, avance_a_cocher: avanceACocher, lu } = usePrerempli(item.project_id, prix || cahier || cadre || ecartee ? undefined : formulaire)
  const prerempli = remplis.length > 0
  // Un DC1 ou un DC2 remis en PDF ne se préremplit pas : celui du ministère, en Word, oui.
  const enWord = trame && officiel && lu && !prerempli && !aRenseigner.length && !depot ? item.document_type_required : undefined
  const ministere = usePrerempli(item.project_id, enWord)
  const trameDite = prerempli ? 'la trame préremplie' : cahier ? 'le fichier' : cadre ? `le cadre ${cadre.restantes.length ? 'prérempli' : 'rempli'}` : 'la trame'
  const lot = nomLot(item.lot)
  const piece = lot ? `${nom}, ${lot}` : nom
  // la phrase de la signature cite déjà le document, l'article et la page
  const source = item.source_document && !phraseSourceSignature(item) ? libelleSource({ document: item.source_document, page: item.source_page ?? null }) : null

  const envoyer = (fichier: File) => {
    const formulaire = new FormData()
    formulaire.append('file', fichier)
    void changer('depot', () => api.post(`/projects/${item.project_id}/checklist/${item.id}/upload-completed`, formulaire),
      'Le document rempli n’a pas pu être déposé.')
  }
  const recevoir = (fichiers: File[]) => {
    if (fichiers.length > 1) refuser('Cette pièce se dépose en un seul fichier.')
    else if (fichiers[0]) envoyer(fichiers[0])
  }
  // « Je l'ai relu » : le contrôle laisse un fichier « À relire » (un scan n'a pas de texte, une ligne reste sans prix exprès) ; la
  // personne le clôt elle-même, et peut y revenir. La liste se relit même après un refus : un collègue a pu le remplacer.
  const marquerRelu = (relu: boolean) => {
    void faire('relu', async () => {
      try {
        await api.post(`/projects/${item.project_id}/documents/${depot}/relu`, { relu })
      } finally {
        await relire()
      }
    }, 'Ce geste n’a pas pu être enregistré.')
  }

  return (
    <>
      <LignePiece
        id={item.id}
        nom={nom}
        onFichiers={ecartee || enCours ? undefined : recevoir}
        sous={<>
          {!prix && precision && !redit(precision, nom) && !/^[a-z0-9_-]+$/i.test(precision) && <p className="mt-0.5 break-words text-sm text-fg-2">{precision}</p>}
          <p className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 break-words text-sm text-fg-2">
            {lot && <span>{lot}</span>}
            {(item.depot_nom || !ecartee) && <span>{item.depot_nom || provenance(item, prerempli, tableauFourni)}</span>}
            {/* La trame se télécharge par un lien, à côté de ce qu'elle est : le seul bouton de la ligne est le dépôt. */}
            {ecartee ? null : trame || item.modele_annexe || prerempli ? (
              <Bouton variante="lien" disabled={enCours !== null} enCours={enCours === 'trame'} libelleEnCours="Téléchargement…" aria-label={`Télécharger ${trameDite}\u00a0: ${piece}`}
                onClick={() => { void faire('trame', () => cadre ? telechargerCadre(item.project_id, item.id, nom)
                  : formulaire && prerempli ? telechargerFormulaire(item.project_id, formulaire, nom)
                  : trame ? telechargerPiece(item.project_id, trame, nom) : telechargerModele(item.project_id, item.id, nom), 'Le téléchargement n’a pas abouti.') }}>
                <Download aria-hidden size={14} strokeWidth={1.5} />
                Télécharger {trameDite}
              </Bouton>
            ) : propose ? (
              <Bouton variante="lien" disabled={enCours !== null} enCours={enCours === 'trame'} libelleEnCours="Téléchargement…" aria-label={`Télécharger un tableau à remplir\u00a0: ${piece}`}
                onClick={() => { void faire('trame', () => telechargerTableauVierge(item.project_id, item.id, nom), 'Le téléchargement n’a pas abouti.') }}>
                <Download aria-hidden size={14} strokeWidth={1.5} />
                Télécharger un tableau à remplir
              </Bouton>
            ) : item.attestation_preparee ? (
              <Bouton variante="lien" disabled={enCours !== null} enCours={enCours === 'trame'} libelleEnCours="Téléchargement…" aria-label={`Télécharger l’attestation\u00a0: ${piece}`}
                onClick={() => { void faire('trame', () => telechargerAttestation(item.project_id, item.id, nom), 'Le téléchargement n’a pas abouti.') }}>
                <Download aria-hidden size={14} strokeWidth={1.5} />
                Télécharger l’attestation
              </Bouton>
            ) : !item.modele_acheteur && FORMULAIRES_OFFICIELS.has(item.document_type_required) ? (
              <Bouton asChild variante="lien"><a href={PAGE_OFFICIELLE} target="_blank" rel="noreferrer" aria-label="Formulaire officiel, sur economie.gouv.fr (nouvel onglet)"><ExternalLink size={14} strokeWidth={1.5} aria-hidden />Formulaire officiel</a></Bouton>
            ) : null}
            {depot && !ecartee && (seLitDansUnOnglet(item.depot_nom) ? (
              <Bouton variante="lien" disabled={enCours !== null} aria-label={`Voir la version déposée\u00a0: ${piece} (nouvel onglet)`}
                onClick={() => { void faire('version', () => ouvrirPiece(item.project_id, depot, item.depot_nom ?? nom), 'Le fichier déposé n’a pas pu s’ouvrir.') }}>
                Voir la version déposée
              </Bouton>
            ) : (
              <Bouton variante="lien" disabled={enCours !== null} enCours={enCours === 'version'} libelleEnCours="Téléchargement…" aria-label={`Télécharger la version déposée\u00a0: ${piece}`}
                onClick={() => { void faire('version', () => telechargerPiece(item.project_id, depot, item.depot_nom ?? nom), 'Le téléchargement du fichier déposé n’a pas abouti.') }}>
                Télécharger la version déposée
              </Bouton>
            ))}
          </p>
          {cadre && cadre.restantes.length > 0 && !ecartee && <p className="mt-0.5 break-words text-sm text-fg-2">{resteDuCadre(cadre.restantes)}</p>}
          {propose && <p className="mt-0.5 break-words text-sm text-fg-2">{resteDuTableau(propose)}</p>}
          {(prerempli || aRenseigner.length > 0) && !depot && (
            <p className="mt-0.5 break-words text-sm text-fg-2">
              {prerempli
                ? `Déjà écrits\u00a0: ${enumerer(remplis)}. Relisez-les, complétez le reste, puis déposez le formulaire ici.`
                : 'Synorix peut écrire l’identité de votre entreprise dans ce formulaire.'}
              {aRenseigner.length > 0 && <>
                {' '}À compléter dans <Link to={lienChamp(CHAMP_A_RENSEIGNER[aRenseigner[0]], 'identite')} className="font-medium text-fg underline underline-offset-2">Mon entreprise</Link>&nbsp;: {enumerer(aRenseigner)}.
              </>}
            </p>
          )}
          {lotAEcrire && !depot && (
            <p className="mt-0.5 break-words text-sm text-fg-2">
              {`Ce formulaire n’a pas de ligne pour votre lot\u00a0: écrivez «\u00a0${espacesFr(lotAEcrire)}\u00a0» sur sa première page, l’acheteur saura à quel lot vous répondez.`}
            </p>
          )}
          {avanceACocher && !depot && (
            <p className="mt-0.5 break-words text-sm text-fg-2">
              {'Cochez votre choix pour l’avance, la somme versée au démarrage\u00a0: sans réponse, l’acheteur écrit qu’il y verra une renonciation.'}
            </p>
          )}
          {enWord && ministere.remplis.length > 0 && (
            <p className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 break-words text-sm text-fg-2">
              <span>La trame de l’acheteur se complète à la main. Le modèle officiel, en Word, porte déjà les renseignements de votre entreprise.</span>
              <Bouton variante="lien" disabled={enCours !== null} enCours={enCours === 'officiel'} libelleEnCours="Téléchargement…" aria-label={`Télécharger le modèle officiel prérempli\u00a0: ${piece}`}
                onClick={() => { void faire('officiel', () => telechargerFormulaire(item.project_id, enWord, nom), 'Le téléchargement n’a pas abouti.') }}>
                <Download aria-hidden size={14} strokeWidth={1.5} />
                Télécharger le modèle officiel prérempli
              </Bouton>
            </p>
          )}
          {totaux.length > 0 && (
            <div className="mt-0.5 space-y-0.5 break-words text-sm text-fg-2">
              <p>À voir avec l’acheteur avant de chiffrer&nbsp;: {totaux.length > 1 ? 'des formules de son tableau sont' : 'une formule de son tableau est'} à vérifier.</p>
              <ul className="space-y-0.5">{totaux.map((phrase) => <li key={phrase}>{espacesFr(phrase)}.</li>)}</ul>
            </div>
          )}
          {item.tableau && !ecartee && <ControleTableau tableau={item.tableau} />}
          {item.montant_offre && !ecartee && <p className="mt-0.5 break-words text-sm text-fg-2">{phraseMontant(item.montant_offre)}</p>}
          {!ecartee && item.montants_en_lettres?.map((montant) => <p key={montant} className="mt-0.5 break-words text-sm text-fg-2">{phraseLettres(montant)}</p>)}
          {item.a_relire && (
            <p className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 break-words text-sm text-fg-2">
              {/* le motif d'un tableau à relire est fait de ses remarques, écrites au-dessus */}
              {item.motif && item.tableau?.valid !== false && <span>{espacesFr(item.motif)}</span>}
              <Bouton variante="lien" aria-label={`Je l’ai relu\u00a0: ${piece}`} disabled={enCours !== null} enCours={enCours === 'relu'} libelleEnCours="Enregistrement…"
                onClick={() => marquerRelu(true)}>Je l’ai relu</Bouton>
            </p>
          )}
          {prix && item.format_demande && !ecartee && (
            <FormatDuTableau item={{ ...item, format_demande: item.format_demande }} source={source} piece={piece} gestes={{ enCours, changer, relire }} />
          )}
          {/* Un format que Synorix ne tranche pas (« xls ou pdf ») : la phrase du règlement le dit */}
          {prix && !item.format_demande && /\b(pdf|xlsx?|excel|tableur)\b/i.test(passageLu(item.source_in_rc)) && (
            <p className="piece-note">Lu dans le dossier&nbsp;: «&nbsp;{passageLu(item.source_in_rc)}&nbsp;»</p>
          )}
          {/* Signature : case seulement si elle est demandée, sinon la mention */}
          <SignatureLigne item={item} onToggleSignature={signer} onOpenSource={onOpenSource} />
          {noteDepot(item) && <p className="piece-note">{noteDepot(item)}</p>}
          {source && <p className="piece-note">Source&nbsp;: {source}</p>}
          <EntreeFichier ref={entree} accept={prix ? FORMATS_REMPLIS : FORMATS_SIGNES} onChange={(e) => {
            const fichiers = Array.from(e.target.files ?? [])
            e.target.value = ''
            recevoir(fichiers)
          }} />
        </>}
        etat={<EtatDePiece statut={statut} texte={prix ? etatTableau(item, statut) : undefined} />}
        actions={ecartee ? null : (
          // « Déposer » : un verbe, comme « Choisir » sur les autres lignes ; le nom de la pièce est le titre de la ligne
          // (jury, tour 3 : « Déposer le formulaire » poussait la carte hors de la gouttière à 390 px).
          <Bouton variante="secondaire" disabled={enCours !== null} enCours={enCours === 'depot'} libelleEnCours="Dépôt…"
            aria-label={`${remplace ? 'Remplacer' : cahier ? 'Déposer le fichier signé' : prix ? 'Déposer le tableau' : ajoutee ? 'Déposer le fichier' : 'Déposer le formulaire'}\u00a0: ${piece}`} onClick={() => entree.current?.click()}>
            <Upload aria-hidden size={16} strokeWidth={1.5} />
            {remplace ? 'Remplacer' : 'Déposer'}
          </Bouton>
        )}
        menu={(
          <NonConcerneBouton item={item} piece={piece} onNonConcerne={concerner} onRetirer={ajoutee ? () => setARetirer('piece') : undefined}>
            {item.source_exigence_id && onOpenSource && <MenuElement onSelect={() => onOpenSource(item)}>Voir dans le dossier</MenuElement>}
            {depot && item.motif && !item.a_relire && <MenuElement onSelect={() => marquerRelu(false)}>Remettre «&nbsp;À relire&nbsp;»</MenuElement>}
            {depot && <MenuElement onSelect={() => setARetirer('fichier')}>Retirer le fichier déposé</MenuElement>}
          </NonConcerneBouton>
        )}
        pied={pied}
      />
      <RetirerDepot item={item} ouvert={aRetirer === 'fichier'} onFermer={() => setARetirer(null)} relire={relire} />
      <RetirerPiece item={item} nom={nom} ouvert={aRetirer === 'piece'} onFermer={() => setARetirer(null)} relire={relire} />
    </>
  )
}
