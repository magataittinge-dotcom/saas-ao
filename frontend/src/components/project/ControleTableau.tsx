import type { ChecklistItem, MontantOffre, TableauDePrix } from '@/types'
import { espacesFr } from '@/lib/espacesFr'

/** La forme n'est dite vérifiée que si des lignes à chiffrer ont été reconnues : dans un PDF, rien n'est compté. */
export const formeVerifiee = (t?: TableauDePrix | null): boolean => !!t && t.valid && t.nb_lignes > 0

const euros = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR' })

/** L'acte d'engagement déposé porte-t-il le total du tableau de prix ? Un fait de forme : l'acheteur lit les deux. */
export function phraseMontant({ total_ht, tableaux, ecrit }: MontantOffre): string {
  const total = `${tableaux.length > 1 ? 'Total des tableaux de prix' : 'Total du tableau de prix'}\u00a0: ${euros.format(total_ht)} HT`
  return ecrit ? `${total}, bien écrit dans ce formulaire.` : `${total}. Ce montant n’a pas été retrouvé dans ce formulaire\u00a0: vérifiez que les deux se répondent.`
}

/** Un montant écrit en toutes lettres, sans son égal en chiffres. */
export const phraseLettres = (montant: number): string =>
  `En toutes lettres, ce formulaire dit ${euros.format(montant)}. Aucun montant en chiffres n’y est égal\u00a0: vérifiez que les deux se répondent.`

/** Ce qui reste à relire dans un acte d'engagement déposé ; rien quand ses montants se répondent. */
export const ecartsDeMontant = (item: Pick<ChecklistItem, 'montant_offre' | 'montants_en_lettres' | 'status'>): string[] => item.status === 'non_applicable' ? [] : [
  ...(item.montant_offre && !item.montant_offre.ecrit ? [phraseMontant(item.montant_offre)] : []),
  ...(item.montants_en_lettres ?? []).map(phraseLettres),
]

/** « Onglet « Lot 3 » : 3 lignes sans prix », « Onglet « Lot 3 » : … » : le nom de l'onglet une fois, ses remarques dessous. */
export function parOnglet(constats: readonly string[]): { onglet: string; dits: string[] }[] {
  const groupes: { onglet: string; dits: string[] }[] = []
  for (const constat of constats) {
    const [, onglet = '', dit = constat] = /^((?:Onglet )?«[^»]+»)\s:\s([\s\S]+)$/.exec(constat) ?? []
    const dernier = groupes[groupes.length - 1]
    if (onglet && dernier?.onglet === onglet) dernier.dits.push(dit)
    else groupes.push({ onglet, dits: [dit] })
  }
  return groupes
}

/**
 * Ce que le contrôle de forme a lu dans un tableau de prix rempli, écrit une fois pour les étapes Pièces et Déposer : ses lignes et
 * son total, ce qui est à relire, ce qui n'a pas été vérifié. Des faits, jamais un avis sur un prix.
 */
export default function ControleTableau({ tableau: t }: { tableau: TableauDePrix }) {
  const constats = [...t.warnings, ...t.notes].map(espacesFr)
  return (
    <div data-controle-tableau="" className="mt-0.5 space-y-0.5 text-sm text-fg-2">
      {/* A11 : une ligne restée vide se dit « à remplir », à l'encre ambre : une friction, avec son geste */}
      {t.nb_lignes > 0 && (
        <p className="chiffres">
          {t.nb_lignes} {t.nb_lignes > 1 ? 'lignes' : 'ligne'} à chiffrer · {t.nb_lignes_remplies} {t.nb_lignes_remplies > 1 ? 'remplies' : 'remplie'}
          {t.nb_lignes_vides > 0 && <> · <span className="font-medium text-ambre-ink">{t.nb_lignes_vides} à remplir</span></>}
          {t.total_ht !== null && <> · total HT lu&nbsp;: <span className="font-medium text-fg">{euros.format(t.total_ht)}</span></>}
        </p>
      )}
      {constats.length > 0 && (
        <ul className="space-y-0.5 break-words">
          {parOnglet(constats).map(({ onglet, dits }, i) => (
            <li key={i}>
              {onglet && <>{onglet}&nbsp;: </>}
              {dits.length === 1 ? dits[0] : <ul className="mt-0.5 space-y-0.5 pl-4">{dits.map((dit, k) => <li key={k}>{dit}</li>)}</ul>}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
