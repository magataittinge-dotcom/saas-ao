import { useRef, useState } from 'react'
import { useUpdateDocument } from '@/hooks/useDocuments'
import { messageErreur } from '@/lib/erreurs'
import { Bouton } from '@/components/ui/bouton'
import { Dialogue } from '@/components/ui/dialogue'
import { ChampDate, GroupeChamp } from '@/components/ui/champ'
import { ListeDeroulante } from '@/components/ui/liste-deroulante'
import { Message } from '@/components/ui/message'
import {
  CATEGORY_TYPES, classementPropose, consigneDates, DOC_TYPE_LABELS, VAULT_CATEGORY_LABELS, VAULT_CATEGORY_ORDER, type Rubrique,
} from '@/lib/vault'
import type { Document, DocumentType } from '@/types'

interface Props {
  document: Document
  onClose: () => void
  /** Ouvert depuis une ligne de la liste des pièces : le type que la ligne demande. Seules les dates sont en jeu ; une pièce pas
   *  encore rangée l'est du même geste, sous ce type. */
  typeDemande?: string
}

/**
 * Ranger, modifier ou dater une pièce du coffre-fort (rubrique → type → dates) : le Dialogue du système, ses listes et ses dates.
 * L'état est recalculé par le serveur (services/vault_classifier.py) : jamais « prêt » par défaut.
 */
export default function ClassifyDocumentModal({ document: doc, onClose, typeDemande }: Props) {
  const aRanger = doc.category === 'unclassified'
  const datesSeules = typeDemande !== undefined && !aRanger
  const [{ type, category }, setClassement] = useState(() => classementPropose(doc, typeDemande))
  const [issuedDate, setIssuedDate] = useState(doc.issued_date ?? '')
  const [expiryDate, setExpiryDate] = useState(doc.expiry_date ?? '')
  const [echec, setEchec] = useState<string | null>(null)
  const dates = useRef<HTMLDivElement>(null)
  const { mutateAsync: updateDocument, isPending } = useUpdateDocument()

  const enregistrer = async () => {
    // une date mal écrite reste dans son champ, marquée : elle ne part pas comme une date vide
    const defaut = dates.current?.querySelector('[aria-invalid="true"]') ? 'Vérifiez la date\u00a0: elle s’écrit comme 24/12/2026.'
      : datesSeules && !issuedDate && !expiryDate ? 'Indiquez au moins une date.' : null
    setEchec(defaut)
    if (defaut) return
    try {
      await updateDocument({ id: doc.id, payload: { type, category, issued_date: issuedDate || null, expiry_date: expiryDate || null } })
      onClose()
    } catch (err) {
      setEchec(await messageErreur(err, 'L’enregistrement n’a pas abouti. Vos choix sont gardés\u00a0: réessayez.'))
    }
  }
  const consigne = consigneDates(type, issuedDate, expiryDate)

  return (
    <Dialogue
      ouvert
      onOuvert={(ouvert) => { if (!ouvert && !isPending) onClose() }}
      taille="petit"
      titre={typeDemande !== undefined ? (doc.valable_jusqu_au ? 'Corriger la date' : 'Indiquer la date') : aRanger ? 'Ranger la pièce' : 'Modifier la pièce'}
      description={<span className="block truncate">{doc.file_name}</span>}
      actions={<>
        <Bouton variante="secondaire" onClick={onClose} disabled={isPending}>Annuler</Bouton>
        <Bouton variante="principal" onClick={() => { void enregistrer() }} enCours={isPending} libelleEnCours="Enregistrement…">{aRanger && typeDemande === undefined ? 'Ranger' : 'Enregistrer'}</Bouton>
      </>}
    >
      <div className="grid gap-4">
        {!datesSeules && <>
          <GroupeChamp libelle="Rubrique">
            <ListeDeroulante
              valeur={category}
              onChange={(v) => setClassement({ type: CATEGORY_TYPES[v as Rubrique][0], category: v as Rubrique })}
              options={VAULT_CATEGORY_ORDER.map((cat) => ({ valeur: cat, libelle: VAULT_CATEGORY_LABELS[cat] }))}
            />
          </GroupeChamp>
          <GroupeChamp libelle="Type de pièce">
            <ListeDeroulante
              valeur={type}
              onChange={(v) => setClassement({ type: v as DocumentType, category })}
              options={CATEGORY_TYPES[category].map((t) => ({ valeur: t, libelle: DOC_TYPE_LABELS[t] ?? t }))}
            />
          </GroupeChamp>
        </>}
        <div ref={dates} className="grid grid-cols-2 gap-3">
          <GroupeChamp libelle="Émise le">
            <ChampDate valeur={issuedDate} onChange={(iso) => setIssuedDate(iso ?? '')} />
          </GroupeChamp>
          <GroupeChamp libelle="Valable jusqu’au">
            <ChampDate valeur={expiryDate} onChange={(iso) => setExpiryDate(iso ?? '')} />
          </GroupeChamp>
        </div>
        {consigne && <p className="-mt-1 text-xs text-fg-2">{consigne}</p>}
        {echec && <Message ton="erreur">{echec}</Message>}
      </div>
    </Dialogue>
  )
}
