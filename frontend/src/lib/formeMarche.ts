import { espacesFr } from '@/lib/espacesFr'
import type { ChecklistItem, CritereJugement, SourceFait } from '@/types'

/** La forme du marché lue dans le règlement ou le CCAP (`services/forme_marche.py`), au maximum du lot ouvert. */
export interface FormeMarche {
  forme: 'bons_de_commande' | 'marches_subsequents' | 'tranches'
  duree?: string | null
  reconductible?: boolean
  reconductions?: number | null
  duree_totale?: string | null
  sans_minimum?: boolean
  /** L’accord-cadre retient plusieurs entreprises ; leur nombre au plus, quand le dossier le chiffre. */
  plusieurs?: boolean
  /** Ce que le bordereau ne chiffre pas passe par un marché subséquent, sur devis. */
  hors_bordereau?: boolean
  titulaires?: number | null
  /** « 500 € » : ce que coûte une consultation laissée sans réponse, dans un accord-cadre à marchés subséquents. */
  penalite_sans_reponse?: string | null
  minimum?: string | null
  maximum?: string | null
  maximum_du_lot?: boolean
  /** Les montants viennent de l’acte d’engagement, la source donne la durée. */
  montants_acte?: boolean
  /** Le rabais que l’acheteur impose selon le montant de la commande, et la pièce qui l’écrit. */
  rabais?: readonly { de: string; a: string | null; taux: string }[]
  rabais_piece?: string | null
  /** Combien de tranches optionnelles. */
  optionnelles?: number | null
}
export interface ChampFormeMarche { value: FormeMarche | null; source: SourceFait | null }

/** Un accord-cadre : chaque commande a son délai, le contrat n'a ni chantier unique ni planning d'ensemble. */
export function parCommandes(champ: ChampFormeMarche | null | undefined): boolean {
  return champ?.value?.forme === 'bons_de_commande' || champ?.value?.forme === 'marches_subsequents'
}

/** Même un accord-cadre demande parfois un planning : sa pièce est dans la liste, ou il est noté. */
export function planningDemande(pieces: readonly ChecklistItem[] | undefined, criteres: readonly CritereJugement[]): boolean {
  return !!pieces?.some((p) => p.document_type_required === 'planning')
    || criteres.some((c) => [c, ...(c.sous_criteres ?? [])].some((s) => /planning|calendrier/i.test(s.nom)))
}

/** Les délais de commande que le règlement note (« Délai pour la remise du chiffrage »…), dans ses mots : l’entreprise seule peut les donner. */
export function delaisNotes(criteres: readonly CritereJugement[]): string {
  const noms = criteres.flatMap((c) => c.sous_criteres ?? []).map((s) => s.nom.trim()).filter((nom) => /^d[ée]lais?\b/i.test(nom))
  return espacesFr(noms.map((nom) => nom.charAt(0).toLowerCase() + nom.slice(1)).join('\u00a0; '))
}

const NOMS = { bons_de_commande: 'Accord-cadre à bons de commande', marches_subsequents: 'Accord-cadre à marchés subséquents' }

/** « 1 an, reconductible 3 fois (4 ans au plus) » */
function duree(f: FormeMarche): string {
  if (!f.duree) return ''
  const fois = f.reconductible ? `, reconductible${f.reconductions ? ` ${f.reconductions} fois` : ''}` : ''
  return `${f.duree}${fois}${f.reconductible && f.duree_totale ? ` (${f.duree_totale} au plus)` : ''}`
}

const PIECES = { rc: 'règlement', ccap: 'cahier des clauses administratives', acte_engagement_template: 'acte d’engagement' } as Record<string, string>

/** « Rabais imposé selon le montant de la commande : 5 % de 50 000,01 € à 100 000 € HT (acte d’engagement). » */
function rabais(f: FormeMarche): string {
  if (!f.rabais?.length) return ''
  const taux = f.rabais.map((r) => (r.a ? `${r.taux} de ${r.de} à ${r.a}` : `${r.taux} au-delà de ${r.de}`)).join(', ')
  const piece = PIECES[f.rabais_piece ?? '']
  return ` Rabais imposé selon le montant de la commande\u00a0: ${taux}${piece ? ` (${piece})` : ''}.`
}

/** Ce que l'écran en dit ; rien pour un marché ordinaire. Des faits du contrat, aucun avis sur eux. */
export function formeMarche(champ: ChampFormeMarche | null | undefined): { valeur: string; precision: string; source: SourceFait | null } | null {
  const f = champ?.value
  if (!f) return null
  if (f.forme === 'tranches') {
    const n = f.optionnelles
    return {
      valeur: n ? `Une tranche ferme et ${n} ${n > 1 ? 'tranches optionnelles' : 'tranche optionnelle'}` : 'Une tranche ferme et des tranches optionnelles',
      precision: 'L’acheteur commande la tranche ferme, puis décide de lancer ou non les autres.', source: champ.source,
    }
  }
  if (!NOMS[f.forme]) return null
  const montants = [
    f.minimum ? `minimum de ${f.minimum}` : null,
    f.maximum ? `maximum de ${f.maximum}${f.maximum_du_lot ? ' pour ce lot' : ''}` : null,
  ].filter(Boolean).join(', ')
  const retenues = f.plusieurs ? `L’acheteur retient ${f.titulaires ? `${f.titulaires} entreprises au plus` : 'plusieurs entreprises'}. ` : ''
  const commandes = retenues + (f.forme === 'bons_de_commande'
    ? `Les travaux ${f.hors_bordereau ? 'du bordereau ' : ''}se commandent un par un${retenues ? ', à l’une ou à l’autre' : ''}${f.hors_bordereau ? ', les autres après un devis' : ''}`
    : `Chaque besoin donne lieu à un contrat de plus, ${retenues ? 'en général après une nouvelle mise en concurrence entre elles' : 'parfois après une nouvelle mise en concurrence'}`)
  const sansReponse = f.penalite_sans_reponse ? ` Ne pas répondre à l’une de ces consultations, sans le justifier, coûte ${f.penalite_sans_reponse}.` : ''
  const suite = f.montants_acte ? ' Montants écrits dans l’acte d’engagement.' : ''
  return {
    valeur: espacesFr([NOMS[f.forme], duree(f)].filter(Boolean).join(' : ') + (montants ? `, ${montants}` : '')),
    precision: (f.sans_minimum ? `${commandes}\u00a0: aucun montant n’est garanti.` : `${commandes}.`) + espacesFr(sansReponse) + suite + espacesFr(rabais(f)), source: champ.source,
  }
}
