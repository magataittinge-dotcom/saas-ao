import type { TableauDePrix } from '@/types'
import { espacesFr } from '@/lib/espacesFr'

/** La forme n'est dite vérifiée que si des lignes à chiffrer ont été reconnues : dans un PDF, rien n'est compté. */
export const formeVerifiee = (t?: TableauDePrix | null): boolean => !!t && t.valid && t.nb_lignes > 0

const euros = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR' })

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
      {constats.length > 0 && <ul className="space-y-0.5 break-words">{constats.map((c, i) => <li key={i}>{c}</li>)}</ul>}
    </div>
  )
}
