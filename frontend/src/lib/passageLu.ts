import { espacesFr } from '@/lib/espacesFr'

// Le passage d'une pièce (`source_in_rc`) finit par la phrase du règlement qui veut signée toute sa liste, quand il y en a une :
// « Imprimé DC1 (« les pièces énumérées à l'article 5, datées et signées », signature : oui) » (services/checklist_builder.py).
const DEMANDE = / \(« (.*) », signature : oui\)$/

// Ou par ce que répond la colonne « Signature » du règlement : « oui » se montre, c'est elle qui la demande ; « non » n'apprend rien.
const COLONNE = / \(signature : (oui|non)\)$/

/** Le passage seul, tel que le dossier l'écrit. */
export const passageLu = (passage: string | null | undefined): string =>
  espacesFr((passage ?? '').replace(DEMANDE, '').replace(COLONNE, (_, dit) => (dit === 'oui' ? ' (colonne «\u00a0Signature\u00a0»\u00a0: oui)' : '')))

/** La phrase qui veut signées toutes les pièces de la liste, ou null. */
export function demandeDeSignature(passage: string | null | undefined): string | null {
  const phrase = passage?.match(DEMANDE)?.[1]
  return phrase ? espacesFr(phrase) : null
}

/** Celle que plusieurs pièces de l'écran portent : elle se dit une fois, au-dessus d'elles. */
export function demandeCommune(pieces: readonly { source_in_rc?: string | null }[]): string | null {
  const dites = pieces.map((p) => demandeDeSignature(p.source_in_rc)).filter(Boolean)
  return dites.find((d, i) => dites.indexOf(d) !== i) ?? null
}
