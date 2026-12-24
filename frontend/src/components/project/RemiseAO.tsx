import { useState } from 'react'
import { Pencil } from 'lucide-react'
import { ModifierDateRemise } from '@/components/common/DateDeRemise'
import { Bouton, BoutonIcone } from '@/components/ui/bouton'
import { Infobulle } from '@/components/ui/infobulle'
import { PastilleEtat } from '@/components/ui/pastille'
import { dossierLu } from '@/lib/dossierLu'
import { lectureAO } from '@/lib/etatAO'
import { libelleRemise } from '@/lib/intelligence/action'
import { niveauRemise, quandCourt } from '@/lib/mesAO'
import type { Project } from '@/types'

/**
 * La remise, dans la ligne de contexte d'un AO : la pastille dit la date et ce qui reste, le crayon la corrige (l'acheteur l'a
 * reportée). Un dossier lu qui ne donne pas de date : c'est à l'utilisateur de la dire, sinon rien ne l'alerte.
 * Une seule alerte de date (jury, tour 1 : la remise passée était dite deux fois, pastille rouge ET bandeau) : une remise
 * passée est dite par le bandeau de la page, avec la date et la seule action permise ; ici, rien.
 */
export function RemiseAO({ projet }: { projet: Project }) {
  const [ouvert, setOuvert] = useState(false)
  const { etat, echeance } = lectureAO(projet)
  if (etat === 'a_mettre_a_jour') return null
  const enCours = etat === 'en_cours'
  const niveau = niveauRemise(projet)
  const quand = quandCourt(projet)
  return (
    <>
      {echeance.etat !== 'sans_date' ? (
        <div className="flex min-w-0 items-center gap-1">
          <PastilleEtat sens={!enCours || niveau === 'neutre' ? 'gris' : niveau} icone={!enCours || niveau === 'neutre' ? null : undefined}
            // une phrase, pas un nombre isolé : chiffres proportionnels (jury, tour 3 : « Remise dans 2 1 jours · … 1 4 h »)
            className="![font-variant-numeric:proportional-nums]">
            {libelleRemise(echeance)}{quand ? ` · ${quand}` : ''}
          </PastilleEtat>
          {/* 44 px de cible, sans épaissir la ligne */}
          {enCours && (
            <Infobulle texte="Modifier la date de remise">
              <BoutonIcone libelle="Modifier la date de remise" className="-my-2.5 [&_svg]:size-4" onClick={() => setOuvert(true)}><Pencil aria-hidden strokeWidth={1.75} /></BoutonIcone>
            </Infobulle>
          )}
        </div>
      ) : enCours && dossierLu(projet) && <Bouton variante="lien" onClick={() => setOuvert(true)}>Indiquer la date de remise</Bouton>}
      {enCours && <ModifierDateRemise projet={projet} ouvert={ouvert} onOuvert={setOuvert} />}
    </>
  )
}
