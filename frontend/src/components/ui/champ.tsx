import * as React from 'react'
import { AlertCircle, Search } from 'lucide-react'
import { cn } from '@/lib/utils'

/**
 * Les champs du système (VEILLE-DESIGN P14). Une forme par rôle : saisie = rectangle de 14 px, 44 px de haut, trait de champ
 * (3:1) ; recherche = pilule. États : survol (trait plus marqué), focus (trait et contour d'accent), erreur (`aria-invalid`,
 * trait rouge et message qui nomme la correction), désactivé (glace, texte grisé). Au téléphone : 16 px (pas de zoom d'iOS).
 */
export const classeChamp = 'w-full rounded-lg border border-bord-champ bg-surface-0 px-3.5 text-sm text-fg transition-colors duration-fast ease-survol placeholder:text-fg-3 hover:border-fg-3 focus-visible:border-accent-ring aria-[invalid=true]:border-rouge-mark disabled:cursor-not-allowed disabled:border-bord-2 disabled:bg-surface-1 disabled:text-fg-disabled max-[768px]:text-saisie [@media(pointer:coarse)]:text-saisie'

export const Champ = React.forwardRef<HTMLInputElement, React.ComponentProps<'input'>>(({ className, type, ...props }, ref) => (
  <input ref={ref} type={type ?? 'text'} className={cn(classeChamp, 'h-11', className)} {...props} />
))
Champ.displayName = 'Champ'

export const ZoneTexte = React.forwardRef<HTMLTextAreaElement, React.ComponentProps<'textarea'>>(({ className, ...props }, ref) => (
  <textarea ref={ref} className={cn(classeChamp, 'min-h-24 py-2.5 leading-normal', className)} {...props} />
))
ZoneTexte.displayName = 'ZoneTexte'

/**
 * Un titre qui se modifie en place : au repos, c'est un titre ; le trait du champ ne paraît qu'au survol et au focus. Un titre long passe
 * à la ligne, il n'est jamais coupé : un texte caché de même forme donne sa hauteur à la saisie. Vidé, il rend la valeur d'avant la
 * saisie : un titre vide ne s'enregistre pas. La taille du texte se passe par `className`.
 */
export const ChampTitre = React.forwardRef<HTMLTextAreaElement, Omit<React.ComponentProps<'textarea'>, 'value' | 'onChange' | 'rows'> & {
  valeur: string
  onChange: (titre: string) => void
}>(({ valeur, onChange, className, onFocus, onBlur, ...props }, ref) => {
  const avant = React.useRef(valeur)
  const [saisie, setSaisie] = React.useState<string | null>(null)      // pendant la frappe, le champ montre ce qui est tapé, tel quel
  const texte = saisie ?? valeur
  const forme = cn(classeChamp, 'col-start-1 row-start-1 min-h-11 min-w-0 whitespace-pre-wrap break-words border-transparent bg-transparent px-2 py-[9px] font-semibold leading-6 hover:border-bord-champ focus-visible:bg-surface-0', className)
  return (
    <span className="grid min-w-0 flex-1">
      <span aria-hidden className={cn(forme, 'invisible')}>{texte}{'\u200b'}</span>
      <textarea
        ref={ref} rows={1} value={texte}
        onFocus={(e) => { avant.current = valeur; onFocus?.(e) }}
        onChange={(e) => {
          const saisi = e.target.value.replace(/\s*[\r\n]+\s*/g, ' ')      // un titre collé sur deux lignes n'en fait qu'une
          setSaisie(saisi)
          onChange(saisi.trim() ? saisi : avant.current)
        }}
        onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.blur() } }}
        onBlur={(e) => { setSaisie(null); onBlur?.(e) }}
        className={cn(forme, 'resize-none overflow-hidden placeholder:text-fg-2')}
        {...props}
      />
    </span>
  )
})
ChampTitre.displayName = 'ChampTitre'

/** Recherche : la seule saisie en pilule, loupe à gauche. */
export const ChampRecherche = React.forwardRef<HTMLInputElement, Omit<React.ComponentProps<'input'>, 'type'>>(({ className, ...props }, ref) => (
  <span className={cn('relative block', className)}>
    <Search aria-hidden size={18} strokeWidth={1.5} className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-fg-3" />
    <input ref={ref} type="search" className={cn(classeChamp, 'h-11 rounded-pilule pl-11')} {...props} />
  </span>
))
ChampRecherche.displayName = 'ChampRecherche'

/** « 12/03/2027 » ↔ « 2027-03-12 » ; null si la saisie n'est pas une date. */
export function dateDepuisSaisie(saisie: string): string | null {
  const m = saisie.trim().match(/^(\d{1,2})[/.\- ](\d{1,2})[/.\- ](\d{4})$/)
  if (!m) return null
  const [j, mo, a] = [Number(m[1]), Number(m[2]), Number(m[3])]
  const d = new Date(a, mo - 1, j)
  if (d.getFullYear() !== a || d.getMonth() !== mo - 1 || d.getDate() !== j) return null
  return `${a}-${String(mo).padStart(2, '0')}-${String(j).padStart(2, '0')}`
}
export const saisieDepuisDate = (iso: string | null | undefined): string => {
  const m = (iso ?? '').match(/^(\d{4})-(\d{2})-(\d{2})/)
  return m ? `${m[3]}/${m[2]}/${m[1]}` : ''
}

/**
 * La date à chaque frappe : les barres se posent seules après le jour et le mois (le pavé numérique d'un iPhone n'a que des
 * chiffres). Rien ne se pose quand on efface, ni après un jour ou un mois d'un seul chiffre (« 1/3/2027 »).
 */
export function avecBarres(texte: string, avant: string): string {
  const net = texte.replace(/[/.\- ]{2,}/g, '/')
  if (net.length <= avant.length || !/^\d{2}\/?(\d{0,2}|\d{2}\/?\d{0,4})$/.test(net)) return net
  const c = net.replace(/\D/g, '')
  return `${c.slice(0, 2)}/${c.slice(2, 4)}${c.length >= 4 ? '/' : ''}${c.slice(4)}`
}

/** « 14h00 » depuis « 14h », « 14:00 », « 14 » ou « 1400 » ; null si la saisie n'est pas une heure. */
export function heureDepuisSaisie(saisie: string): string | null {
  const m = saisie.trim().match(/^(\d{1,2})(?:\s*[h:]\s*(\d{2})?|(\d{2}))?$/i)
  if (!m) return null
  const [heures, minutes] = [Number(m[1]), Number(m[2] ?? m[3] ?? 0)]
  return heures < 24 && minutes < 60 ? `${heures}h${String(minutes).padStart(2, '0')}` : null
}

export const DATE_FAUSSE = 'Écrivez la date en chiffres\u00a0: 08/12/2026.'

/** Ce qui ne va pas dans un champ, et comment le corriger. */
function ErreurChamp({ id, children }: { id?: string; children: React.ReactNode }) {
  return (
    <p id={id} role="alert" className="flex items-start gap-1.5 text-xs font-medium text-rouge-ink">
      <AlertCircle aria-hidden size={14} strokeWidth={2} className="mt-px shrink-0" />{children}
    </p>
  )
}

/**
 * Date : une saisie « jj/mm/aaaa » (aucun sélecteur natif, dont le format dépend du navigateur). `valeur` et `onChange` parlent
 * en AAAA-MM-JJ ; la saisie est vérifiée à la sortie du champ. Une date impossible n'est pas transmise : le champ le dit, et `onFausse`
 * le dit à l'écran, qui ne part pas sans elle.
 */
export function ChampDate({ valeur, onChange, onFausse, className, onBlur, ...props }: Omit<React.ComponentProps<'input'>, 'value' | 'onChange' | 'type'> & {
  valeur: string | null | undefined
  onChange: (iso: string | null) => void
  onFausse?: (fausse: boolean) => void
}) {
  const [saisie, setSaisie] = React.useState(saisieDepuisDate(valeur))
  const [fausse, setFausseIci] = React.useState(false)
  const setFausse = (f: boolean) => { setFausseIci(f); if (f !== fausse) onFausse?.(f) }
  React.useEffect(() => { setSaisie(saisieDepuisDate(valeur)); setFausseIci(false) }, [valeur])
  return (<>
    <input
      type="text" inputMode="numeric" autoComplete="off" placeholder="jj/mm/aaaa" maxLength={10}
      value={saisie}
      onChange={(e) => { setSaisie(avecBarres(e.target.value, saisie)); setFausse(false) }}
      onBlur={(e) => {
        const texte = e.target.value.trim()
        const iso = texte ? dateDepuisSaisie(texte) : null
        setFausse(texte !== '' && iso === null)
        if (texte === '' || iso !== null) onChange(iso)
        onBlur?.(e)
      }}
      className={cn(classeChamp, 'chiffres h-11', className)}
      {...props}
      // après `props` : GroupeChamp y met toujours la clé, vide quand il n'a pas d'erreur, et elle effaçait celle du champ
      aria-invalid={fausse || props['aria-invalid'] || undefined}
    />
    {fausse && <ErreurChamp>{DATE_FAUSSE}</ErreurChamp>}
  </>)
}

/** « 250000,5 » → « 250 000,5 » (espace insécable entre les milliers de la partie entière). */
export const separerMilliers = (saisie: string): string => {
  const [entier, ...reste] = saisie.split(/(?=[,.])/)
  return entier.replace(/\B(?=(\d{3})+(?!\d))/g, '\u00a0') + reste.join('')
}

/**
 * Nombre : une saisie numérique alignée à droite, chiffres tabulaires, sans les flèches du navigateur ; `unite` à droite du champ, `avant` à sa gauche.
 * `valeur` et `onChange` parlent en nombre (null = vide) ; la virgule française est admise.
 */
export function ChampNombre({ valeur, onChange, unite, avant, className, min, max, milliers, onFocus, onBlur, ...props }: Omit<React.ComponentProps<'input'>, 'value' | 'onChange' | 'type' | 'min' | 'max'> & {
  valeur: number | null | undefined
  onChange: (n: number | null) => void
  unite?: string
  /** Un mot ou deux dans le champ, devant le nombre : « Début S ». */
  avant?: string
  min?: number
  max?: number
  /** Un montant : hors saisie, les milliers sont séparés (« 250 000 ») ; pendant la saisie, le nombre reste tel qu'il est tapé. */
  milliers?: boolean
}) {
  const [enSaisie, setEnSaisie] = React.useState(false)
  const [saisie, setSaisie] = React.useState(valeur == null ? '' : String(valeur).replace('.', ','))
  React.useEffect(() => { setSaisie((s) => (Number(s.replace(',', '.')) === valeur ? s : valeur == null ? '' : String(valeur).replace('.', ','))) }, [valeur])
  return (
    <span className={cn('relative block', className)}>
      <input
        type="text" inputMode="decimal" autoComplete="off"
        value={milliers && !enSaisie ? separerMilliers(saisie) : saisie}
        onFocus={(e) => { setEnSaisie(true); onFocus?.(e) }}
        onBlur={(e) => { setEnSaisie(false); onBlur?.(e) }}
        onChange={(e) => {
          const texte = e.target.value.replace(/[^\d,.-]/g, '')
          setSaisie(texte)
          if (texte === '') return onChange(null)
          const n = Number(texte.replace(',', '.'))
          if (Number.isFinite(n)) onChange(Math.min(max ?? Infinity, Math.max(min ?? -Infinity, n)))
          return undefined
        }}
        className={cn(classeChamp, 'chiffres h-11 text-right', unite && 'pr-12', avant && 'pl-16')}
        {...props}
      />
      {avant && <span aria-hidden className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-sm text-fg-3">{avant}</span>}
      {unite && <span aria-hidden className="pointer-events-none absolute right-3.5 top-1/2 -translate-y-1/2 text-sm text-fg-3">{unite}</span>}
    </span>
  )
}

/**
 * Un champ et ce qui l'entoure : le libellé au-dessus (12,5 px / 500), une aide dessous (l'exemple, pas une consigne), et le
 * message d'erreur qui nomme la correction à faire, avec une icône. L'enfant reçoit `id`, `aria-describedby`, `aria-invalid`.
 */
export function GroupeChamp({ libelle, aide, erreur, facultatif, children, className }: {
  libelle: string
  aide?: React.ReactNode
  erreur?: React.ReactNode
  facultatif?: boolean
  children: React.ReactElement
  className?: string
}) {
  const id = React.useId()
  const decrit = [aide ? `${id}-aide` : null, erreur ? `${id}-erreur` : null].filter(Boolean).join(' ') || undefined
  return (
    <div className={cn('grid content-start gap-1.5', className)}>
      <label htmlFor={id} className="text-xs font-medium text-fg-2">
        {libelle}{facultatif && <span className="font-normal text-fg-3"> (facultatif)</span>}
      </label>
      {React.cloneElement(children, { id, 'aria-describedby': decrit, 'aria-invalid': erreur ? true : children.props['aria-invalid'] })}
      {aide && !erreur && <p id={`${id}-aide`} className="text-xs text-fg-3">{aide}</p>}
      {erreur && <ErreurChamp id={`${id}-erreur`}>{erreur}</ErreurChamp>}
    </div>
  )
}
