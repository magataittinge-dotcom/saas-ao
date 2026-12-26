import { espacesFr } from '@/lib/espacesFr'

// Le passage d'une pièce (`source_in_rc`) finit par la phrase du règlement qui veut signée toute sa liste, quand il y en a une :
// « Imprimé DC1 (« les pièces énumérées à l'article 5, datées et signées », signature : oui) » (services/checklist_builder.py).
const DEMANDE = / \(« (.*) », signature : oui\)$/

/** Le passage seul, tel que le dossier l'écrit. */
export const passageLu = (passage: string | null | undefined): string => espacesFr((passage ?? '').replace(DEMANDE, ''))

/** La phrase qui veut signées toutes les pièces de la liste, ou null. */
export function demandeDeSignature(passage: string | null | undefined): string | null {
  const phrase = passage?.match(DEMANDE)?.[1]
  return phrase ? espacesFr(phrase) : null
}
