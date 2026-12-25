// Ce que l'écran de lecture du mémoire fait du texte enregistré, SANS le changer (le texte reste celui de la base, que
// l'éditeur montre tel quel) : il le dessine comme le document qui sera déposé.
//  - `retirerConsignes` : les notes de l'outil restées entre crochets (« [Ici : … la carte est dessinée par Synorix … ] »,
//    « [L'organigramme visuel … ] », « [Insérer une photo … ] ») ne sont jamais imprimées dans le Word
//    (backend/services/docx_exporter.py, `_CONSIGNE_RE` et `_retirer_consignes` : même règle, même résultat) ; l'écran ne
//    les montre pas non plus. Un « [À COMPLÉTER : … ] » n'en est pas une : il reste, surligné et compté.
//  - `lireArbre` : un schéma tapé au clavier (« └── Directeur Travaux (…) ») redevient un arbre, que l'écran dessine.
//  - `sansTitreRedit` : le titre d'une partie que son texte redit en première ligne, pour ne l'écrire qu'une fois.

const CONSIGNE = new RegExp(
  String.raw`\[\s*(?:ici\s*:|l['’]organigramme(?![\p{L}\p{N}_])|(?:ins[ée]rer|ins[ée]rez|ajouter|ajoutez)(?![\p{L}\p{N}_])`
  + String.raw`|(?:image|photo|sch[ée]ma|visuel|carte|plan|logo)(?![\p{L}\p{N}_]))[^\]\n]{0,600}\](?!\()`
  + String.raw`|\[[^\]\n]{0,600}(?<![\p{L}\p{N}_])synorix(?![\p{L}\p{N}_])[^\]\n]{0,600}\](?!\()`,
  'giu',
)

/** Retire les consignes et notes de l'outil entre crochets ; une ligne qui n'était que cela disparaît. */
export function retirerConsignes(texte: string): string {
  const lignes: string[] = []
  for (const ligne of texte.split('\n')) {
    CONSIGNE.lastIndex = 0
    if (!CONSIGNE.test(ligne)) { lignes.push(ligne); continue }
    const reste = ligne.replace(CONSIGNE, '')
    if (reste.trim()) lignes.push(reste.replace(/ {2,}/g, ' ').trimEnd())
  }
  return lignes.join('\n')
}

export interface NoeudArbre {
  /** Le nom du poste : « Directeur Travaux ». */
  texte: string
  /** Ce qui suit entre parenthèses, sans elles : « pilotage global, engagements contractuels ». */
  detail: string | null
  enfants: NoeudArbre[]
}

const BRANCHE = /^([\s│|]*)(?:[├└╰┣┗]\s*[─━-]{1,3}\s*)(.*)$/

/**
 * Lit un arbre tapé au clavier. Le niveau d'une ligne est la colonne où son texte commence ; une ligne sans branche est
 * une racine. Rend `null` si le bloc n'est pas un arbre (aucune branche, une seule ligne, une ligne vide de texte) : le
 * bloc garde alors son rendu ordinaire.
 */
export function lireArbre(brut: string): NoeudArbre[] | null {
  const lignes = brut.replace(/\t/g, '    ').split('\n').filter((l) => l.trim() && !/^[\s│|]+$/.test(l))
  if (lignes.length < 2) return null
  const racines: NoeudArbre[] = []
  const pile: { colonne: number; noeud: NoeudArbre }[] = []
  let branches = 0
  for (const ligne of lignes) {
    const m = BRANCHE.exec(ligne)
    if (m) branches += 1
    const texteBrut = (m ? m[2] : ligne).trim()
    if (!texteBrut) return null
    const colonne = m ? ligne.length - m[2].length : ligne.length - ligne.trimStart().length
    const parentheses = /^(.*?)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*$/.exec(texteBrut)
    const noeud: NoeudArbre = parentheses && parentheses[1].trim()
      ? { texte: parentheses[1].trim(), detail: parentheses[2].trim(), enfants: [] }
      : { texte: texteBrut, detail: null, enfants: [] }
    while (pile.length > 0 && pile[pile.length - 1].colonne >= colonne) pile.pop()
    if (pile.length === 0) racines.push(noeud)
    else pile[pile.length - 1].noeud.enfants.push(noeud)
    pile.push({ colonne, noeud })
  }
  return branches > 0 ? racines : null
}

export interface TitreDuTexte {
  niveau: number
  texte: string
  /** Sa ligne : où elle commence, où commence la suivante. */
  debut: number
  fin: number
}

/** Les titres écrits dans un texte (« ## Moyens humains »), hors des schémas entre « ``` ». */
export function titresDuTexte(texte: string): TitreDuTexte[] {
  const titres: TitreDuTexte[] = []
  let schema = false
  let debut = 0
  for (const ligne of texte.split('\n')) {
    const fin = debut + ligne.length + 1
    const m = /^ {0,3}(#{1,6})[ \t]/.exec(ligne)
    if (ligne.trim().startsWith('```')) schema = !schema
    else if (m && !schema) {
      const dit = ligne.slice(m[0].length).replace(/[*_`#]/g, '').trim()
      if (dit) titres.push({ niveau: m[1].length, texte: dit, debut, fin })
    }
    debut = fin
  }
  return titres
}

/** Les mots d'un titre, sans le numéro qui l'ouvre (« 2. », « II - », « B.1 — », « PARTIE C — ») ni les accents ni la casse. */
const motsDuTitre = (titre: string): string[] => titre
  .replace(/^\s*(?:(?:PARTIE|Partie)\s+)?(?:\d{1,2}|[IVX]{1,4}|[A-Z])(?:[.-](?:\d{1,2}|[IVX]{1,4}|[A-Z]))*\s*[.):–—-]?\s+/, '')
  .normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean)

const MOTS_COURANTS = ['chanti', 'travau', 'dedie', 'dedies', 'marche', 'notre']
const racines = (titre: string) => motsDuTitre(titre).filter((m) => m.length > 3).map((m) => m.slice(0, 6)).filter((r) => !MOTS_COURANTS.includes(r))

/**
 * Le texte qui vient droit sous des titres déjà écrits (la section, son chapitre) : un titre qui les redit en première ligne
 * n'est pas affiché. Ce sont les mêmes mots, ou bien un « # » ou un « ## » qui coiffe tout le texte et en partage un mot
 * (« ## B.6 — Gestion des déchets : notre démarche » : l'IA titre ainsi la section qu'elle écrit). Un autre titre reste à sa
 * place, comme un titre qui porte un passage entre crochets. Le Word suit la même règle : `sous_titre`,
 * backend/services/memoire_markdown.py.
 */
export function sansTitreRedit(texte: string, ...titres: string[]): string {
  let reste = texte
  for (;;) {
    const [premier, ...autres] = titresDuTexte(reste)
    if (!premier || reste.slice(0, premier.debut).trim() || /[[\]]/.test(premier.texte)) return reste
    const mots = motsDuTitre(premier.texte).join(' ')
    const coiffe = premier.niveau <= 2 && autres.every((t) => t.niveau > premier.niveau)
    const ditLaMemeChose = (titre: string) => mots === motsDuTitre(titre).join(' ')
      || (coiffe && racines(titre).some((r) => racines(premier.texte).includes(r)))
    if (!titres.some(ditLaMemeChose)) return reste
    reste = reste.slice(premier.fin).replace(/^\n+/, '')
  }
}
