import type { MutableRefObject, ReactNode } from 'react'
import LecteurMarkdown from '@/components/memoire/LecteurMarkdown'
import EtatPartieChoix from '@/components/memoire/EtatPartie'
import { BoutonRefaire, type CibleRefaire } from '@/components/memoire/RefaireSection'
import { etatDe, type EtatPartie, type EtatsSections } from '@/lib/memoireEtats'
import { annexesDuContenu, chapitresDuContenu, type ChapitreMemoire, type SectionMemoire } from '@/lib/memoireSections'
import { sansTitreRedit, titreEnTete } from '@/lib/memoireAffichage'
import type { MemoireContent, Project } from '@/types'

/** Le titre d'une partie du document (h2) : en serif, comme dans le mémoire imprimé, sans barre latérale. `gestes` : ceux de la
 *  section dont le texte vient droit sous lui. */
function TitrePartie({ children, gestes }: { children: ReactNode; gestes?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-bord pb-3">
      <h2 className="min-w-0 break-words font-memoire text-xl font-semibold text-fg">{children}</h2>
      {gestes}
    </div>
  )
}

/**
 * Le mémoire, tel que le client le lit : une feuille de papier (`--surface-0`, un trait, rayon 22), le texte en Newsreader
 * 17 px sur une colonne de 72 caractères. La feuille suit la page (aucun défilement dans le défilement) ; le sommaire et
 * les contrôles vivent autour. Chaque section porte ses deux gestes en mots, discrets : son état (« Rédigée » / « À refaire »)
 * et « Refaire cette partie ».
 */
export function DocumentView({
  content, project, docRef, onRefaire, refaireDesactive = false, etats, onEtat,
}: {
  content: MemoireContent
  project: Project
  docRef: MutableRefObject<HTMLDivElement | null>
  /** E2 — « Refaire cette partie » : absent, aucun bouton (aperçus, tests). */
  onRefaire?: (cible: CibleRefaire) => void
  refaireDesactive?: boolean
  /** E3 — états « À refaire » choisis par le patron (absent = tout « Rédigée ») et le moyen de les changer. */
  etats?: EtatsSections
  onEtat?: (cible: { part: string; cle: string }, etat: EtatPartie) => void
}) {
  // passée sous un titre long, la rangée part du bord de la colonne (elle en sortait de 12 px à gauche)
  const gestes = ({ part, cle, titre }: SectionMemoire) => (onEtat || onRefaire) && (
    <div className="-mr-3 flex flex-wrap items-center">
      {onEtat && (
        <EtatPartieChoix titre={titre} etat={etatDe(etats, part, cle)} desactive={refaireDesactive}
          onChange={(e) => onEtat({ part, cle }, e)} />
      )}
      {onRefaire && (
        <BoutonRefaire titre={titre} desactive={refaireDesactive} onClick={() => onRefaire({ part, cle, titre })} />
      )}
    </div>
  )
  const texteDe = (s: Pick<SectionMemoire, 'part' | 'cle'>) => (content[s.part] as unknown as Record<string, string> | undefined)?.[s.cle]
  // Le préambule : son titre écrit dans le texte (« Préambule — Engagement de… ») remplace « Préambule », il ne le suit pas.
  const lu = titreEnTete(content.preambule ?? '')
  const preambule = lu.titre && /^pr[ée]ambule/i.test(lu.titre) ? lu : { titre: null, corps: content.preambule ?? '' }

  const annexes = annexesDuContenu(content)

  const chapitre = (c: ChapitreMemoire) => {
    const redigees = c.sections.filter((s) => texteDe(s))
    const ouverture = redigees.find((s) => s.ouvre)
    return (
      <section key={c.id} id={c.id}>
        <TitrePartie gestes={ouverture && gestes(ouverture)}>{c.lisible}</TitrePartie>
        {redigees.map((s) => {
          // La section qui ouvre le chapitre n'a pas de titre à elle : son texte vient droit sous celui du chapitre.
          if (s.ouvre) {
            return (
              <div key={s.cle} id={`sec-${s.cle}`} className="mt-6 scroll-mt-24">
                <LecteurMarkdown text={sansTitreRedit(texteDe(s) ?? '', c.lisible)} />
              </div>
            )
          }
          // Un seul titre par partie (jury, tour 3) : celui que le texte porte en première ligne, tel qu'il sera imprimé ; à
          // défaut, celui du plan. Les gestes gardent le nom du plan, celui du sommaire.
          const { titre, corps } = titreEnTete(texteDe(s) ?? '')
          return (
            <div key={s.cle} id={`sec-${s.cle}`} className="mt-8 scroll-mt-6">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                <h3 className="min-w-0 break-words font-memoire text-lg font-semibold text-fg">{titre ?? s.titre}</h3>
                {gestes(s)}
              </div>
              <LecteurMarkdown text={corps} />
            </div>
          )
        })}
      </section>
    )
  }

  return (
    <article ref={docRef} data-surface="" data-document-memoire="" className="min-w-0 rounded-carte border border-bord bg-surface-0 shadow-card">
      {/* 38rem moins les marges : 528 px de texte, soit 72 caractères environ en Newsreader 17 px (mesuré : 87 à 44rem) */}
      <div className="mx-auto w-full max-w-[38rem] space-y-12 px-5 py-8 sm:px-10 sm:py-12">
        <header className="border-b border-bord-2 pb-6">
          <p className="font-memoire text-xl font-semibold text-fg">Mémoire justificatif</p>
          <p className="mt-1 text-sm text-fg-2">{project.name}</p>
        </header>

        <section id="preambule">
          <TitrePartie>{preambule.titre ?? 'Préambule'}</TitrePartie>
          <div id="preambule-intro" />
          <div id="preambule-contexte" />
          <div className="mt-6"><LecteurMarkdown text={preambule.corps} /></div>
        </section>

        {chapitresDuContenu(content).map(chapitre)}

        {annexes.length > 0 && (
          <section id="annexes">
            <TitrePartie>Annexes</TitrePartie>
            {annexes.map(({ cle, titre }) => (
              <div key={cle} id={`annexe-${cle}`} className="mt-8 scroll-mt-6">
                <h3 className="mb-2 font-memoire text-lg font-semibold text-fg">{titre}</h3>
                <LecteurMarkdown text={texteDe({ part: 'partie_a', cle }) ?? ''} />
              </div>
            ))}
          </section>
        )}
      </div>
    </article>
  )
}

export default DocumentView
