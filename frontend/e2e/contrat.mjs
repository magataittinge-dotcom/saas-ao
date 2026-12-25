// Le contrat de mots du parcours : les seuls libellés écrits en dur dans le test, chacun UNE fois.
// Sources : frontend/src/components/project/StepProgress.tsx (STEPS), frontend/src/lib/intelligence/action.ts (actionEtape),
// frontend/src/lib/etatAO.ts (FERMES, vocabulaire A5), et les écrans d'étape (routes/project/Step*.tsx).
// Un mot qui change à l'écran sans changer ici fait échouer le test : c'est voulu.

/** Le fil des étapes : nom accessible de chaque rond (StepProgress.STEPS), dans l'ordre. */
export const FIL = ['Dépôt du dossier', 'Lots', 'Décider', 'Pièces', 'Plan', 'Rédiger', 'Export']
export const NOM_FIL = 'Étapes de l’appel d’offres'

/** Les verbes des étapes (action.ts / etatAO.ts / écrans). */
export const VERBES = {
  zoneDepot: 'DCE, dossier de l’acheteur',
  analyserLot: 'Analyser 1 lot',
  yAller: 'On y va',
  passerPieces: 'Passer aux pièces',
  reunir: 'Réunir les pièces',
  deposerFormulaire: 'Déposer le formulaire',
  validerPlan: 'Valider le plan',
  rediger: 'Rédiger le mémoire',
  passerExport: 'Passer à l’export',
  modifierTexte: 'Modifier le texte',
  sommaire: 'Sommaire',
  editeur: 'Modifier le mémoire',
  enregistre: 'Enregistré à',
  telecharger: 'Télécharger le dossier',
  depose: 'Je l’ai déposé',
  memoireWord: 'Mémoire en Word',
  dialogueStatut: 'Mettre à jour le statut',
  enregistrer: 'Enregistrer',
  relancer: 'Relancer',
}

/** Le titre (h1) de chaque écran. */
export const TITRES = {
  nouveau: 'Nouvel appel d’offres',
  depot: FIL[0],
  lots: FIL[1],
  decider: FIL[2],
  pieces: VERBES.reunir,
  plan: 'Plan du mémoire',
  rediger: VERBES.rediger,
  export: 'Export du dossier',
}

/** La cloche (NotificationBell) et le titre de la notification du mémoire (backend/routers/memoire.py). */
export const CLOCHE = { nom: 'Notifications', memoirePret: 'Mémoire technique prêt' }

/** La date de remise et sa correction (components/project/RemiseAO.tsx, components/common/DateDeRemise.tsx, lib/carteAO.ts). */
export const REMISE = {
  pastille: 'Remise dans ',
  modifier: 'Modifier la date de remise',
  date: 'Date de remise',
  heure: 'Heure (facultatif)',
  rappel: 'Le règlement indique le ',
  reprendre: 'Reprendre cette date',
  decision: 'Il reste ',
  calendrier: 'Rétro-planning',
}

/** Le titre du message d'un AO déposé (routes/Project.tsx). */
export const DEPOSE = 'Le dossier est déposé'

/** Le bouton de suite d'un écran : « Étape suivante : Lots » à l'ordinateur, « Suivant : Lots » dans la barre du bas au téléphone. */
export const SUITE = { ordinateur: 'Étape suivante : ', telephone: 'Suivant : ' }

/** L'écran Plan quand le règlement donne les chapitres du mémoire, et ceux que donne le règlement inventé (dce_invente.py). Sources :
 *  components/plan/{ChapitrePlan,AjouterPartie,ChangerDePlan,PartiePlanCarte}.tsx, routes/project/StepPlan.tsx. */
export const PLAN = {
  chapitres: ['Méthodologie', 'Moyens humains et matériels', 'Planning'],
  titreDuChapitre: 'Titre du chapitre ',
  ouverture: 'Texte du chapitre',
  nouvellePartie: 'Titre de la nouvelle partie',
  dansLeChapitre: 'Dans le chapitre',
  nouveauChapitre: 'Un nouveau chapitre, à la fin',
  ajouter: 'Ajouter',
  actions: 'Actions : ',
  monter: 'Monter',
  descendre: 'Descendre',
  supprimer: 'Supprimer',
  prendreHabituel: 'Prendre le plan habituel',
  suivreAcheteur: 'Suivre le plan de l’acheteur',
  partieA: 'Partie A — Présentation générale',
}

/** Une phrase du dossier, ouverte depuis l'écran qui la cite : un panneau à côté (ordinateur), une feuille du bas (téléphone). */
export const EXTRAIT = { voir: 'Voir dans le dossier', fermer: 'Fermer l’extrait du dossier', fermerTel: 'Fermer' }

/** La longueur du mémoire : celle que limite le règlement inventé (dce_invente.py), puis celle que l'entreprise lui préfère. */
export const LONGUEUR = {
  titre: 'Longueur du mémoire',
  champ: 'Pages au plus',
  duDossier: 'Le dossier limite le mémoire à 20 pages, hors page de garde et sommaire.',
  ignorer: 'Ne pas en tenir compte',
  ignoree: 'Vous ne retenez pas la limite du dossier : 20 pages, hors page de garde et sommaire.',
  reprendre: 'Reprendre celle du dossier',
  choisie: 'Vous demandez 12 pages au plus ; le dossier en admet 20, hors page de garde et sommaire.',
  piece: 'RC - Reglement de la consultation.pdf',
  passage: 'est limité à 20 pages, hors page de garde et sommaire',
  avantRedaction: 'Fixée dans votre plan, hors page de garde et sommaire',
  redige: 'pour 12 au plus dans votre plan, hors page de garde et sommaire.',
}

/** La partie du mémoire que le parcours ouvre depuis le sommaire (chapitre 2 du plan que donne le règlement inventé). */
export const PARTIE_OUVERTE = '2.1 Organigramme'

/** Les deux champs demandés avant la rédaction (FormulaireMemoire). */
export const CHAMPS_MEMOIRE = { ouvriers: 'Nombre d’ouvriers dédiés', delai: 'Délai estimé' }

/** La pièce jointe par le parcours (formulaire de l'acheteur, sans signature demandée). */
export const PIECE_JOINTE = 'Déclaration du candidat (DC2)'

// ── Le second parcours (e2e/parcours-2.mjs) : les mots en plus, chacun UNE fois ─────────────────────────────────────────
// Sources : components/project/VaultPickerModal.tsx, CandidatureSectionVault.tsx, PointsAEclaircir.tsx, FormulaireMemoire.tsx, LectureLots.tsx,
// components/vault/ClassifyDocumentModal.tsx, components/project/LigneARemplir.tsx, RetirerDepot.tsx, components/common/SubscriptionWall.tsx, MettreAJourStatut.tsx + lib/etatAO.ts (CHOIX, D16),
// routes/Dashboard.tsx (bilan), components/parametres/SuppressionCompte.tsx + lib/suppressionCompte.ts,
// backend/services/rate_limit.py (patienter), lib/repriseEnvoi.ts (repriseEnvoi), lib/depotDossier.ts (deuxLotsReperes,
// dejaAuDossier), lib/formatsDepot.ts (formatNonLu), components/depot/PiecesDeMemeNom.tsx (questionRemplacer, remplacerAncienne), components/project/LotOuvert.tsx
// (changerDeLot), lib/lotsSuivis.ts (états, finAnalyse, finRedaction, autreLot), lib/coutAnalyse.ts (lancerDeux, lancerUne),
// components/project/DossierModifie.tsx + lib/dossierModifie.ts (dossierChange, nouvelleVersion, pieceAjoutee, analyserDeNouveau),
// components/project/ChangementsAcheteur.tsx (changementsAcheteur), components/project/ListeDeFaits.tsx (voirDansLeDossier),
// components/project/source/{PanneauSource,VuesSource}.tsx (fermerExtrait, texteExact).
export const PARCOURS_2 = {
  choisirPiece: 'Choisir',
  remplacerPiece: 'Remplacer',
  remplacerLaPiece: 'Remplacer la pièce',
  indiquerDate: 'Indiquer la date',
  dateDeFin: 'Valable jusqu’au',
  dateIllisible: 'Vérifiez la date',
  enregistrer: 'Enregistrer',
  pretJusquAu: 'Prêt — valable jusqu’au ',
  dialogueCoffre: 'Choisir une pièce du coffre-fort',
  deposerAuCoffre: 'Déposer un nouveau fichier',
  pieceDuCoffre: 'Décennale',
  preparerQuestions: 'Préparer les questions',
  sourcePoint: 'Source : ',
  relancerRedaction: 'Relancer la rédaction',
  rienDecompte: 'Rien n’a été décompté',
  analyserLots: 'Analyser 2 lots',
  ouvrirLot: 'Ouvrir ce lot',
  trame: 'Télécharger la trame',
  deposerTableau: 'Déposer le tableau',
  tableauARemplir: 'À remplir',
  tableauVerifie: 'Rempli et vérifié',
  autresActions: 'Autres actions pour ',
  retirerDepot: 'Retirer le fichier déposé',
  retirer: 'Retirer',
  murAbonnement: 'Passez au niveau supérieur',
  votreOffre: 'Votre offre',
  passerA: 'Passer à ',
  remisePassee: 'La date de remise est passée',
  reportee: 'L’acheteur a reporté la date',
  nouvelleDate: 'Nouvelle date de remise',
  statut: 'Indiquer le résultat',
  gagne: 'Gagné',
  corrigerPerdu: 'Corriger : Perdu',
  corrigerResultat: 'Corriger le résultat',
  rechercheMesAO: 'Chercher et filtrer mes appels d’offres',
  menuAO: 'Autres actions pour « ',
  afficherTermines: 'Afficher',
  bilan: 'Taux de réussite',
  supprimerCompte: 'Supprimer mon compte',
  dialogueSuppression: 'Supprimer votre compte ?',
  suppressionImmediate: 'sont supprimés tout de suite',
  confirmerSuppression: 'Supprimer définitivement',
  annuler: 'Annuler',
  patienter: 'Trop de demandes à la suite. Réessayez dans une minute.',
  repriseEnvoi: 'L’envoi reprend dans',
  deuxLotsReperes: '2 lots repérés',
  ajouterFichiers: 'Ajouter des fichiers',
  dejaAuDossier: '2 fichiers n’ont pas été ajoutés',
  formatNonLu: 'ce format n’est pas lu',
  questionRemplacer: 'Remplacer l’ancienne pièce ?',
  remplacerAncienne: 'Remplacer l’ancienne',
  dossierChange: 'Le dossier a changé depuis l’analyse de ce lot',
  nouvelleVersion: 'Nouvelle version : ',
  pieceAjoutee: 'Pièce ajoutée : ',
  changementsAcheteur: 'Ce que l’acheteur a changé',
  voirDansLeDossier: EXTRAIT.voir,
  fermerExtrait: EXTRAIT.fermer,
  texteExact: 'Texte exact de la page 1 · ',
  dossierModifie: 'Dossier modifié',
  analyserDeNouveau: 'Analyser de nouveau',
  changerDeLot: 'changer de lot',
  passerAutreLot: 'Passer à un autre lot',
  lotAnalyse: 'Analysé',
  memoireRedige: 'Mémoire rédigé',
  analyseEnCours: 'analyse en cours',
  redactionEnCours: 'rédaction en cours',
  finAnalyse: 'L’analyse est terminée : ',
  finRedaction: 'Le mémoire est rédigé : ',
  autreLotOuvert: 'Un autre lot est maintenant ouvert : ',
  modificationsGardees: 'Vos dernières modifications du mémoire sont enregistrées.',
  autreLot: 'et 1 autre lot',
  dialogueCout: 'Lancer l’analyse de ce dossier ?',
  lancerDeux: 'Lancer (2 analyses)',
  lancerUne: 'Lancer (1 analyse)',
  attenteRedaction: 'Synorix rédige votre mémoire',
  synorixAnalyse: 'Synorix analyse « ',
  synorixRedige: 'Synorix rédige le mémoire de « ',
  titreDePartie: 'Titre de la partie',
}

/** Les titres (h1) des écrans en plus. */
export const TITRES_2 = { accueil: 'Bonjour', parametres: 'Paramètres' }
