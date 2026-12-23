import { useState, type ReactNode } from 'react'
import { useDropzone } from 'react-dropzone'
import EntreeFichier from '@/components/depot/EntreeFichier'
import { ZoneDepot } from '@/components/depot/ZoneDepot'
import CoquillePublique, { NavSite } from '@/components/public/CoquillePublique'
import { Bouton } from '@/components/ui/bouton'
import { Carte } from '@/components/ui/carte'
import { Message, type TonMessage } from '@/components/ui/message'
import { Page, TitreSection } from '@/components/ui/page'
import { lireMarque, type Verdict } from '@/lib/marqueIA'

const ACCEPTES = {
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': ['.docx'],
  'application/pdf': ['.pdf'],
}

const REPONSES: Record<Verdict, { ton: TonMessage; titre: string; suite: string }> = {
  marque: {
    ton: 'info', titre: 'Ce document porte la marque.',
    suite: 'Une partie de son contenu a été produite par une intelligence artificielle. La marque ne dit ni laquelle, ni avec quel outil.',
  },
  aucune: {
    ton: 'info', titre: 'Aucune marque dans ce document.',
    suite: 'Cela ne prouve pas qu’il a été écrit sans intelligence artificielle : la marque se perd quand le texte est recopié, ou le fichier converti par un autre logiciel.',
  },
  illisible: {
    ton: 'attention', titre: 'Ce fichier ne se lit pas.',
    suite: 'Choisissez un Word (.docx) ou un PDF qui s’ouvre sans mot de passe.',
  },
}

const FILIGRANE = 'https://support.claude.com/en/articles/16266773-how-claude-marks-ai-generated-content'
const DETAIL: readonly (readonly [string, ReactNode])[] = [
  ['Pourquoi une marque', 'Le règlement européen sur l’intelligence artificielle (2024/1689, article 50) demande aux outils de rédaction de marquer ce qu’ils produisent, dans une forme qu’un logiciel sait lire. Chaque mémoire technique préparé avec Synorix la porte.'],
  ['Ce qu’elle est', 'Une ligne dans les propriétés du fichier, tirée du vocabulaire public de l’IPTC. Elle ne se voit ni à l’écran ni à l’impression. Cette page reconnaît aussi celle qu’un autre outil écrit avec les mêmes mots.'],
  ['La lire dans Word', 'Fichier, Informations, Propriétés, Propriétés avancées, dernier onglet : la ligne « DigitalSourceType ».'],
  ['La lire dans un PDF', 'Dans ses métadonnées XMP, avec un outil libre comme ExifTool : la ligne « Digital Source Type ».'],
  ['Un texte recopié', <>Il perd cette marque. Anthropic, qui fournit le modèle, en met une autre dans les mots eux-mêmes : <a href={FILIGRANE} target="_blank" rel="noopener noreferrer" className="font-medium text-accent-text underline underline-offset-4">comment elle se vérifie</a> (page en anglais).</>],
]

/**
 * « Vérifier un document » : qui reçoit un mémoire peut savoir s'il contient du texte rédigé par une IA (règlement UE 2024/1689,
 * article 50 : une marque sans moyen de la lire ne suffit pas). Publique, sans compte ; le fichier est lu par le navigateur
 * (lib/marqueIA.ts) et ne part nulle part.
 */
export default function VerifierDocument() {
  const [lu, setLu] = useState<{ nom: string; verdict: Verdict } | null>(null)
  const [enCours, setEnCours] = useState(false)
  const verifier = async (fichier: File | undefined, refuse: File | undefined) => {
    if (!fichier) { if (refuse) setLu({ nom: refuse.name, verdict: 'illisible' }); return }
    setLu(null)
    setEnCours(true)
    setLu({ nom: fichier.name, verdict: await lireMarque(fichier) })
    setEnCours(false)
  }
  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop: (acceptes, refuses) => { void verifier(acceptes[0], refuses[0]?.file) }, accept: ACCEPTES, multiple: false, disabled: enCours,
  })
  const reponse = lu && REPONSES[lu.verdict]

  return (
    <CoquillePublique nav={<NavSite />}>
      <Page titre="Ce document a-t-il été rédigé avec une IA ?" sousTitre="La réponse se lit dans les propriétés du fichier, sur votre appareil. Il n’est envoyé nulle part.">
        <ZoneDepot
          racine={getRootProps()} entree={<EntreeFichier {...getInputProps()} />} survol={isDragActive} className="cursor-pointer"
          titre={isDragActive ? 'Lâchez le document ici' : (
            <>
              <span className="max-sm:hidden">Glissez ici le document à vérifier</span>
              <span className="sm:hidden">Choisissez le document à vérifier</span>
            </>
          )}
          bouton={<Bouton variante="principal" enCours={enCours} libelleEnCours="Vérification…">Choisir un fichier</Bouton>}
          formats="Word (.docx) ou PDF"
        />
        {reponse && (
          <Message ton={reponse.ton} titre={reponse.titre} className="mt-4">
            <p>{reponse.suite}</p>
            <p className="mt-1 break-words text-xs text-fg-3">Fichier : {lu.nom}</p>
          </Message>
        )}
        <TitreSection>La marque</TitreSection>
        <Carte sansMarge>
          <dl>
            {DETAIL.map(([terme, definition]) => (
              <div key={terme} className="grid gap-y-1 border-t border-bord py-4 first:border-t-0 md:grid-cols-3">
                <dt className="px-5 text-sm font-semibold text-fg sm:px-7">{terme}</dt>
                <dd className="max-w-[72ch] px-5 text-sm text-fg-2 sm:px-7 md:col-span-2">{definition}</dd>
              </div>
            ))}
          </dl>
        </Carte>
      </Page>
    </CoquillePublique>
  )
}
