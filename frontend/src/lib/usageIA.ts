import type { SourceFait } from '@/types'

/** Ce que le dossier dit de l'IA dans l'offre (`services/usage_ia.py`) : une offre rédigée sans, un usage à déclarer, une phrase qui s'adresse aux outils, ou un simple rappel. */
export type UsageIA = 'sans_ia' | 'a_declarer' | 'adressee_a_l_ia' | 'citee'
export interface ChampUsageIA { value: UsageIA | null; source: SourceFait | null }

const DIT: Record<UsageIA, { valeur: string; precision: string }> = {
  sans_ia: {
    valeur: 'L’acheteur demande une offre rédigée sans IA.',
    precision: 'Le mémoire de Synorix est rédigé avec une IA\u00a0: lisez cette clause avant de le lancer.',
  },
  a_declarer: {
    valeur: 'L’acheteur demande de déclarer l’usage d’une IA dans l’offre.',
    precision: 'Le mémoire de Synorix est rédigé avec une IA\u00a0: indiquez-le comme il le demande.',
  },
  adressee_a_l_ia: {
    valeur: 'Une phrase du dossier s’adresse aux outils d’IA.',
    precision: 'Synorix n’en tient pas compte. Elle sert parfois à repérer les mémoires que personne n’a relus.',
  },
  citee: { valeur: 'Le dossier parle de l’usage de l’IA.', precision: 'Lisez ce passage avant de vous engager.' },
}

/** Ce que l'écran en dit ; rien si le dossier n'en parle pas (ou dit ce que cette version de l'écran ne connaît pas). */
export function usageIA(champ: ChampUsageIA | null | undefined): { valeur: string; precision: string; source: SourceFait | null } | null {
  const dit = champ?.value && DIT[champ.value]
  return dit ? { ...dit, source: champ.source } : null
}

/** Avant de rédiger, seulement ce qui engage l'entreprise : une offre sans IA, ou un usage à déclarer. */
export function avertirAvantRedaction(champ: ChampUsageIA | null | undefined): ReturnType<typeof usageIA> {
  return champ?.value === 'sans_ia' || champ?.value === 'a_declarer' ? usageIA(champ) : null
}
