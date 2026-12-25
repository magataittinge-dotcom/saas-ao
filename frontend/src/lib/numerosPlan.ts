// Les numéros que le mémoire portera, à l'écran du plan : les mêmes que dans le Word (backend/services/structure_memoire.py,
// `numeroter`). Les deux lisent les mêmes exemples, backend/tests/fixtures/numeros_du_plan.json.
import { enChapitres, parGroupe, partieQuiOuvre, type PartiePlan, type VuePlan } from '@/lib/planMemoire'

const CHIFFRES = Array.from({ length: 99 }, (_, i) => String(i + 1))
const ROMAINS = ['', 'X', 'XX', 'XXX'].flatMap((d) => ['', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX'].map((u) => d + u)).slice(1)
const LETTRES = Array.from({ length: 26 }, (_, i) => String.fromCharCode(65 + i))
const enPetit = (liste: string[]) => liste.map((x) => x.toLowerCase())
const ECRITURES = [CHIFFRES, ROMAINS, enPetit(ROMAINS), LETTRES, enPetit(LETTRES)]

/**
 * Les numéros d'une suite de titres. `reperes` : ceux de l'acheteur, vides pour un titre qu'il n'a pas numéroté. Les siens sont gardés,
 * dans son écriture (« 2 », « II », « B »), tant qu'ils se suivent ; si l'entreprise a changé l'ordre, tout est renuméroté.
 */
function suite(reperes: readonly string[]): string[] {
  const ecriture = ECRITURES.find((e) => reperes.every((r) => !r || e.includes(r))) ?? CHIFFRES
  const rangs = reperes.map((r) => ecriture.indexOf(r) + 1)
  const connus = rangs.filter((r) => r > 0)
  const enOrdre = connus.every((r, i) => i === 0 || r >= connus[i - 1])
  let dernier = 0
  return rangs.map((rang) => {
    dernier = Math.max(enOrdre ? rang : 0, dernier + 1)
    return ecriture[dernier - 1] ?? String(dernier)
  })
}

/** « 2.1 » : ['2', '1'] ; « 2 » : ['', '2']. */
function enDeux(numero: string): [string, string] {
  const point = numero.lastIndexOf('.')
  return [numero.slice(0, Math.max(point, 0)), numero.slice(point + 1)]
}

/** Les numéros que l'acheteur donne à ses rubriques, par identifiant. */
export function numerosDeLAcheteur(parties: readonly PartiePlan[], chapitres: VuePlan['chapitres']): Map<string, string> {
  const demandes = [...chapitres.flatMap((c) => c.demande ?? []), ...parties.flatMap((p) => p.attendues)]
  return new Map(demandes.map((d) => [d.id, d.numero]))
}

/**
 * Le numéro de chaque partie gardée, par clé : « 2.1 » dans un chapitre (vide pour celle qui l'ouvre), « 3 » dans la partie A, B ou C.
 * Et celui de chaque chapitre, par identifiant.
 */
export function numerosDuPlan(parties: readonly PartiePlan[], deLAcheteur: ReadonlyMap<string, string>): { chapitres: Map<string, string>; parties: Map<string, string> } {
  const groupes = parGroupe(parties.filter((p) => !p.retiree))
  if (!enChapitres(parties)) {
    return { chapitres: new Map(), parties: new Map(groupes.flatMap((g) => g.parties.map((p, i) => [p.cle, String(i + 1)]))) }
  }
  const siens = groupes.map((g) => deLAcheteur.get(g.id) ?? '')
  const rangs = suite(siens.map((n) => enDeux(n)[1]))
  const numeros = new Map<string, string>()
  groupes.forEach((g, i) => {
    const ouvre = partieQuiOuvre(g.parties, g.id)
    const numerotees = g.parties.filter((p) => p.cle !== ouvre)
    const reperes = numerotees.map((p) => {
      const [parent, dernier] = enDeux(deLAcheteur.get(p.attendue ?? '') ?? '')
      return siens[i] && parent === siens[i] ? dernier : ''        // venue d'un autre chapitre, elle prend la suite de celui-ci
    })
    if (ouvre) numeros.set(ouvre, '')
    suite(reperes).forEach((n, k) => numeros.set(numerotees[k].cle, `${rangs[i]}.${n}`))
  })
  return { chapitres: new Map(groupes.map((g, i) => [g.id, rangs[i]])), parties: numeros }
}
