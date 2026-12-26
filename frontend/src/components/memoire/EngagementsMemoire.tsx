import { Bouton } from '@/components/ui/bouton'
import { espacesFr } from '@/lib/espacesFr'
import type { Engagement } from '@/lib/relectureMemoire'

/**
 * Ce que le mémoire promet de lui-même : « contrôle de la clôture chaque soir », « intervention sous 4 heures ». Retenue, l'offre s'exige ;
 * l'entreprise garde ce qu'elle tiendra. Ce n'est pas un point à reprendre : une promesse tenable peut rester. Aucune : rien.
 */
export default function EngagementsMemoire({ engagements, onAller }: { engagements: Engagement[] | undefined; onAller: (ancre: string) => void }) {
  if (!engagements?.length) return null
  return (
    <section data-engagements-memoire="" className="border-t border-bord pt-4">
      <h3 className="text-sm font-semibold text-fg">Vos engagements, à confirmer</h3>
      <p className="mt-0.5 text-xs text-fg-3">
        Ces délais, ces fréquences et ces taux ne viennent ni du dossier ni de votre profil. Gardez ceux que vous tiendrez&nbsp;: l’acheteur peut les exiger.
      </p>
      <ul className="mt-3">
        {engagements.map((e, i) => (
          <li key={i} className="border-t border-bord py-3">
            <p className="break-words text-sm font-medium text-fg">{espacesFr(e.texte)}</p>
            {e.section && (
              <Bouton variante="lien" onClick={() => onAller(e.ancre)} className="h-auto min-h-9 min-w-0 shrink whitespace-normal text-left">Aller à&nbsp;: {e.section}</Bouton>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}
