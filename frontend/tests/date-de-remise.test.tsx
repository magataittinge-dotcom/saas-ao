// La date de remise se corrige : l'acheteur la reporte, ou le règlement ne la donne pas. La
// saisie, la pastille et son crayon, le fait « Remise des offres ». Joué dans un navigateur : e2e/parcours.mjs et parcours-2.mjs.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { FormulaireRemise } from '@/components/common/DateDeRemise'
import { CarteAO30sVue } from '@/components/project/CarteAO30s'
import { RemiseAO } from '@/components/project/RemiseAO'
import { heureDepuisSaisie } from '@/components/ui/champ'
import { construireCarteAO, type EntreeCarte } from '@/lib/carteAO'
import { lireSaisieRemise, peutReporter, saisieDepuisRemise } from '@/lib/dateDeRemise'
import type { Project } from '@/types'

const ao = (p: Partial<Project>): Project => ({
  id: 'a', organization_id: 'o', name: 'École Jules-Ferry', status: 'analyzed', current_step: 3, created_at: '2026-10-01T00:00:00', updated_at: '2026-10-01T00:00:00', ...p,
} as Project)
const rendre = (e: React.ReactElement) => renderToStaticMarkup(<QueryClientProvider client={new QueryClient()}>{e}</QueryClientProvider>)
const texte = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
const paris = (jour: string, heure: string) => new Date(`${jour}T${heure}:00+01:00`)

test('l\'heure limite : avec ou sans « h », sans deux-points', () => {
  for (const [saisie, lue] of [['14h00', '14h00'], ['14 h 30', '14h30'], ['14:30', '14h30'], ['14H', '14h00'], ['14', '14h00'], ['1430', '14h30'], ['930', '9h30'], [' 9h05 ', '9h05'], ['0h00', '0h00']]) {
    assert.equal(heureDepuisSaisie(saisie), lue, saisie)
  }
  for (const saisie of ['', '24h00', '12h60', '14h3', 'midi', '12345', '-2h']) assert.equal(heureDepuisSaisie(saisie), null, saisie)
})

test('« Enregistrer » : la remise, ou l\'erreur sous le bon champ', () => {
  const lire = (date: string, heure: string) => lireSaisieRemise({ date, heure }, paris('2026-03-10', '15:00'))
  assert.deepEqual(lire('03/04/2026', '1630'), { remise: { date: '2026-04-03', heure: '16h30' } })
  assert.deepEqual(lire('03/04/2026', ' '), { remise: { date: '2026-04-03', heure: null } }, 'sans heure : la fin du jour')
  assert.deepEqual(lire('10/03/2026', '15h30'), { remise: { date: '2026-03-10', heure: '15h30' } }, 'aujourd\'hui, plus tard')
  assert.deepEqual(lire('', ''), { erreurs: { date: 'Écrivez la date comme 12/03/2027.' } })
  assert.deepEqual(lire('31/02/2027', 'midi'), { erreurs: { date: 'Écrivez la date comme 12/03/2027.', heure: 'Écrivez l’heure comme 12h00.' } })
  assert.deepEqual(lire('03/04/2026', 'midi'), { erreurs: { heure: 'Écrivez l’heure comme 12h00.' } })
  assert.deepEqual(lire('03/04/2025', '12h00'), { erreurs: { date: 'Cette date est déjà passée.' } })
  assert.deepEqual(lire('10/03/2026', '12h00'), { erreurs: { heure: 'Cette heure est déjà passée.' } })
})

test('« L\'acheteur a reporté la date » : pour un AO encore ouvert, dont on connaît la date', () => {
  const echeance = { date: '2020-03-20', heure: '12h00' }
  for (const status of ['brouillon', 'en_cours', 'analyzed'] as const) assert.equal(peutReporter(ao({ status, echeance })), true, status)
  for (const status of ['soumis', 'gagné', 'perdu', 'sans_suite'] as const) assert.equal(peutReporter(ao({ status, echeance })), false, status)
  assert.equal(peutReporter(ao({ echeance: null })), false)
})

test('la ligne de l\'AO : la pastille et son crayon ; un dossier lu sans date demande la sienne ; une remise passée est au bandeau', () => {
  const CRAYON = 'aria-label="Modifier la date de remise"'
  const enCours = rendre(<RemiseAO projet={ao({ echeance: { date: '2090-03-20', heure: '12h00' } })} />)
  assert.ok(enCours.includes(CRAYON) && /^Remise dans \d+ jours · lun\. 20 mars, 12 h$/.test(texte(enCours)), enCours)
  const depose = rendre(<RemiseAO projet={ao({ status: 'soumis', echeance: { date: '2090-03-20', heure: null } })} />)
  assert.ok(depose.includes('20') && !depose.includes(CRAYON), 'déposé : la date se lit, elle ne se change plus')
  assert.equal(rendre(<RemiseAO projet={ao({ echeance: { date: '2020-03-20', heure: '12h00' } })} />), '')
  assert.equal(texte(rendre(<RemiseAO projet={ao({ dossier_lu: true, echeance: null })} />)), 'Indiquer la date de remise')
  assert.equal(rendre(<RemiseAO projet={ao({ status: 'brouillon', current_step: 1, echeance: null })} />), '', 'pas encore lu : l\'analyse la donnera')
  assert.equal(rendre(<RemiseAO projet={ao({ status: 'sans_suite', current_step: 5, dossier_lu: true, echeance: null })} />), '')
})

test('le formulaire : la date suivie, et celle du règlement quand c\'en est une autre', () => {
  const envoi = { isPending: false, mutate: () => {} } as unknown as React.ComponentProps<typeof FormulaireRemise>['envoi']
  const depart = saisieDepuisRemise({ date: '2026-04-03', heure: '16h30' })
  const html = rendre(<FormulaireRemise id="f" libelle="Date de remise" depart={depart} projet={{ echeance_dossier: { date: '2026-03-20', heure: '12h00' } }} envoi={envoi} onFait={() => {}} />)
  assert.match(html, /<form id="f"/)
  assert.deepEqual([...html.matchAll(/value="([^"]*)"/g)].map((m) => m[1]), ['03/04/2026', '16h30'])
  assert.match(texte(html), /Date de remise Heure \(facultatif\) Le règlement indique le vendredi 20 mars 2026, 12 h\. Reprendre cette date/)
  const additifs = { date_limite_reponse: { source: { document: 'Additif n°1.pdf', page: null, excerpt: 'reportée au 20 mars' }, avant: '2026-03-13' } }
  assert.match(texte(rendre(<FormulaireRemise id="f" libelle="Date de remise" depart={depart} projet={{ echeance_dossier: { date: '2026-03-20', heure: null }, infos_marche: { additifs } }} envoi={envoi} onFait={() => {}} />)),
    /« Additif n°1\.pdf » indique le vendredi 20 mars 2026\. Reprendre cette date/)
  assert.doesNotMatch(rendre(<FormulaireRemise id="f" libelle="Date de remise" depart={depart} projet={{ echeance_dossier: null }} envoi={envoi} onFait={() => {}} />), /règlement|Reprendre/)
})

const REGLEMENT = { value: { date: '2026-03-20', heure: '12h00' }, source: { document: 'RC', page: 4, excerpt: 'au plus tard le 20 mars 2026 à 12h00' } }
const remise = (projet: EntreeCarte['projet'], champs: EntreeCarte['champs'] = { date_limite_remise: REGLEMENT }) =>
  construireCarteAO({ projet, champs, maintenant: paris('2026-03-10', '09:00'), pieces: [{ status: 'present', jointe: true, valable_jusqu_au: '2026-03-25' }] })

test('« Remise des offres » : la date corrigée, avec celle du règlement dessous et sa source', () => {
  const faits = remise({ deadline: '2026-04-03', echeance: { date: '2026-04-03', heure: '16h30' }, echeance_dossier: REGLEMENT.value })
  const [fait, pieces] = ['remise', 'pieces'].map((id) => faits.find((f) => f.id === id))
  assert.deepEqual([fait?.valeur, fait?.reste, fait?.note], ['vendredi 3 avril 2026 · 16h30', 'dans 24 jours', 'Le règlement indique le vendredi 20 mars 2026, 12h00.'])
  assert.deepEqual(fait?.source, REGLEMENT.source)
  assert.equal(pieces?.valeur, '1 à renouveler', 'une pièce valable jusqu\'au 25 mars ne couvre plus la remise')
  assert.match(texte(renderToStaticMarkup(<CarteAO30sVue faits={faits} onOpenSource={() => {}} />)),
    /vendredi 3 avril 2026 · 16 h 30 dans 24 jours Le règlement indique le vendredi 20 mars 2026, 12 h\. Voir dans le dossier/)
  // la seule heure change ; le règlement sans champs critiques (ancienne analyse) reste rappelé, sans lien
  assert.match(remise({ deadline: '2026-03-20', echeance: { date: '2026-03-20', heure: '17h00' } })[0].note ?? '', /12h00/)
  const ancienne = remise({ deadline: '2026-04-03', echeance: { date: '2026-04-03' }, echeance_dossier: { date: '2026-03-20' } }, null)[0]
  assert.deepEqual([ancienne.note, ancienne.source], ['Le règlement indique le vendredi 20 mars 2026.', null])
})

test('« Remise des offres » : tant que le règlement dit la même date, rien ne change', () => {
  for (const projet of [
    {}, { echeance: REGLEMENT.value },
    { deadline: '2026-03-20', echeance: { date: '2026-03-20', heure: null } },      // un AO venu d'un avis : le jour seul
    { deadline: '2026-03-20', echeance: REGLEMENT.value },
  ]) {
    const [fait] = remise(projet)
    assert.deepEqual([fait.valeur, fait.note, fait.source], ['vendredi 20 mars 2026 · 12h00', undefined, REGLEMENT.source])
  }
  const [saisie] = remise({ deadline: '2026-04-03', echeance: { date: '2026-04-03', heure: null } }, { date_limite_remise: { value: null, source: null } })
  assert.deepEqual([saisie.valeur, saisie.note, saisie.source], ['vendredi 3 avril 2026', undefined, null], 'le règlement ne donne pas de date')
})
