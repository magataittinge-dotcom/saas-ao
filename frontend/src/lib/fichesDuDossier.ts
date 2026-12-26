// Les pièces demandées auxquelles une fiche de « Mon entreprise » répond : elle se joint d'un geste, sans fichier à fabriquer.
// Côté serveur : `services/fiches_jointes.FICHES` (tests/test_fiches_jointes.py compare les deux listes).

import type { RubriqueFiche } from '@/lib/fiche'

export interface FicheDuDossier { rubrique: RubriqueFiche; nom: string; contenu: string }

const MOYENS: FicheDuDossier = {
  rubrique: 'moyens', nom: 'Fiche des moyens humains et matériels', contenu: 'Vos effectifs, votre matériel, vos véhicules et vos habilitations.',
}

const FICHES: Record<string, FicheDuDossier> = {
  effectifs: MOYENS,
  moyens_materiels: MOYENS,
  chiffre_affaires: { rubrique: 'identite', nom: 'Fiche d’identité de l’entreprise', contenu: 'Votre chiffre d’affaires et votre effectif moyen, par exercice.' },
  attestation_travaux: { rubrique: 'certifications', nom: 'Fiche des références et certifications', contenu: 'Vos chantiers, avec leur montant et leur date, et vos qualifications.' },
}

export const ficheDuDossier = (typeDemande: string | undefined): FicheDuDossier | undefined => FICHES[typeDemande ?? '']
