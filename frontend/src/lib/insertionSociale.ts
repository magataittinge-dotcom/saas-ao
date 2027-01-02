import type { SourceFait } from '@/types'

/** Les heures que le marché réserve à des personnes en insertion (`services/insertion_sociale.py`), pour le lot ouvert ; un objet vide : il en
 *  impose sans dire combien ; `cite` faux : il les fixe lot par lot, sans nommer celui-ci ; `stage` : ce sont celles d'un stagiaire à accueillir ;
 *  `plancher` : l'acheteur en fixera le nombre, jamais moins que celles-là. */
export interface HeuresInsertion { heures?: number; part?: string; cite?: boolean; stage?: number; plancher?: boolean }
export interface ChampInsertion { value: HeuresInsertion | null; source: SourceFait | null }

const COMMENT = 'En général par une embauche, de l’intérim d’insertion ou de la sous-traitance.'

/** Ce que l'écran en dit : un fait du contrat, jamais son coût. */
export function heuresInsertion(champ: ChampInsertion | null | undefined): { valeur: string; precision?: string; source: SourceFait | null } | null {
  const v = champ?.value
  if (!v) return null
  if (v.cite === false) return { valeur: 'Des heures d’insertion sont fixées lot par lot\u00a0; le vôtre n’est pas dans la liste.', source: champ.source }
  if (v.stage) return { valeur: `Un stagiaire en parcours d’insertion est à accueillir pendant ${v.stage.toLocaleString('fr-FR')}\u00a0heures.`, source: champ.source }
  if (v.heures && v.plancher) return { valeur: `Des heures de travail sont à confier à des personnes en insertion. L’acheteur en fixe le nombre\u00a0: ${v.heures.toLocaleString('fr-FR')}\u00a0au moins.`, precision: COMMENT, source: champ.source }
  const combien = v.heures ? `${v.heures.toLocaleString('fr-FR')}\u00a0heures de travail` : v.part ? `${v.part}\u00a0% des heures de travail` : null
  return {
    valeur: combien ? `${combien} à confier à des personnes en insertion.` : 'Des heures de travail sont à confier à des personnes en insertion. Leur nombre reste à vérifier dans le dossier.',
    precision: COMMENT, source: champ.source,
  }
}
