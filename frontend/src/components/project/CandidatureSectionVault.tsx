import { useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import type { ChecklistItem, Document } from '@/types'
import ClassifyDocumentModal from '@/components/vault/ClassifyDocumentModal'
import SignatureLigne, { phraseSourceSignature } from '@/components/project/SignatureLigne'
import NonConcerneBouton, { estNonConcernee } from '@/components/project/NonConcerne'
import RetirerPiece from '@/components/project/RetirerPiece'
import { noteDepot, noteValidite, statutPiece } from '@/lib/statutPiece'
import { SectionEtape } from '@/components/etape'
import { EtatDePiece, LignePiece, ListePieces } from '@/components/project/LignePiece'
import { MenuElement } from '@/components/ui/menu'
import { Bouton } from '@/components/ui/bouton'
import { lectureCoffre } from '@/hooks/useDocuments'
import { useGestesPiece } from '@/hooks/useGestesPiece'
import { passageLu } from '@/lib/passageLu'
import { estAjoutee, nomLot, nomPiece } from '@/lib/nomsPieces'
import { libelleSource } from '@/lib/resumeAO'

type VaultCategory = 'administratif' | 'assurances' | 'financier' | 'technique' | 'offre'

const CATEGORY_ORDER: VaultCategory[] = ['administratif', 'assurances', 'financier', 'technique', 'offre']

const CATEGORY_LABELS: Record<VaultCategory, string> = {
  administratif: 'Pièces administratives',
  assurances:    'Assurances',
  financier:     'Capacités financières',
  technique:     'Capacités techniques',
  offre:         'Avec votre offre',
}

function categorize(item: ChecklistItem): VaultCategory {
  if (item.avec_l_offre) return 'offre'       // un devis, une notice : rangés dans l'offre du dossier à télécharger
  const text = `${item.document_type_required} ${item.details || ''}`.toLowerCase()
  // « assurance qualité » est une démarche, pas une police ; effectifs, titres et matériel se rangent comme dans l'arrêté du 22 mars 2019
  if (/assurance(?!s? (?:de la )?qualité)|décennale|decennale|rc[_ ]?(civile|professionnelle)|trc|dommages/.test(text))
    return 'assurances'
  if (/chiffre|ca\b|bilan|financ/.test(text))
    return 'financier'
  if (/qualibat|certificat|référence|reference|qualification|caces|amiante|chantier|effectif|titres? d.études|qualité\b|\biso\b|matériel|outillage/.test(text))
    return 'technique'
  return 'administratif'
}

interface Props {
  items: ChecklistItem[]
  onPickFromVault: (item: ChecklistItem) => void
  /** Conservé pour l'appelant : le coffre-fort s'ouvre depuis l'en-tête de l'étape. */
  onOpenVault?: () => void
  onOpenSource?: (item: ChecklistItem) => void
  /** Date limite de remise (AAAA-MM-JJ) : « À renouveler avant le dépôt ». */
  echeance?: string | null
}

export default function CandidatureSectionVault({
  items, onPickFromVault, onOpenSource, echeance,
}: Props) {
  const grouped = useMemo(() => {
    const map: Record<VaultCategory, ChecklistItem[]> = {
      administratif: [], assurances: [], financier: [], technique: [], offre: [],
    }
    for (const item of items) map[categorize(item)].push(item)
    return map
  }, [items])

  if (items.length === 0) return null

  // Un titre par famille de pièces, une liste par famille ; les comptes sont ceux du résumé (un seul calcul)
  return (
    <>
      {CATEGORY_ORDER.filter((cat) => grouped[cat].length > 0).map((cat) => (
        <SectionEtape key={cat} titre={CATEGORY_LABELS[cat]}>
          <ListePieces>
          {grouped[cat].map((item) => (
            <LigneDuCoffre
              key={item.id}
              item={item}
              onPick={() => onPickFromVault(item)}
              onOpenSource={onOpenSource}
              echeance={echeance}
            />
          ))}
          </ListePieces>
        </SectionEtape>
      ))}
    </>
  )
}

/** Une pièce que le coffre-fort fournit : demandée par le dossier, ou ajoutée par l'entreprise. */
export function LigneDuCoffre({
  item, onPick, onOpenSource, echeance,
}: {
  item: ChecklistItem
  echeance?: string | null
  onPick: () => void
  onOpenSource?: (item: ChecklistItem) => void
}) {
  const client = useQueryClient()
  const { concerner, signer, faire, relire, refuser, enCours, pied } = useGestesPiece(item)
  const [aRetirer, setARetirer] = useState(false)
  const [aDater, setADater] = useState<Document | null>(null)
  const nom = nomPiece(item.document_type_required, item.details)
  const statut = statutPiece(item, echeance)
  const note = noteValidite(item.document_type_required)
  const depot = noteDepot(item)
  const isLinked = !!item.linked_document_id
  // Rien ne part dans le dossier : « Choisir » ; une pièce y part : « Remplacer », ou donner sa date si elle reste à confirmer
  const aConfirmer = isLinked && !!item.jointe && item.status === 'warning'
  const geste = aConfirmer ? 'Indiquer la date' : item.jointe ? 'Remplacer' : 'Choisir'
  // la phrase de la signature cite déjà le document, l'article et la page
  const source = item.source_document && !phraseSourceSignature(item) ? libelleSource({ document: item.source_document, page: item.source_page ?? null }) : null

  const voirSource = item.source_exigence_id && onOpenSource ? () => onOpenSource(item) : undefined
  // Les dates de la pièce liée se donnent d'ici, sans quitter la liste. Le coffre-fort est relu : la pièce y a pu changer.
  const dater = () => {
    void faire('date', async () => {
      const piece = (await client.fetchQuery({ ...lectureCoffre, staleTime: 0 })).find((d) => d.id === item.linked_document_id)
      if (piece) {
        setADater(piece)
        return
      }
      refuser('Cette pièce n’est plus dans votre coffre-fort. Choisissez-en une autre.')
      await relire()
    }, 'Les dates de cette pièce n’ont pas pu s’ouvrir.')
  }
  const faits = [
    nomLot(item.lot),
    item.jointe && item.piece_nom ? item.piece_nom : null,
    isLinked && !item.jointe ? 'Lié au coffre-fort' : null,
    source ? `Source : ${source}` : null,
  ].filter(Boolean)

  return (<>
    <LignePiece
      id={item.id}
      nom={nom}
      sous={<>
        {faits.length > 0 && <p className="mt-0.5 break-words text-sm text-fg-2">{faits.join(' · ')}</p>}
        {note && statut.action && <p className="piece-note">{note}</p>}
        {depot && <p className="piece-note">{depot}</p>}
        {/* Les références : « au moins trois », « en milieu hospitalier », « de moins de 2 ans » ; prêtes ou non, c'est cette phrase qui dit lesquelles joindre. */}
        {item.source_in_rc && (item.document_type_required === 'attestation_travaux' || ['si-concerne', 'facultatif', 'attribution'].includes(statut.code)) && (
          <p className="piece-note">Lu dans le dossier&nbsp;: «&nbsp;{passageLu(item.source_in_rc)}&nbsp;»</p>
        )}
        <SignatureLigne item={item} onToggleSignature={signer} onOpenSource={onOpenSource} />
      </>}
      etat={<EtatDePiece statut={statut} />}
      actions={estNonConcernee(item) ? null : (
        <Bouton variante="secondaire" onClick={aConfirmer ? dater : onPick} enCours={enCours === 'date'} aria-label={`${geste}\u00a0: ${nom}`}>{geste}</Bouton>
      )}
      menu={(
        <NonConcerneBouton item={item} piece={nom} onNonConcerne={concerner} onRetirer={estAjoutee(item) ? () => setARetirer(true) : undefined}>
          {aConfirmer && <MenuElement onSelect={onPick}>Remplacer la pièce</MenuElement>}
          {isLinked && !aConfirmer && item.valable_jusqu_au && <MenuElement onSelect={dater}>Corriger la date</MenuElement>}
          {voirSource && <MenuElement onSelect={voirSource}>Voir dans le dossier</MenuElement>}
        </NonConcerneBouton>
      )}
      pied={pied}
    />
    <RetirerPiece item={item} nom={nom} ouvert={aRetirer} onFermer={() => setARetirer(false)} relire={relire} />
    {aDater && <ClassifyDocumentModal document={aDater} typeDemande={item.document_type_required} onClose={() => setADater(null)} />}
  </>)
}
