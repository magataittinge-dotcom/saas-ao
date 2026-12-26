import { createContext, useContext } from 'react'
import type { ChecklistItem } from '@/types'
import { Bouton } from '@/components/ui/bouton'
import { CaseACocher } from '@/components/ui/case'
import { demandeDeSignature } from '@/lib/passageLu'

// Signature d'une pièce de la checklist. La règle vient du serveur
// (signature_required, services/ai/checklist_matcher.signature_requise) :
//   • DC1, DC2, DUME — la réglementation n'impose pas de signature, sauf si
//     les documents de la consultation l'exigent (service-public F32144, F32106) ;
//   • acte d'engagement — signé à l'attribution (ATTRI1 ; R17445, F23784),
//     sauf exigence du RC dès l'offre ;
//   • déclaration sur l'honneur — confirmation toujours demandée.

// Chaque mention dit d'où elle vient : l'extrait du RC lu (avec son article et sa page, et un
// lien « Voir dans le DCE »), ou la règle générale citée (service-public). Jamais l'un sans l'autre.

export type MentionSignature =
  | { kind: 'case' }
  | { kind: 'texte'; texte: string }
  | { kind: 'rien' }

/** Règles générales, quand le RC ne dit rien de la signature (sources vérifiées, B1 §5). */
const REGLE_SANS_SIGNATURE = 'Aucune signature n’est exigée au dépôt, sauf si le règlement de la consultation la demande (service-public F32144, F32106).'
const REGLE_ATTRIBUTION = 'L’acte d’engagement est signé par l’attributaire (modèle facultatif du ministère de l’économie ; service-public R17445).'

/** « RC — Article 5.2 — Présentation des candidatures, page 7 » : où la ligne a été lue. */
export function libelleSourceRc(
  item: Pick<ChecklistItem, 'source_document' | 'source_page' | 'source_article'>,
): string | null {
  const doc = (item.source_document ?? '').trim()
  if (!doc && !item.source_article) return null
  const morceaux = [doc || 'Règlement de la consultation', item.source_article, item.source_page ? `page ${item.source_page}` : null]
  return morceaux.filter(Boolean).join(' — ').replace(/ — page /, ', page ')
}

/** La règle qui accompagne la mention quand le RC n'exige pas de signature. */
export function regleSignature(
  item: Pick<ChecklistItem, 'document_type_required' | 'signature_required'>,
): string | null {
  if (item.signature_required) return null
  if (item.document_type_required === 'acte_engagement_template') return REGLE_ATTRIBUTION
  if (SIGNATURE_NON_DEMANDEE.has(item.document_type_required)) return REGLE_SANS_SIGNATURE
  return null
}

const SIGNATURE_NON_DEMANDEE = new Set(['dc1_template', 'dc2_template', 'dume'])

export function mentionSignature(
  item: Pick<ChecklistItem, 'document_type_required' | 'signature_required'>,
): MentionSignature {
  if (item.signature_required) return { kind: 'case' }
  if (item.document_type_required === 'acte_engagement_template') {
    return { kind: 'texte', texte: "Acte d’engagement : à signer à l’attribution" }
  }
  if (SIGNATURE_NON_DEMANDEE.has(item.document_type_required)) {
    return { kind: 'texte', texte: 'Signature non demandée pour ce formulaire' }
  }
  return { kind: 'rien' }
}

/** Le document source est-il le règlement de la consultation ? (vide : la ligne vient du RC, comme libelleSourceRc le suppose) */
function sourceEstLeRc(document: string | null | undefined): boolean {
  const nom = (document ?? '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim()
  return nom === '' || /(^|[^a-z])(rc|rdc|reglement)([^a-z]|$)/.test(nom)
}

/** La phrase du règlement que l'écran a déjà dite pour toute la liste (`SignatureCommune`) : chaque pièce ne la répète pas. */
export const DemandeDejaDite = createContext<string | null>(null)

/** « Le règlement demande une signature : « … » », une fois pour toutes les pièces qu'elle vise. */
export function SignatureCommune({ items }: { items: readonly Pick<ChecklistItem, 'source_in_rc' | 'source_document'>[] }) {
  const demande = useContext(DemandeDejaDite)
  if (!demande) return null
  const document = items.find((i) => demandeDeSignature(i.source_in_rc) === demande)?.source_document
  return <p data-signature-commune="" className="basis-full text-sm text-fg-2">{demandeur(document)} demande une signature{`\u00a0: «\u00a0${demande}\u00a0».`}</p>
}

const demandeur = (document: string | null | undefined) => (sourceEstLeRc(document) ? 'Le règlement de la consultation' : 'Le dossier de consultation')

/** La phrase qui cite d'où vient la signature demandée (ou null quand rien n'est lu dans le RC). */
export function phraseSourceSignature(
  item: Pick<ChecklistItem, 'document_type_required' | 'signature_required' | 'signature_demandee' | 'source_document' | 'source_page' | 'source_article' | 'source_in_rc'>,
  dejaDite: string | null = null,
): string | null {
  if (!(item.signature_required || item.signature_demandee) || item.document_type_required === 'declaration_honneur') return null
  const source = libelleSourceRc(item)
  if (!source) return null
  const demande = demandeDeSignature(item.source_in_rc)      // toute une liste à signer : ses mots, la ligne de la pièce n'en dit rien
  if (demande && demande === dejaDite) return `Signature demandée. Source\u00a0: ${source}`
  // R19 : « le règlement de la consultation » seulement si le passage lu est dans le RC ; sinon le dossier (acte d'engagement, CCAP…).
  return `${demandeur(item.source_document)} demande une signature${demande ? `\u00a0: «\u00a0${demande}\u00a0»` : ''}. Source\u00a0: ${source}`
}

export default function SignatureLigne({
  item, onToggleSignature, onOpenSource,
}: {
  item: ChecklistItem
  onToggleSignature?: (confirmee: boolean) => void
  /** Ouvre le passage du RC lu (panneau « Voir dans le DCE »). */
  onOpenSource?: (item: ChecklistItem) => void
}) {
  const dejaDite = useContext(DemandeDejaDite)
  const mention = mentionSignature(item)
  const regle = regleSignature(item)
  if (mention.kind === 'texte') {
    return (
      <div className="piece-signature">
        <p className="piece-note">{mention.texte}</p>
        {regle && <p className="piece-note">{regle}</p>}
      </div>
    )
  }
  const phrase = phraseSourceSignature(item, dejaDite)
  if (mention.kind === 'case' ? !onToggleSignature : !phrase) return null
  // « case » : le RC (ou la déclaration sur l'honneur) demande une signature ; la phrase seule, pour un tableau de prix, un pouvoir
  return (
    <div className="piece-signature">
      {/* La case du système (plus de case native) : toute la rangée est la cible, 44 px */}
      {mention.kind === 'case' && onToggleSignature && <CaseACocher
        coche={item.signature_confirmed ?? false}
        onChange={onToggleSignature}
        libelle={<>
          Je confirme avoir signé ce document
          {!item.signature_confirmed && <span className="piece-note"> (demandé pour que la pièce soit prête)</span>}
        </>}
      />}
      {phrase && (
        <p className="piece-note">
          {phrase}{' '}
          {onOpenSource && item.source_exigence_id && (
            <Bouton variante="lien" data-piece-source="" onClick={() => onOpenSource(item)}>Voir dans le dossier</Bouton>
          )}
        </p>
      )}
    </div>
  )
}
