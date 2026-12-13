import axios from 'axios'
import { messageErreur } from '@/lib/erreurs'
import { doitConfirmer, type Estimation } from '@/lib/coutAnalyse'

/**
 * Le geste « annoncer le coût, le faire confirmer, puis lancer » (1a-3), sans écran : le même pour l'écran Lots, la carte « un
 * seul lot » du dépôt et la relance de l'analyse. Les deux appels serveur sont des « ports » : le test les remplace.
 *
 * Règle : l'estimation vient AVANT le lancement ; le lancement envoie toujours le chiffre annoncé (`cout_confirme`) ; au-delà
 * d'une analyse, rien ne part sans que l'utilisateur ait confirmé ce chiffre ; si le serveur le refuse (412 : le dossier a
 * changé), on réestime et on redemande, jamais de relance automatique.
 */
export interface PortsLancement {
  estimer: () => Promise<Estimation>
  lancer: (coutConfirme: number) => Promise<unknown>
}

export type IssueLancement =
  | { issue: 'lance' }
  | { issue: 'plafond' }
  /** À confirmer : le chiffre à annoncer, et la phrase du serveur quand c'est un 412 qui rouvre la fenêtre. */
  | { issue: 'confirmer'; devis: Estimation; phraseServeur: string | null }

export const estPreconditionRefusee = (err: unknown): boolean => axios.isAxiosError(err) && err.response?.status === 412

/**
 * `confirme` : le chiffre que l'utilisateur vient de confirmer (null au premier passage). Les autres erreurs (402, 409, 5xx…)
 * remontent telles quelles : l'appelant les traite comme avant.
 */
export async function lancerAvecDevis(ports: PortsLancement, confirme: number | null): Promise<IssueLancement> {
  let cout = confirme
  if (cout === null) {
    const devis = await ports.estimer()
    if (devis.depasse_plafond_dur) return { issue: 'plafond' }
    if (doitConfirmer(devis)) return { issue: 'confirmer', devis, phraseServeur: null }
    cout = devis.unites
  }
  try {
    await ports.lancer(cout)
    return { issue: 'lance' }
  } catch (err) {
    if (!estPreconditionRefusee(err)) throw err
    const phraseServeur = await messageErreur(err, '')
    const devis = await ports.estimer()
    if (devis.depasse_plafond_dur) return { issue: 'plafond' }
    return { issue: 'confirmer', devis, phraseServeur: phraseServeur || null }
  }
}
