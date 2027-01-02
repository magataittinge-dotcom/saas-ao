"""Comment un acheteur annonce le contenu du mémoire technique : textes INVENTÉS, aux formes relevées dans de vrais dossiers.

``ANNONCES`` : (nom, texte, parties attendues ; None = rien ne doit être lu). ``SILENCES`` : (nom, texte) où rien ne doit être lu.
``PHRASES_SANS_CONTENU`` : des phrases qui parlent du mémoire sans dire son contenu, à faire suivre d'une liste du métier.
``CADRES`` : (nom, texte du cadre de mémoire, rubriques attendues avec leur numéro).
"""
ANNONCES = [
    ('deux annonces à la suite, puces rondes écrites « o »', (
         'Au projet de marché sera joint le mémoire justificatif et explicatif comportant, à minima, le/les \ndocument(s) suivant(s) : \n'
         'Le mémoire technique décrivant : \no Les moyens humains et matériels dédiés à la halle ; \n'
         'o Le planning et le phasage des travaux ; \no La méthodologie, les accès et le stockage ; \n'
         'o La présentation des fiches techniques des enduits ; \nLe Plan d’Actions Environnementale (PAE) \n'
         'Cadre de réponse en annexe du RC à compléter pour chaque item. \n'),
     ['Les moyens humains et matériels dédiés à la halle', 'Le planning et le phasage des travaux', 'La méthodologie, les accès et le stockage',
      'La présentation des fiches techniques des enduits']),
    ('comprendra, tirets', (
         "Le mémoire technique comprendra :\n- la présentation de l'entreprise ;\n- les moyens humains affectés au chantier ;\n"
         '- le planning.\nArticle 7. Jugement'),
     ["La présentation de l'entreprise", 'Les moyens humains affectés au chantier', 'Le planning']),
    ('comprenant', (
         "Un mémoire technique comprenant :\n• La méthodologie d'exécution\n• Les moyens matériels\n• Le calendrier détaillé\n"
         'Le candidat remet aussi son RIB.'),
     ["La méthodologie d'exécution", 'Les moyens matériels', 'Le calendrier détaillé']),
    ('détaillera les éléments suivants, tableau étroit', (
         'Le mémoire technique \nTrame remise par la mairie, où le \ncandidat détaillera les éléments suivants : \n'
         "- Mode opératoire retenu pour la conduite \nde l’opération \n- Moyens humains et matériels réservés à \nl'opération \n"
         "- Durée d'exécution \nLe calendrier proposé \nProposition de calendrier à partir du calendrier \nprévisionnel \n"),
     ['Mode opératoire retenu pour la conduite de l’opération', "Moyens humains et matériels réservés à l'opération", "Durée d'exécution"]),
    ('avec, entre autres, notes en points', (
         'Le candidat remettra un Mémoire Technique détaillé, propre au chantier et conforme au cahier des charges avec, \n'
         'en autre:\n- Les moyens humains et matériels réservés à la réalisation des travaux, avec qualifications et CV \n'
         'des intervenants (10 points)\n- La méthodologie de chantier (10 points)\n'
         '- La présentation d’une liste de réalisations, livrées ou en cours, sur des bâtiments comparables précisant \n'
         'la surface; la date et le nom du destinataire, avec des attestations de bonne fin pour les plus \nrécentes. (10 points)\n'
         '- Mesures prises pour l’hygiène et la sécurité des ouvriers (10 points)\n'
         '- Le calendrier prévisionnel des interventions. (5 points)\nLe mémoire technique est limité à 20 pages.\n'),
     ['Les moyens humains et matériels réservés à la réalisation des travaux, avec qualifications et CV des intervenants',
      'La méthodologie de chantier',
      'La présentation d’une liste de réalisations, livrées ou en cours, sur des bâtiments comparables précisant la surface; la date et le nom du destinataire, avec…',
      'Mesures prises pour l’hygiène et la sécurité des ouvriers',
      'Le calendrier prévisionnel des interventions']),
    ('à ce document seront joints, tiret seul sur sa ligne', (
         "-\n Un mémoire technique exposant les dispositions que l'entreprise entend prendre pour mener \nles travaux. \n"
         'A ce document seront joints des documents explicatifs, notamment : \n-\n'
         " Des schémas d'ensemble et de détail illustrant la proposition. \n-\n"
         " Des précisions sur l'origine des principales fournitures et, le cas échéant, les \ncoordonnées des fabricants retenus. \n"
         '-\n Un compte rendu établi après la reconnaissance du chantier. \n-\n Un programme des travaux donnant la durée des \n'
         'grandes phases du chantier. \nLa signature des documents n’est pas demandée au dépôt des plis (candidature \net offre). \n'
         '10. ARTICLE 9 – JUGEMENT DES CANDIDATURES ET DES OFFRES : \n'),
     ["Des précisions sur l'origine des principales fournitures et, le cas échéant, les coordonnées des fabricants retenus",
      'Un compte rendu établi après la reconnaissance du chantier',
      'Un programme des travaux donnant la durée des grandes phases du chantier']),
    ('en particulier, il devra être joint', (
         "- Un mémoire technique sur les dispositions que l'entreprise entend prendre pour les travaux. Ce document comprendra toutes explications utiles de l'entreprise. En particulier, il devra être joint :\n"
         "- un programme des travaux ;\n- des précisions sur les procédés d'exécution retenus ;\n"
         '- une note sur les principales mesures de sécurité.\nArticle 6 - Jugement des offres'),
     ['Un programme des travaux', "Des précisions sur les procédés d'exécution retenus", 'Une note sur les principales mesures de sécurité']),
    ('ce mémoire comprendra, deux phrases', (
         'Le candidat remettra un mémoire technique propre au chantier. Ce mémoire comprendra :\n1. Organisation du chantier\n'
         '2. Moyens humains\n3. Gestion des déchets\nArticle 7'),
     ['Organisation du chantier', 'Moyens humains', 'Gestion des déchets']),
    ('il précisera', (
         "Un mémoire technique sera joint à l'offre. Il précisera notamment :\n- les moyens en personnel ;\n"
         '- les fiches techniques des produits.\n'),
     ['Les moyens en personnel', 'Les fiches techniques des produits']),
    ('plan suivant, numéros', (
         "Le mémoire technique respectera impérativement le plan suivant :\n1 - Présentation de l'équipe dédiée\n"
         '2 - Méthodologie de réalisation\n3 - Planning détaillé\n4 - Démarche environnementale\n\nARTICLE 8 - NEGOCIATION\n'),
     ["Présentation de l'équipe dédiée", 'Méthodologie de réalisation', 'Planning détaillé', 'Démarche environnementale']),
    ('organisé comme suit, lettres', (
         'Le mémoire technique sera organisé comme suit :\na) Organisation du chantier\nb) Moyens humains et matériels\n'
         'c) Hygiène et sécurité\nLes variantes sont interdites.'),
     ['Organisation du chantier', 'Moyens humains et matériels', 'Hygiène et sécurité']),
    ('dans lequel il précisera', (
         'Les candidats produiront un mémoire technique dans lequel ils préciseront :\n– la composition de l’équipe ;\n'
         '– le phasage des travaux ;\n– la gestion des nuisances.\n'),
     ['La composition de l’équipe', 'Le phasage des travaux', 'La gestion des nuisances']),
    ('devront figurer dans le mémoire', (
         "Devront figurer dans le mémoire technique :\n- l'organigramme du chantier,\n- la liste du matériel,\n"
         "- le plan d'installation de chantier.\n"),
     ["L'organigramme du chantier", 'La liste du matériel', "Le plan d'installation de chantier"]),
    ('le candidat détaillera dans son mémoire', (
         'Le candidat détaillera dans son mémoire technique les points suivants :\n- Les effectifs ;\n- Les modes opératoires ;\n'
         '- Les mesures de tri des déchets.\n'),
     ['Les effectifs', 'Les modes opératoires', 'Les mesures de tri des déchets']),
    ('dans son mémoire technique, le candidat', 'Dans son mémoire technique, le candidat devra présenter :\n- son organisation ;\n- ses références similaires ;\n',
     ['Son organisation', 'Ses références similaires']),
    ('contenu du mémoire, titre sans deux-points', 'CONTENU DU MEMOIRE TECHNIQUE\n1. Moyens humains\n2. Moyens matériels\n3. Méthodologie\n4. Planning\nARTICLE 6 – SELECTION',
     ['Moyens humains', 'Moyens matériels', 'Méthodologie', 'Planning']),
    ('trame du mémoire technique :', "Trame du mémoire technique :\nI. Présentation de l'entreprise\nII. Méthodologie\nIII. Planning\nArticle 8",
     ["Présentation de l'entreprise", 'Méthodologie', 'Planning']),
    ('mémoire technique : puis tirets', (
         "Pièces de l'offre :\n1. Acte d'engagement\n2. Mémoire technique :\n   - organisation du chantier\n   - moyens humains\n"
         '   - fiches techniques des matériaux\n3. DPGF\n'),
     ['Organisation du chantier', 'Moyens humains', 'Fiches techniques des matériaux']),
    ('mémoire technique : points-virgules dans la phrase', (
         'Le mémoire technique comportera : la présentation des équipes ; le mode opératoire ; les fiches techniques des matériaux. Il sera signé.'),
     ['La présentation des équipes', 'Le mode opératoire', 'Les fiches techniques des matériaux']),
    ('virgules et déterminants', (
         "Le mémoire technique devra comporter : les moyens humains et matériels, la méthodologie d'exécution, le planning et la gestion des déchets."),
     ['Les moyens humains et matériels', "La méthodologie d'exécution", 'Le planning', 'La gestion des déchets']),
    ('lettres dans la phrase', 'Le mémoire technique devra comporter : a) un planning détaillé ; b) la liste du matériel ; c) les références.',
     ['Un planning détaillé', 'La liste du matériel', 'Les références']),
    ('numéros dans la phrase', (
         'Le mémoire technique comportera les chapitres suivants : 1) moyens humains 2) moyens matériels 3) mode opératoire 4) planning.'),
     ['Moyens humains', 'Moyens matériels', 'Mode opératoire', 'Planning']),
    ('sous-tirets', (
         "Le mémoire technique comprendra :\n- Moyens humains :\n  o organigramme\n  o CV de l'encadrement\n- Moyens matériels\n"
         '- Méthodologie :\n  o phasage\n  o contrôles\n- Planning\nARTICLE 9'),
     ['Moyens humains', 'Moyens matériels', 'Méthodologie', 'Planning']),
    ('numéros et texte dessous', (
         'Le mémoire technique sera établi selon le plan ci-dessous :\n1. Méthodologie\n'
         'Le candidat décrit ici ses modes opératoires et le phasage des travaux.\n2. Moyens humains\nLe candidat joint les CV.\n'
         '3. Environnement\nLe candidat décrit le tri des déchets.\nARTICLE 9 – RECOURS'),
     ['Méthodologie', 'Moyens humains', 'Environnement']),
    ('coupé par une page', (
         'Le mémoire technique comprendra :\n- la méthodologie ;\n- les moyens humains ;\n\n\n'
         'Commune de Trifouillis – RC – page 6 sur 12\n- le planning ;\n- la gestion des déchets.\nARTICLE 7'),
     ['La méthodologie', 'Les moyens humains', 'Le planning', 'La gestion des déchets']),
    ('pour cent', (
         'Le mémoire technique traitera les thèmes suivants :\n- Organisation du chantier (20 %)\n- Hygiène et sécurité : 10 points\n'
         '- Développement durable / 5 pts\n'),
     ['Organisation du chantier', 'Hygiène et sécurité', 'Développement durable']),
    ('note méthodologique', (
         'Une note méthodologique (10 pages maximum) détaillant :\n- la compréhension du besoin ;\n- la démarche proposée ;\n'
         '- le calendrier.\n'),
     ['La compréhension du besoin', 'La démarche proposée', 'Le calendrier']),
    ('parenthèse', (
         "Le mémoire technique exposant les dispositions que prévoit l'entreprise pour \n"
         "réussir le chantier. Ce document servira à l'analyse du critère technique de l'offre. \n"
         '(Organisation du chantier, méthodologie et délais prévus pour ces travaux. \n'
         'Moyens humains, matériels et références. Précautions prises pour travaux en site occupé).\nOui \n'),
     ['Organisation du chantier',
      'Méthodologie et délais prévus pour ces travaux',
      'Moyens humains',
      'Matériels et références',
      'Précautions prises pour travaux en site occupé']),
    ('parenthèse courte', '- Un mémoire technique (moyens humains et matériels, méthodologie, planning, gestion des déchets) ;\n- La DPGF ;',
     ['Moyens humains et matériels', 'Méthodologie', 'Planning', 'Gestion des déchets']),
    ('dont le contenu est le suivant', 'Un mémoire technique dont le contenu est le suivant :\n➢ Moyens humains\n➢ Moyens matériels\n➢ Provenance des matériaux\n',
     ['Moyens humains', 'Moyens matériels', 'Provenance des matériaux']),
    ('doit traiter de, rubriques', 'Le mémoire technique doit impérativement reprendre les rubriques ci-après :\n1/ Moyens humains\n2/ Moyens matériels\n3/ Délais\n',
     ['Moyens humains', 'Moyens matériels', 'Délais']),
    ("s'articulera", (
         'Le mémoire technique s’articulera autour des chapitres suivants :\n▪ Compréhension du chantier\n▪ Phasage\n'
         '▪ Réception et levée des réserves\n'),
     ['Compréhension du chantier', 'Phasage', 'Réception et levée des réserves']),
    ('où seront précisés', 'Un mémoire technique où seront précisés :\n- les délais ;\n- les moyens.\n',
     ['Les délais', 'Les moyens']),
    ('au titre du mémoire', 'Au titre du mémoire technique, le candidat fournira :\n- un organigramme nominatif ;\n- un planning par tâche ;\n',
     ['Un organigramme nominatif', 'Un planning par tâche']),
    ("exigence de l'IA", "Le mémoire technique devra présenter : l'organisation du chantier ; les moyens humains ; le planning prévisionnel",
     ["L'organisation du chantier", 'Les moyens humains', 'Le planning prévisionnel']),
    ('mémoire coupé en fin de ligne', 'Le mémoire\ntechnique devra\ncomporter les éléments\nsuivants :\n- moyens\nhumains ;\n- moyens\nmatériels.\n',
     ['Moyens humains', 'Moyens matériels']),
    ("sigle au début d'une ligne pliée", (
         'Le mémoire technique comprendra les éléments suivants, dans cet ordre et sans dépasser vingt pages :\n'
         '- la gestion des déchets du chantier, leur tri, leur évacuation et la traçabilité assurée par les bordereaux\n'
         "BSDD et BSDA remis au maître d'œuvre ;\n- le planning.\n"),
     ['La gestion des déchets du chantier, leur tri, leur évacuation et la traçabilité assurée par les bordereaux BSDD et BSDA remis au maître d\'œuvre', 'Le planning']),
    ('phrase après une ligne pleine', (
         'Le mémoire technique comprendra les éléments suivants, dans cet ordre :\n'
         '- la liste du matériel affecté au présent lot avec ses principales caractéristiques\n'
         'Le candidat veille à la concision de son document.\n- signature\n'),
     None),
    ('chapitre, sous-chapitres 1.1', (
         'Le mémoire technique suivra le plan suivant :\n1. Moyens\n1.1 Moyens humains\n1.2 Moyens matériels\n2. Méthodologie\n'
         '2.1 Phasage\n2.2 Contrôles\n3. Planning\nArticle 8'),
     ['Moyens', 'Méthodologie', 'Planning']),
    ('moyens en phase d’exécution', (
         "Un mémoire technique décrivant les moyens mis en œuvre en phase d'exécution et comprenant :\n- les moyens humains ;\n"
         '- le planning.\n'),
     ['Les moyens humains', 'Le planning']),
    ('le candidat parle du démarrage', (
         "Le candidat dira ce qu'il fait avant le démarrage des travaux dans un mémoire technique comprenant :\n- les moyens humains ;\n"
         '- le planning.\n'),
     ['Les moyens humains', 'Le planning']),
    ('exigence sans deux-points', 'Le mémoire technique doit comporter les moyens humains, les moyens matériels, le planning et la gestion des déchets.',
     ['Les moyens humains', 'Les moyens matériels', 'Le planning', 'La gestion des déchets']),
]

SILENCES = [
    ('critères', (
         'Critères de jugement :\n1. Prix : 40 %\n'
         '2. Valeur technique appréciée au vu du mémoire technique selon les critères suivants :\n- Moyens humains : 20 %\n'
         '- Délai : 10 %\n')),
    ('barème', 'Le mémoire technique sera noté de la façon suivante :\n- très satisfaisant : 5\n- satisfaisant : 4\n- insuffisant : 1\n'),
    ('note technique calculée', 'La note technique est calculée comme suit :\n- 10 : très bien\n- 5 : moyen\n'),
    ("pièces de l'offre", "Le dossier comprend :\n- l'acte d'engagement ;\n- le mémoire technique ;\n- la DPGF.\n"),
    ('mémoire dans une liste', 'Pièces contractuelles : le CCAP, le CCTP, le mémoire technique du titulaire ; le planning ; le CCAG travaux.'),
    ('pièces après le mémoire', "L'offre comprend l'acte d'engagement, le mémoire technique, la DPGF. Les pièces de candidature comprennent :\n- DC1\n- DC2\n"),
    ('offre technique, pièces', "L'offre technique comprend :\n- l'acte d'engagement ;\n- le mémoire technique ;\n- le CCAP signé.\n"),
    ('format', 'Le mémoire technique sera remis au format suivant :\n- PDF\n- Word\n'),
    ('nommage', 'Les fichiers seront nommés comme suit : Mémoire technique : MT_entreprise.pdf ; Planning : PL_entreprise.pdf'),
    ('sans liste', 'Le mémoire technique comprendra tout élément utile. Article 7 : jugement.'),
    ('vague', 'Le mémoire technique comprendra des éléments.'),
    ('mémoires en justice', "Les mémoires doivent être présentés soit par un avocat, soit par un avocat au Conseil d'Etat : la requête ; les pièces."),
    ('pour mémoire', 'Pour mémoire, le lot comprend :\n- la dépose ;\n- la repose ;\n'),
    ('mémoire de travaux', 'Le mémoire des travaux comprendra :\n- les quantités ;\n- les prix ;\n'),
    ('rejet', "Mémoire technique obligatoire. Il sera rejeté :\n- s'il dépasse 20 pages ;\n- s'il n'est pas signé.\n"),
    ('critère au titre', 'Critère n°2 – Mémoire technique (40 points) :\n- Moyens humains : 20 points\n- Méthodologie : 20 points\n'),
    ('mise en forme', 'Le mémoire technique respectera les règles suivantes :\n- 20 pages maximum ;\n- police Arial 11 ;\n- format A4.\n'),
    ('dates', 'Le candidat remet son mémoire technique avant les dates suivantes :\n- 12 mars ;\n- 14 mars ;\n'),
    ('titulaire', (
         "Le mémoire technique du titulaire est contractuel. Le titulaire devra fournir avant travaux :\n- les plans d'exécution ;\n"
         '- le PPSPS ;\n')),
    ('dossier de consultation', 'Le dossier de consultation comprend le cadre de mémoire technique et les pièces suivantes :\n- le CCTP ;\n- le CCAP ;\n'),
    ('mémoire en réclamation', 'Le mémoire en réclamation comporte :\n- les motifs du différend ;\n- le montant réclamé ;\n'),
    ('plans d’exécution, titre du CCTP', (
         "1.2.3. Etablissement des plans d'exécution, fiches techniques, notes méthodologiques et présentation des échantillons \n"
         "Les plans d'exécution comprennent notamment :\n- le ferraillage des ouvrages en béton ;\n- le phasage des travaux ;\n")),
    ('notes au visa, avant le démarrage', (
         '1.2.3.4. Notes méthodologiques \nL’Entrepreneur établit et soumet au visa de la MOE, avant le démarrage des travaux \n'
         'concernés, des notes méthodologiques décrivant notamment : \n• Le mode opératoire et les moyens humains ; \n'
         '• Le phasage des interventions ; \n• La gestion des déchets. \n')),
    ('notes de la période de préparation, phrase suivante', (
         "Pendant la période de préparation, l'entreprise remet une note méthodologique. Cette note comprendra :\n- les moyens humains ;\n"
         '- le phasage des travaux.\n')),
    ('notice due à la réception', (
         "Le constructeur fournit au maître d'ouvrage, au plus tard à la réception des travaux, une notice technique indiquant les dispositifs, les protections "
         "ainsi que les références et caractéristiques des matériaux mis en œuvre.\n")),
    ('notes au visa, entre parenthèses', (
         "L'entreprise remet pour visa une note méthodologique (moyens humains, phasage des travaux, gestion des déchets).\n")),
    ('sommaire', 'ARTICLE 5. MEMOIRE TECHNIQUE .......... 7\nARTICLE 6. JUGEMENT .......... 8\nARTICLE 7. NEGOCIATION .......... 9\n'),
]

PHRASES_SANS_CONTENU = [
    'Les offres sont jugées au vu du mémoire technique selon les critères suivants :',
    'Le mémoire technique sera noté selon les critères suivants :',
    'Critère 2 : valeur technique (60 %), jugée sur le mémoire technique :',
    'Le mémoire technique est noté sur 60 points répartis comme suit :',
    'Critère valeur technique noté sur 60 au vu du mémoire technique, décomposé comme suit :',
    'La valeur technique, appréciée à partir du mémoire technique, comprend les sous-critères suivants :',
    'Un mémoire technique et les pièces suivantes :',
    'Un mémoire technique ainsi que les éléments suivants :',
    'Le mémoire technique sera remis avec les pièces suivantes :',
    'Le mémoire technique étant contractuel, le titulaire devra fournir pendant la période de préparation :',
    "Conformément à son mémoire technique, l'entreprise fournira :",
    'En complément du mémoire technique, le candidat remettra les documents suivants :',
    'Outre le mémoire technique, le candidat devra fournir :',
    'Le mémoire technique ne devra pas comporter :',
    'Le mémoire technique ne doit en aucun cas contenir les éléments suivants :',
    'Le mémoire technique comprendra 20 pages maximum, hors :',
    'Un mémoire technique est demandé. Les travaux comprennent :',
    '5.2 – Mémoire technique\nLes travaux comprennent :',
    '5.2 – Mémoire technique\nLes offres comprendront :',
    "Le mémoire technique est contractuel. En cas de contradiction prévaudront dans l'ordre :",
    'Le candidat remettra un mémoire technique. Il fournira également :',
    "Le candidat remettra un mémoire technique. Le maître d'œuvre assure les missions suivantes :",
    "Après analyse du mémoire technique, le maître d'ouvrage pourra faire préciser :",
    'Les mémoires en défense devront comporter :',
    'Le mémoire des travaux comprendra :',
    'Pour mémoire, le présent lot comprend :',
    'La note technique est obtenue en additionnant les points suivants :',
    "L'offre technique est notée sur 60 points selon les éléments suivants :",
    'Le mémoire technique ne sera pas noté. Le critère prix comprend :',
    'Le mémoire en réclamation devra préciser :',
    "Le mémoire technique est joint à l'offre. Le présent marché comporte les prestations suivantes :",
    "Pièces de l'offre : acte d'engagement, mémoire technique, DPGF. Le dossier d'exécution comprendra :",
]

CADRES = [
    ('tapé à la main, consignes et tirets', (
         'REFECTION DE LA SALLE DES FETES\n12 rue des Lilas à Trifouillis\nMEMOIRE TECHNIQUE\nLot n°\nIntitulé du lot\nNom du candidat\n'
         '1 – Mode opératoire et conduite du chantier\n'
         'L’entreprise exposera son mode opératoire et la façon dont elle interviendra dans un bâtiment ouvert au public.\n'
         '- Analyse des contraintes et difficultés du site\n- Analyse du calendrier prévisionnel\n'
         '- Analyse des risques pour la sécurité du chantier et réponses apportées.\n2 - Moyens humains et matériel\n'
         "L’entreprise donnera le nombre de compagnons et le matériel qu'elle réserve à ce chantier\n"
         '3 – Planning des travaux (tenue ou réduction des délais)\n'
         'L’entreprise dira si elle tient le planning ou si elle propose de réduire le délai'),
     [('1', 'Mode opératoire et conduite du chantier'),
      ('2', 'Moyens humains et matériel'),
      ('3', 'Planning des travaux (tenue ou réduction des délais)')]),
    ('canevas à trois niveaux, trous dans les numéros', (
         "MODELE DE MEMOIRE TECHNIQUE\nMode d'emploi\nCe document aide à rédiger.\nTRAME DE MEMOIRE TECHNIQUE\n"
         '1 – MOYENS HUMAINS ET MATÉRIELS RÉSERVÉS AU CHANTIER\n1.1 – Moyens humains\n1.1.1. Organigramme avec le rôle de chacun\n'
         '1.1.2. Nombre de personnes présentes sur le chantier\nConducteur de travaux :\nChef de chantier :\nOP 2 :\n'
         '1.2 – Moyens en matériel employés sur le chantier\n1.2.1. Liste du matériel\n1.2.2. Matériels les mieux adaptés au site\n'
         '1.4 – Moyens apportés par les sous-traitants (le cas échéant)\n'
         "2 – CONTRAINTES D'EXÉCUTION DES TRAVAUX ET REPONSE APPORTEE :\n"
         "2.4 – Contraintes (du site …) relevées par l'Entreprise et qui pourraient gêner\nl'exécution des travaux\n"
         '2.5 – Dispositions prises pour lever la contrainte\n'
         "3 – MOYENS MIS EN ŒUVRE PAR L'ENTREPRISE POUR LA SANTE ET LA SECURITE DU\nCHANTIER\n3.1 – Installation de chantier\n"
         '3.2 – Hygiène et sécurité des ouvriers\n4 – GESTION DES DECHETS\n4.1 – Organisation de la collecte des déchets\n'
         "4.2 – Lieux de dépôt des déchets – Traçabilité des déchets\n5 – NUISANCES\nFait à            le\nCachet de l'entreprise"),
     [('1', 'Moyens humains et matériels réservés au chantier'),
      ('1.1', 'Moyens humains'),
      ('1.1.1', 'Organigramme avec le rôle de chacun'),
      ('1.1.2', 'Nombre de personnes présentes sur le chantier'),
      ('1.2', 'Moyens en matériel employés sur le chantier'),
      ('1.2.1', 'Liste du matériel'),
      ('1.2.2', 'Matériels les mieux adaptés au site'),
      ('1.4', 'Moyens apportés par les sous-traitants (le cas échéant)'),
      ('2', "Contraintes d'exécution des travaux et réponse apportée"),
      ('2.4', "Contraintes (du site …) relevées par l'Entreprise et qui pourraient gêner l'exécution des travaux"),
      ('2.5', 'Dispositions prises pour lever la contrainte'),
      ('3', "Moyens mis en œuvre par l'entreprise pour la santé et la sécurité du chantier"),
      ('3.1', 'Installation de chantier'),
      ('3.2', 'Hygiène et sécurité des ouvriers'),
      ('4', 'Gestion des déchets'),
      ('4.1', 'Organisation de la collecte des déchets'),
      ('4.2', 'Lieux de dépôt des déchets – Traçabilité des déchets'),
      ('5', 'Nuisances')]),
    ('chiffres romains et lettres', (
         'CADRE DE REPONSE TECHNIQUE\nEntreprise :\nI. MOYENS HUMAINS\nA. Encadrement\nB. Équipe de chantier\nII. MOYENS MATERIELS\n'
         'III. METHODOLOGIE\nA. Phasage\nB. Modes opératoires\nC. Contrôles\nIV. ENVIRONNEMENT'),
     [('I', 'Moyens humains'),
      ('I.A', 'Encadrement'),
      ('I.B', 'Équipe de chantier'),
      ('II', 'Moyens matériels'),
      ('III', 'Méthodologie'),
      ('III.A', 'Phasage'),
      ('III.B', 'Modes opératoires'),
      ('III.C', 'Contrôles'),
      ('IV', 'Environnement')]),
    ('points de notation', (
         'ANNEXE 2 AU RC : CADRE DU MÉMOIRE TECHNIQUE\nLe candidat complète chaque rubrique (20 pages maximum).\n'
         "1) Méthodologie d'exécution (30 points)\nRéponse du candidat :\n2) Moyens humains et matériels (20 points)\n"
         'Réponse du candidat :\n3) Gestion des déchets et démarche environnementale (10 points)\nRéponse du candidat :\n'),
     [('1', "Méthodologie d'exécution"), ('2', 'Moyens humains et matériels'), ('3', 'Gestion des déchets et démarche environnementale')]),
    ('rangées de tableau', (
         'CADRE DE MEMOIRE TECHNIQUE\nLot n° :\tCandidat :\nN°\tRubrique\tRéponse du candidat\n1\tOrganisation du chantier\t\n'
         '2\tMoyens humains\t\n3\tFiches techniques des matériaux\t\n4\tPlanning détaillé\t\n'),
     [('1', 'Organisation du chantier'), ('2', 'Moyens humains'), ('3', 'Fiches techniques des matériaux'), ('4', 'Planning détaillé')]),
    ('sans numéro, capitales', (
         "COMMUNE DE TRIFOUILLIS\nREFECTION DE LA TOITURE DE L'ECOLE\nCADRE DE MEMOIRE TECHNIQUE\nNOM DU CANDIDAT :\n"
         "MOYENS HUMAINS AFFECTES AU CHANTIER\nLe candidat décrit l'équipe et joint les CV.\nMOYENS MATERIELS\n"
         "METHODOLOGIE ET PHASAGE\nLe candidat décrit ses modes opératoires.\nPLANNING D'EXECUTION\nDATE ET SIGNATURE"),
     [('', 'Moyens humains affectés au chantier'), ('', 'Moyens matériels'), ('', 'Méthodologie et phasage'), ('', "Planning d'exécution")]),
    ('sans repère', (
         "Cadre de mémoire technique type pour travaux\nSous-critères Contenu attendu de l'offre\n"
         'Qualité des matériaux et fournitures\n'
         "Je soussigné, représentant de l'entreprise, m'engage à respecter les prescriptions.\nOrganisation et moyens\n"
         'Désignation Label Certification par audit\nIntervention en site occupé\n'),
     []),
    ("articles d'un règlement joint", 'REGLEMENT DE LA CONSULTATION\nARTICLE 1 - OBJET\nARTICLE 2 - CONDITIONS\nARTICLE 3 - CRITERES\n',
     []),
    ('puces seulement', (
         'MÉMOIRE TECHNIQUE À COMPLÉTER\nEntreprise :\n• Moyens humains mis à disposition :\n• Moyens matériels :\n'
         '• Méthodologie et phasage :\n• Mesures de sécurité et de tri des déchets :\n'),
     [('', 'Moyens humains mis à disposition'),
      ('', 'Moyens matériels'),
      ('', 'Méthodologie et phasage'),
      ('', 'Mesures de sécurité et de tri des déchets')]),
    ('questions', (
         "CADRE DE REPONSE\n1. Présentez l'équipe affectée au chantier et ses qualifications.\n"
         '2. Décrivez le phasage et les modes opératoires.\n3. Quelles mesures prenez-vous pour limiter les nuisances ?\n'),
     [('1', "Présentez l'équipe affectée au chantier et ses qualifications"),
      ('2', 'Décrivez le phasage et les modes opératoires'),
      ('3', 'Quelles mesures prenez-vous pour limiter les nuisances ?')]),
    ('champs administratifs numérotés', (
         'CADRE DE MEMOIRE\n1. Identification du candidat\nRaison sociale :\n2. Organisation du chantier\n3. Moyens humains\n'
         '4. Signature du candidat\n'),
     [('2', 'Organisation du chantier'), ('3', 'Moyens humains')]),
]
