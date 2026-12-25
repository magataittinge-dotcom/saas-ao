import { Message } from '@/components/ui/message'
import type { NonEnvoyes } from '@/lib/formatsDepot'

/** Les fichiers d'un dépôt restés hors du dossier, et pourquoi : pas envoyés, ou laissés dans l'archive. */
export default function FichiersNonEnvoyes({ fichiers, onFermer, className }: { fichiers: NonEnvoyes; onFermer: () => void; className?: string }) {
  if (fichiers.nombre === 0) return null
  return (
    <Message ton={fichiers.aReprendre ? 'erreur' : 'info'} titre={fichiers.nombre > 1 ? 'Ces fichiers n’ont pas été ajoutés' : 'Ce fichier n’a pas été ajouté'} onFermer={onFermer} className={className}>
      <ul className="grid gap-0.5">{fichiers.phrases.map((phrase, i) => <li key={i} className="break-words">{phrase}</li>)}</ul>
    </Message>
  )
}
