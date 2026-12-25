// B4 — dans « Relire mon mémoire » : chaque exigence de contenu du règlement et le paragraphe qui en parle
// (GET /projects/{id}/memoire/relecture, bloc `exigences`), sinon « À couvrir ». Lien par les ancres du mémoire.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import ExigencesMemoire from '@/components/memoire/ExigencesMemoire'
import { phraseExigences, rangerExigences, type BlocExigences, type StatutExigence } from '@/lib/exigencesMemoire'
import { lire, sansCommentaires } from './outils/sources'

const RIEN = () => {}
const MOTS: Record<StatutExigence, string> = { abordee: 'Abordée', a_verifier: 'À vérifier', a_couvrir: 'À couvrir' }
const lien = (statut: StatutExigence, ancre: string | null, section: string | null, extrait: string | null) => ({
  statut, libelle: MOTS[statut], ancre, section, paragraphe: extrait ? 2 : null, extrait,
})
const BLOC: BlocExigences = {
  abordees: 1, a_verifier: 1, a_couvrir: 1,
  lignes: [
    { id: 'e1', texte: 'Décrire les moyens humains affectés au chantier (inventé)', source: { type: 'exigence', id: 'e1', document: 'RC', page: 7 },
      ...lien('abordee', 'sec-moyens_humains', 'Partie B · 1. Moyens humains', 'Une équipe de quatre compagnons, conduite par un chef de chantier.'), elements: [] },
    { id: 'e2', texte: 'Le mémoire présente : le planning, la gestion des déchets (inventé)', source: { type: 'exigence', id: 'e2', document: 'RC', page: 8 },
      ...lien('a_couvrir', null, null, null),
      elements: [
        { texte: 'le planning', ...lien('abordee', 'sec-planning', 'Partie C · 2. Planning', 'Le planning tient en douze semaines.') },
        { texte: 'la gestion des déchets', ...lien('a_couvrir', null, null, null) },
      ] },
    { id: 'e3', texte: 'Mesures d’hygiène et de sécurité (inventé)', source: { type: 'exigence', id: 'e3', document: 'RC', page: 9 },
      ...lien('a_verifier', 'sec-securite', 'Partie B · 5. Sécurité', 'Les fouilles sont blindées.'), elements: [] },
  ],
}

test('la phrase de tête : ce qui est abordé, ce qui est à vérifier, ce qui reste à couvrir', () => {
  const phrase = (abordees: number, a_verifier: number, a_couvrir: number) => phraseExigences({ abordees, a_verifier, a_couvrir })
  assert.equal(phrase(4, 0, 1), '5 exigences de contenu du règlement\u00a0: 4 abordées, 1 à couvrir.')
  assert.equal(phrase(1, 2, 1), '4 exigences de contenu du règlement\u00a0: 1 abordée, 2 à vérifier, 1 à couvrir.')
  assert.equal(phrase(5, 0, 0), 'Les 5 exigences de contenu du règlement sont abordées dans le mémoire.')
  assert.equal(phrase(1, 0, 0), 'L’exigence de contenu du règlement est abordée dans le mémoire.')
  assert.equal(phrase(0, 1, 0), '1 exigence de contenu du règlement\u00a0: 1 à vérifier.')
})

test('« À couvrir » d’abord, puis « À vérifier », puis ce qui est abordé, sans changer l’ordre du règlement', () => {
  assert.deepEqual(rangerExigences(BLOC.lignes).map((l) => l.id), ['e2', 'e3', 'e1'])
})

test('chaque exigence : son texte, son état en mots, le passage qui en parle, sa source', () => {
  const html = renderToStaticMarkup(<ExigencesMemoire exigences={BLOC} onAller={RIEN} onSource={RIEN} />)
  assert.match(html, /Ce que le règlement demande dans le mémoire/)
  assert.match(html, /Abordée/)
  assert.match(html, /À couvrir/)
  assert.match(html, /data-etat="a-verifier".*À vérifier.*Aller à\s: Partie B · 5\. Sécurité.*«\sLes fouilles sont blindées\.\s»/)
  assert.match(html, /Synorix rapproche les mots\s: à vous de juger si le passage répond\./)
  assert.doesNotMatch(html, /[Tt]raitée/)
  assert.match(html, /Aller à : Partie B · 1\. Moyens humains/)
  assert.match(html, /« Une équipe de quatre compagnons, conduite par un chef de chantier\. »/)
  // une exigence qui énumère : chaque élément a son état
  assert.match(html, /le planning/)
  assert.match(html, /la gestion des déchets/)
  assert.match(html, /Aller à : Partie C · 2\. Planning/)
  assert.equal((html.match(/Source\s: RC · page/g) ?? []).length, 3, 'une source par exigence')
  assert.equal((html.match(/Voir dans le dossier/g) ?? []).length, 3)
  assert.doesNotMatch(html, /manquant|incomplet|absent|!/i)
})

test('aucune exigence de contenu relevée : rien (pas de bloc vide)', () => {
  assert.equal(renderToStaticMarkup(<ExigencesMemoire exigences={{ lignes: [], abordees: 0, a_verifier: 0, a_couvrir: 0 }} onAller={RIEN} onSource={RIEN} />), '')
  assert.equal(renderToStaticMarkup(<ExigencesMemoire exigences={undefined} onAller={RIEN} onSource={RIEN} />), '')
})

test('le tiroir de la relecture appelle le bloc en une ligne et mène au passage par les ancres du mémoire', () => {
  const src = sansCommentaires(lire('src/components/memoire/RelectureMemoire.tsx'))
  assert.match(src, /<ExigencesMemoire exigences=\{data\.exigences\} onAller=\{\(ancre\) => aller\(\{ ancre \}\)\} onSource=\{ouvrirSource\} \/>/)
  assert.match(src, /allerALAncre\(l\.ancre\)/)
})
