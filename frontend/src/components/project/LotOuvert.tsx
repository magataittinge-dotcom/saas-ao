import { Check, ChevronDown, Plus } from 'lucide-react'
import { Link } from 'react-router-dom'
import { EtatDuLot } from '@/components/project/EtatDuLot'
import { Bouton } from '@/components/ui/bouton'
import { Menu, MenuContenu, MenuDeclencheur, MenuElement, MenuSeparateur, MenuTitre } from '@/components/ui/menu'
import { PastilleEtat } from '@/components/ui/pastille'
import { annoncer } from '@/components/ui/toast'
import { useOuvrirLot } from '@/hooks/useOuvrirLot'
import { etatAO } from '@/lib/etatAO'
import { piecesChangees } from '@/lib/dossierModifie'
import { ailleurs, autresLots, lotOuvert, nomDuLotOuvert, resteUnLot, TOUT_LE_DOSSIER } from '@/lib/lotsSuivis'
import type { Project } from '@/types'

/**
 * Le lot ouvert, dans la ligne de contexte d'un AO. Une entreprise qui répond à plusieurs lots passe ici de l'un à l'autre : son nom
 * ouvre la liste, avec où en est chacun. À côté, ce que Synorix fait d'un autre lot pendant ce temps.
 */
export function LotOuvert({ project }: { project: Project }) {
  const ouverture = useOuvrirLot(project)
  if (autresLots(project).length === 0) return <>{project.selected_lot_name}</>

  const ouvert = lotOuvert(project)
  const travail = ailleurs(project)
  const ouvrir = (lot: string) => {
    if (lot !== ouvert) ouverture.mutate(lot, { onError: () => annoncer('Ce lot ne s’est pas ouvert. Réessayez dans un instant.', 'erreur') })
  }
  return (
    // la pastille va à la ligne avec le nom, pas en retrait sous lui
    <span className="inline-flex max-w-full flex-wrap items-center gap-x-2">
      <Menu>
        <MenuDeclencheur asChild>
          <Bouton variante="lien" enCours={ouverture.isPending} className="shrink gap-1 whitespace-normal text-left [&_svg]:size-4">
            {nomDuLotOuvert(project)}
            <span className="sr-only">, changer de lot</span>
            <ChevronDown aria-hidden strokeWidth={1.75} />
          </Bouton>
        </MenuDeclencheur>
        <MenuContenu align="start" className="w-[min(24rem,calc(100vw-1.5rem))]">
          <MenuTitre>Vos lots</MenuTitre>
          {project.mes_lots?.map((lot) => (
            <MenuElement key={lot.id} aria-current={lot.id === ouvert || undefined} className="items-start py-2.5" onSelect={() => ouvrir(lot.id)}>
              <span aria-hidden className="grid h-5 w-4 shrink-0 place-items-center">{lot.id === ouvert && <Check size={16} strokeWidth={2} />}</span>
              <span className="grid min-w-0 gap-0.5">
                <span className="break-words">{lot.nom ?? TOUT_LE_DOSSIER}</span>
                <EtatDuLot lot={lot} modifie={piecesChangees(project, lot.id).length > 0} className="text-xs" />
              </span>
            </MenuElement>
          ))}
          {resteUnLot(project) && etatAO(project) === 'en_cours' && (
            <>
              <MenuSeparateur />
              <MenuElement asChild><Link to={`/projects/${project.id}/lots`}><Plus aria-hidden size={16} strokeWidth={1.75} />Analyser un autre lot</Link></MenuElement>
            </>
          )}
        </MenuContenu>
      </Menu>
      {travail && <PastilleEtat sens={travail.sens}>{travail.texte}</PastilleEtat>}
    </span>
  )
}
