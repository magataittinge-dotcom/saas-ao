import assert from 'node:assert/strict'
import { test } from 'node:test'
import { delaisNotes, formeMarche, planningDemande, type FormeMarche } from '@/lib/formeMarche'
import { pointsAVerifier } from '@/lib/resumeAO'
import type { ChecklistItem, CritereJugement } from '@/types'

const source = { document: 'RC.pdf', page: 5, excerpt: 'Un accord-cadre conclu pour une période d’un an' }
const dite = (value: FormeMarche) => formeMarche({ value, source })

test('un accord-cadre dit sa durée, ses reconductions, le maximum du lot et ce qui n’est pas garanti', () => {
  assert.deepEqual(dite({
    forme: 'bons_de_commande', duree: '1 an', reconductible: true, reconductions: 3, duree_totale: '4 ans', sans_minimum: true, minimum: null,
    maximum: '200 000 € HT', maximum_du_lot: true,
  }), {
    valeur: 'Accord-cadre à bons de commande\u00a0: 1 an, reconductible 3 fois (4 ans au plus), maximum de 200 000\u00a0€ HT pour ce lot',
    precision: 'Les travaux se commandent un par un\u00a0: aucun montant n’est garanti.', source,
  })
})

test('ce que le dossier ne dit pas ne s’affiche pas', () => {
  assert.equal(dite({ forme: 'bons_de_commande' })?.valeur, 'Accord-cadre à bons de commande')
  assert.equal(dite({ forme: 'bons_de_commande' })?.precision, 'Les travaux se commandent un par un.')
  assert.equal(dite({ forme: 'bons_de_commande', duree: '12 mois', reconductible: true, reconductions: null })?.valeur,
    'Accord-cadre à bons de commande\u00a0: 12 mois, reconductible')
  assert.equal(dite({ forme: 'bons_de_commande', duree: '48 mois', reconductible: false, duree_totale: null, minimum: '20 000 € HT' })?.valeur,
    'Accord-cadre à bons de commande\u00a0: 48 mois, minimum de 20 000\u00a0€ HT')
  const acte = dite({ forme: 'bons_de_commande', duree: '4 ans', sans_minimum: false, minimum: '1 000 € HT', maximum: '70 000 € HT', maximum_du_lot: true, montants_acte: true })
  assert.equal(acte?.valeur, 'Accord-cadre à bons de commande\u00a0: 4 ans, minimum de 1 000\u00a0€ HT, maximum de 70 000\u00a0€ HT pour ce lot')
  assert.equal(acte?.precision, 'Les travaux se commandent un par un. Montants écrits dans l’acte d’engagement.')
  assert.equal(dite({ forme: 'tranches', optionnelles: 3 })?.valeur, 'Une tranche ferme et 3 tranches optionnelles')
  assert.equal(dite({ forme: 'tranches', optionnelles: 1 })?.valeur, 'Une tranche ferme et 1 tranche optionnelle')
  assert.equal(formeMarche({ value: null, source: null }), null)
  assert.equal(formeMarche(undefined), null)
  assert.equal(formeMarche({ value: { forme: 'inconnue' } as unknown as FormeMarche, source }), null)
})

test('le rabais imposé selon le montant de la commande se dit, avec la pièce qui l’écrit', () => {
  const rabais = [{ de: '50 000,01 €', a: '100 000 € HT', taux: '5 %' }, { de: '100 000 € HT', a: null, taux: '10 %' }]
  const n = '\u00a0'
  assert.equal(dite({ forme: 'bons_de_commande', rabais, rabais_piece: 'acte_engagement_template' })?.precision,
    `Les travaux se commandent un par un. Rabais imposé selon le montant de la commande${n}: 5${n}% de 50 000,01${n}€ à 100 000${n}€ HT, 10${n}% au-delà de 100 000${n}€ HT (acte d’engagement).`)
  assert.equal(dite({ forme: 'bons_de_commande', rabais: [], rabais_piece: null })?.precision, 'Les travaux se commandent un par un.')
})

test('un accord-cadre à plusieurs entreprises le dit, avec leur nombre quand il est écrit', () => {
  assert.equal(dite({ forme: 'marches_subsequents', plusieurs: true, titulaires: 3, sans_minimum: true })?.precision,
    'L’acheteur retient 3 entreprises au plus. Chaque besoin donne lieu à un contrat de plus, en général après une nouvelle mise en concurrence entre elles\u00a0: aucun montant n’est garanti.')
  assert.equal(dite({ forme: 'bons_de_commande', plusieurs: true, titulaires: null })?.precision,
    'L’acheteur retient plusieurs entreprises. Les travaux se commandent un par un, à l’une ou à l’autre.')
  assert.equal(dite({ forme: 'marches_subsequents' })?.precision, 'Chaque besoin donne lieu à un contrat de plus, parfois après une nouvelle mise en concurrence.')
})

test('un planning est demandé quand sa pièce est dans la liste, ou quand le règlement le note', () => {
  const piece = (type: string) => [{ document_type_required: type }] as unknown as ChecklistItem[]
  const critere = (nom: string, ...sous: string[]) => [{ nom, poids: 50, sous_criteres: sous.map((s) => ({ nom: s, poids: 10 })) }] as CritereJugement[]
  assert.equal(planningDemande(piece('planning'), []), true)
  assert.equal(planningDemande(undefined, critere('Valeur technique', 'Fiches techniques', 'Cohérence du planning')), true)
  assert.equal(planningDemande([], critere('Calendrier d’exécution')), true)
  assert.equal(planningDemande(piece('dc1_template'), critere('Délai d’une commande')), false)
})

test('les délais que le règlement note, dans ses mots, et rien d’autre', () => {
  const criteres = [{ nom: 'Délais', poids: 15, sous_criteres: [{ nom: 'Délai pour la remise du chiffrage', poids: null }, { nom: 'Délais d’intervention urgente', poids: null }] },
    { nom: 'Valeur technique', poids: 50, sous_criteres: [{ nom: 'Planning et respect des délais', poids: 10 }] }] as CritereJugement[]
  assert.equal(delaisNotes(criteres), 'délai pour la remise du chiffrage\u00a0; délais d’intervention urgente')
  assert.equal(delaisNotes(criteres.slice(1)), '')
})

test('la forme du marché est dans « À vérifier avant de vous engager », avec son passage', () => {
  const points = pointsAVerifier({ forme_marche: { value: { forme: 'tranches', optionnelles: 2 }, source } } as Parameters<typeof pointsAVerifier>[0], null, [])
  assert.deepEqual(points.map((p) => [p.id, p.libelle, p.source]), [['forme', 'Forme du marché', source]])
})

test('un accord-cadre à marchés subséquents dit ce que coûte une consultation sans réponse', () => {
  const dit = formeMarche({ value: { forme: 'marches_subsequents', duree: '36 mois', plusieurs: true, titulaires: 4, sans_minimum: true, penalite_sans_reponse: '500 €' }, source })
  assert.equal(dit?.valeur, 'Accord-cadre à marchés subséquents\u00a0: 36 mois')
  assert.match(dit?.precision ?? '', /aucun montant n’est garanti\. Ne pas répondre à l’une de ces consultations, sans le justifier, coûte 500\u00a0€\.$/)
})

test('ce que le bordereau ne chiffre pas passe par un devis', () => {
  const dit = formeMarche({ value: { forme: 'bons_de_commande', duree: '12 mois', hors_bordereau: true }, source })
  assert.equal(dit?.precision, 'Les travaux du bordereau se commandent un par un, les autres après un devis.')
})
