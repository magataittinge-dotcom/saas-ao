// Une date se tape au pavé numérique d'un iPhone, qui n'a que des chiffres : sans « / », aucune date ne pouvait s'écrire, nulle
// part dans le produit (pièce du coffre-fort, assurance, qualification, date de remise).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { avecBarres, dateDepuisSaisie } from '@/components/ui/champ'

/** Ce que le champ montre après chaque touche ; « ⌫ » efface le dernier caractère. */
const taper = (touches: string, depart = '') => {
  const vus: string[] = []
  let champ = depart
  for (const t of touches) vus.push((champ = avecBarres(t === '⌫' ? champ.slice(0, -1) : champ + t, champ)))
  return vus
}

test('une date se tape au pavé numérique : les barres se posent seules, et s\'effacent', () => {
  assert.deepEqual(taper('12032027'), ['1', '12/', '12/0', '12/03/', '12/03/2', '12/03/20', '12/03/202', '12/03/2027'])
  for (const main of ['12/03/2027', '12.03.2027', '12-03-2027', '12 03 2027', '1/3/2027', '1/12/2027', '12/3/2027']) {
    const attendue = main.startsWith('1/12') ? '2027-12-01' : main.startsWith('1/') ? '2027-03-01' : '2027-03-12'
    assert.equal(dateDepuisSaisie(taper(main).at(-1) as string), attendue, `tapée : ${main}`)
    assert.equal(dateDepuisSaisie(avecBarres(main, '')), attendue, `collée : ${main}`)
  }
  assert.equal(avecBarres('12032027', ''), '12/03/2027')
  assert.deepEqual(taper('⌫⌫⌫⌫⌫', '12/03/2'), ['12/03/', '12/03', '12/0', '12/', '12'])
  assert.deepEqual(taper('⌫⌫504', '12/03'), ['12/0', '12/', '12/5', '12/50/', '12/50/4'])
  assert.equal(avecBarres('15/03/2027', '1/03/2027'), '15/03/2027', 'corrigée au milieu')
})
