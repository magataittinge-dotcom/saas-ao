import { useId, type FormEvent } from 'react'
import { Bouton } from '@/components/ui/bouton'
import { ZoneTexte } from '@/components/ui/champ'
import { Message } from '@/components/ui/message'
import { espacesFr } from '@/lib/espacesFr'
import { reponsesDonnees, type InformationDemandee, type Reponses } from '@/lib/informationsMemoire'

/** Ce que l'écran tient pour ce formulaire : la saisie survit à la fermeture du tiroir. */
export interface SaisieInformations {
  reponses: Reponses
  onChange: (reponses: Reponses) => void
  onReporter: () => void
  enCours: boolean
  erreur: string | null
}

/**
 * Ce que le mémoire attend de l'entreprise : chaque information se donne une fois, Synorix la reporte dans tous les passages qui
 * l'attendent. « Aller à » mène au passage, pour répondre en voyant la phrase.
 */
export default function InformationsACompleter({ informations, saisie, onAller }: {
  informations: InformationDemandee[]
  saisie: SaisieInformations
  onAller: (ancre: string) => void
}) {
  const id = useId()
  const pretes = reponsesDonnees(informations, saisie.reponses).length
  const reporter = (e: FormEvent) => { e.preventDefault(); saisie.onReporter() }
  return (
    <form onSubmit={reporter} data-informations-memoire="" className="mt-2">
      <p className="text-xs text-fg-3">Donnez chaque information une fois&nbsp;: elle se reporte dans tous les passages qui l’attendent.</p>
      <ul className="mt-2">
        {informations.map((l, i) => (
          <li key={l.information} className="border-t border-bord py-3" data-ligne="a_completer">
            <label htmlFor={`${id}-${i}`} className="block break-words text-sm font-medium text-fg">{espacesFr(l.texte)}</label>
            <ZoneTexte
              id={`${id}-${i}`} rows={1} maxLength={2000} className="mt-1.5 min-h-11 [field-sizing:content]" aria-describedby={`${id}-${i}-ou`}
              value={saisie.reponses[l.information] ?? ''}
              onChange={(e) => saisie.onChange({ ...saisie.reponses, [l.information]: e.target.value })}
            />
            <p id={`${id}-${i}-ou`} className="mt-1 flex flex-wrap items-center gap-x-3 text-xs text-fg-3">
              <span>{l.nombre && l.nombre > 1 ? `${l.nombre} passages\u00a0:` : '1 passage\u00a0:'}</span>
              {l.places.map((p) => p.section && (
                <Bouton key={p.ancre} variante="lien" onClick={() => onAller(p.ancre)} className="h-auto min-h-9 min-w-0 shrink whitespace-normal text-left text-xs">{p.section}</Bouton>
              ))}
            </p>
          </li>
        ))}
      </ul>
      {saisie.erreur && <Message ton="erreur" className="mb-3">{saisie.erreur}</Message>}
      <Bouton type="submit" disabled={pretes === 0} enCours={saisie.enCours} libelleEnCours="Report en cours…">
        {pretes > 1 ? `Reporter les ${pretes} réponses` : 'Reporter dans le mémoire'}
      </Bouton>
    </form>
  )
}
