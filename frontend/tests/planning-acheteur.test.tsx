// « Rédiger » : ce que l'acheteur prévoit se dit à côté du délai que l'entreprise annonce, avec sa source ; dessiné, il est à ouvrir.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import FormulaireMemoire from '@/components/project/FormulaireMemoire'
import type { PlanningLu } from '@/components/project/PlanningAcheteur'
import { VARIABLES_VIDES } from '@/lib/memoireGeneration'
import { ecran } from './outils/ecran'
import { lire, sansCommentaires } from './outils/sources'

const LU: PlanningLu = { debut: '2027-05-10', fin: '2027-06-18', numeros: null, mois: null, semaines: 6, du_lot: true, phases: [], taches: [], source: { document: 'Planning.pdf', page: null, excerpt: 'LOT 02' } }
const rediger = (planning_acheteur: PlanningLu | null, delai = '', lot: string | null = 'lot2') => {
  const html = ecran(
    <FormulaireMemoire projectId="ao" variables={{ ...VARIABLES_VIDES, delai }} onVariables={() => {}} onPreflight={() => {}} hasMemoire={false}
      enCours={false} erreur={null} onGenerer={() => {}} onVoirSource={() => {}} />,
    [[['memoire-preflight', 'ao'], {
      lot, planning_acheteur, profil: { effectifs: [] }, references: [], references_du_plan: false, quota: { used: 0, limit: 5 },
      organigramme_available: true, vault_documents: [],
    }]])
  return html.slice(html.indexOf('Délai estimé'), html.indexOf('Rédiger le mémoire')).replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ')
}

test('les dates du lot, leur durée, la source, et le délai qu’un clic reprend', () => {
  const texte = rediger(LU)
  assert.match(texte, /Planning de l’acheteur : les travaux de votre lot vont du lundi 10 mai 2027 au vendredi 18 juin 2027 , soit 6 semaines \.|Planning de l’acheteur : les travaux de votre lot vont du lundi 10 mai 2027 au vendredi 18 juin 2027, soit 6 semaines\./)
  assert.match(texte, /Voir dans le dossier/)
  assert.match(texte, /Indiquer 6 semaines/)
  assert.doesNotMatch(rediger(LU, '6 semaines'), /Indiquer/)
  assert.match(rediger(LU, '3 mois'), /Indiquer 6 semaines/)
  assert.match(rediger({ ...LU, semaines: 1 }), /soit 1 semaine\b/)
})

test('un planning qui ne nomme pas le lot ne propose pas son délai', () => {
  const texte = rediger({ ...LU, du_lot: false })
  assert.match(texte, /l’ensemble des travaux va du lundi 10 mai 2027/)
  assert.doesNotMatch(texte, /votre lot|Indiquer \d/)
})

test('les lignes qui nomment un ouvrage du lot se disent avec leurs dates', () => {
  const texte = rediger({ ...LU, du_lot: false, taches: [
    { nom: 'Dépose faux plafond', debut: '2027-04-01', fin: '2027-04-07' }, { nom: 'Pose des faux plafonds', debut: '2027-12-20', fin: '2028-01-07' },
    { nom: 'Réception', debut: '2028-01-10', fin: '2028-01-10' }] })
  assert.match(texte, new RegExp('Il y place «\\sDépose faux plafond\\s» du 1er avril au 7 avril 2027, «\\sPose des faux plafonds\\s» du 20 décembre 2027 au '
    + '7 janvier 2028 et «\\sRéception\\s» le 10 janvier 2028\\.'))
  assert.doesNotMatch(rediger({ ...LU, du_lot: false }), /Il y place/)
})

test('un planning dessiné dans un tableur, sans l’année, se dit en semaines, et son délai se reprend', () => {
  const dessine = { ...LU, debut: null, fin: null, numeros: [9, 26] as [number, number], semaines: 18 }
  assert.match(rediger(dessine), /Planning de l’acheteur : les travaux de votre lot occupent les semaines 9 à 26, soit 18 semaines\./)
  assert.match(rediger(dessine), /Voir dans le dossier[\s\S]*Indiquer 18 semaines/)
  // Plougonvelin, lot 6 : approvisionnement en semaine 20, portes en 26, finitions en 30
  const phases = [[1, 1], [7, 1], [11, 1]].map(([debut_semaine, duree_semaines], k) => ({ nom: `Phase ${k}`, debut_semaine, duree_semaines }))
  assert.match(rediger({ ...dessine, numeros: [20, 30], semaines: 11, phases }), /occupent les semaines 20 à 30, soit 11 semaines, dont 3 de travaux\./)
  assert.match(rediger({ ...dessine, numeros: [20, 30], semaines: 11, du_lot: false, phases }), /soit 11 semaines\./)
  assert.match(rediger({ ...dessine, numeros: [20, 22], semaines: 3, phases: [{ nom: 'Pose', debut_semaine: 1, duree_semaines: 3 }] }), /soit 3 semaines\./)
  assert.match(rediger({ ...dessine, numeros: [9, 9], semaines: 1 }), /occupent la semaine 9, soit 1 semaine\./)
  const ensemble = rediger({ ...dessine, du_lot: false })
  assert.match(ensemble, /l’ensemble des travaux occupe les semaines 9 à 26/)
  assert.doesNotMatch(ensemble, /Indiquer \d/)
})

test('un planning en mois du chantier se dit en mois, et son délai se reprend en semaines', () => {
  const dessine = { ...LU, debut: null, fin: null, mois: [2, 13] as [number, number], semaines: 50 }
  assert.match(rediger(dessine), /Planning de l’acheteur : les travaux de votre lot occupent les mois 2 à 13, soit 50 semaines\.[\s\S]*Indiquer 50 semaines/)
  assert.match(rediger({ ...dessine, mois: [4, 4], semaines: 3 }), /occupent le mois 4, soit 3 semaines\./)
  assert.match(rediger({ ...dessine, du_lot: false }), /l’ensemble des travaux occupe les mois 2 à 13/)
})

test('sans lots au marché, ce sont vos travaux', () => {
  assert.match(rediger(LU, '', null), /Planning de l’acheteur : vos travaux vont du lundi 10 mai 2027[\s\S]*Indiquer 6 semaines/)
})

test('un planning où rien ne se lit est nommé, à ouvrir avant d’indiquer le délai', () => {
  const texte = rediger({ debut: null, fin: null, numeros: null, semaines: null, du_lot: false, phases: [], taches: [], source: { ...LU.source, excerpt: null } })
  assert.match(texte, /Aucune date relevée dans «\sPlanning\.pdf\s»\s: ouvrez-le avant d’indiquer votre délai\./)
  assert.match(texte, /Voir dans le dossier/)
})

test('sans planning au dossier, rien ne s’affiche', () => {
  assert.doesNotMatch(rediger(null), /[Pp]lanning de l’acheteur|Voir dans le dossier/)
})

test('une réponse du serveur en échec se dit, avec « Réessayer » : ce n’est pas « pas de planning »', () => {
  assert.match(sansCommentaires(lire('src/components/project/PlanningAcheteur.tsx')),
    /if \(isError && !data\) \{\s*return \([\s\S]*?n’a pas pu être relevé[\s\S]*?refetch\(\)[\s\S]*?Réessayer/)
})

test('« Rédiger » ouvre la source dans son panneau', () => {
  assert.match(sansCommentaires(lire('src/routes/project/StepMemoire.tsx')), /onVoirSource=\{source\.ouvrir\}/)
})
