import { espacesFr } from '@/lib/espacesFr'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import axios from 'axios'
import { Plus } from 'lucide-react'
import { api } from '@/services/api'
import { useSourceChamp } from '@/hooks/useSourceChamp'
import {
  BandeResume, EtatElement, GabaritEtape, SectionEtape, SqueletteBandeEtape, SqueletteSectionEtape,
} from '@/components/etape'
import { numerosDeLAcheteur, numerosDuPlan } from '@/lib/numerosPlan'
import { recoupements } from '@/lib/planRecoupe'
import AjouterPartie from '@/components/plan/AjouterPartie'
import { AutrePlan, ConfirmerPlan, PlanNonSuivi, type ModeleDePlan } from '@/components/plan/ChangerDePlan'
import ChapitrePlan from '@/components/plan/ChapitrePlan'
import DemandesEcartees from '@/components/plan/DemandesEcartees'
import LongueurPlan from '@/components/plan/LongueurPlan'
import PartiePlanCarte from '@/components/plan/PartiePlanCarte'
import PartiesHabituelles from '@/components/plan/PartiesHabituelles'
import { ProposerFiches } from '@/components/plan/ProposerFiches'
import { detailErreur, useFonctionsIA } from '@/lib/fonctionsIA'
import { pourLeLot } from '@/lib/lotsSuivis'
import { BarrePlan, BoutonPrincipalPlan, type EtatPlan } from '@/components/plan/ActionsPlan'
import { Bouton } from '@/components/ui/bouton'
import { Carte } from '@/components/ui/carte'
import { EtatErreur } from '@/components/ui/etats'
import { Message } from '@/components/ui/message'
import DeleteConfirmModal from '@/components/common/DeleteConfirmModal'
import { Sigle } from '@/components/common/Sigle'
import type { CriticalFieldsPayload } from '@/components/project/CriticalBanner'
import type { Project } from '@/types'
import {
  ETAT_A_VERIFIER, ETAT_PRET, MAX_CHAPITRES, MAX_PARTIES, NOUVEAU_CHAPITRE, ajouter, basculerRetrait, changerFiche, corpsPlan, deplacer, carteParties,
  demandesEcartees, enChapitres, groupeDe, groupesOuAjouter, horsDuPlanDemande, libelleFichesRemplies, libellePoids, parGroupe, partieQuiOuvre, peutDeplacer, renommer, renommerChapitre, partiesDemandees, supprimerAjout, versLeDossier,
  type CorpsPlan, type GroupePlan, type PartiePlan, type VuePlan,
} from '@/lib/planMemoire'
import { pagesDuChapitre, type ChoixLongueur } from '@/lib/longueurMemoire'

const DELAI_ENREGISTREMENT_MS = 1200
/** Sous l'en-tête et au-dessus de la barre du bas, une rangée se voit : en deçà, l'écran la ramène au milieu. */
const MARGE_VUE = 120

/** Les champs que le serveur recalcule à chaque lecture : repris de sa réponse, jamais écrasés par l'état local. */
function avecCalculs(locales: PartiePlan[], serveur: PartiePlan[]): PartiePlan[] {
  const parCle = new Map(serveur.map((p) => [p.cle, p]))
  return locales.map((p) => {
    const s = parCle.get(p.cle)
    return s ? { ...p, sous_criteres: s.sous_criteres, attendues: s.attendues, source: s.source, exigences: s.exigences, propose: s.propose, titre_modele: s.titre_modele } : p
  })
}

const UTILITE = 'Les parties de votre mémoire, avant sa rédaction\u00a0: retirez, ajoutez, renommez, ordonnez, puis validez.'

const MESSAGE_ECHEC = 'Le plan n’a pas pu être enregistré. Vos modifications restent ici ; réessayez dans un instant.'

export default function StepPlan({ project }: { project: Project }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const source = useSourceChamp(project.id)
  const cle = ['plan-memoire', project.id, project.selected_lot]
  const params = pourLeLot(project)

  const { data, isLoading, isError, isFetching, refetch } = useQuery({
    queryKey: cle,
    queryFn: async () => (await api.get<VuePlan>(`/projects/${project.id}/plan-memoire`, { params })).data,
    retry: false,
    staleTime: 0,
  })
  const { data: champsCritiques } = useQuery({
    queryKey: ['critical-fields', project.id],
    queryFn: async () => (await api.get<CriticalFieldsPayload>(`/projects/${project.id}/critical-fields`)).data,
    retry: false,
  })
  const sourceCriteres = champsCritiques?.fields.criteres?.source ?? null

  const [parties, setParties] = useState<PartiePlan[] | null>(data?.parties ?? null)
  const [longueur, setLongueur] = useState<ChoixLongueur | null>(data?.longueur ?? null)
  const [vue, setVue] = useState<VuePlan | null>(data ?? null)
  const [ouvertes, setOuvertes] = useState<Set<string>>(new Set())
  const [modifie, setModifie] = useState(false)
  const [erreur, setErreur] = useState<string | null>(null)
  const [autrePlan, setAutrePlan] = useState<ModeleDePlan | null>(null)
  const [aSupprimer, setASupprimer] = useState<string | null>(null)
  const [echecValidation, setEchecValidation] = useState(0)
  const versionEnvoi = useRef(0)

  // Le plan enregistré, ou celui que le serveur propose ; relu au retour sur l'écran (une référence ajoutée à Mon entreprise, un autre
  // onglet), tant que rien n'a été touché ici.
  useEffect(() => {
    if (data && versionEnvoi.current === 0) { setParties(data.parties); setLongueur(data.longueur); setVue(data) }
  }, [data])

  // Les références que l'étape « Rédiger » coche d'avance, et la limite que Rédiger et l'export rappellent, sont celles du plan : ils les relisent.
  // Le fil des étapes coche « Plan » dès qu'il est validé, et le décoche quand il change.
  const relireAilleurs = (reponse: VuePlan) => {
    queryClient.setQueryData<Project>(['projects', project.id], (p) => p && { ...p, plan_valide: reponse.valide })
    void queryClient.resetQueries({ queryKey: ['memoire-preflight', project.id] })
    void queryClient.invalidateQueries({ queryKey: ['export-detail', project.id], refetchType: 'none' })
  }
  const lire = useCallback((reponse: VuePlan, envoyeesVersion: number) => {
    relireAilleurs(reponse)
    setVue(reponse)
    // Les calculs du serveur (sous-critères, propositions…) rejoignent l'état local sans en changer l'ordre ni les titres.
    setParties((locales) => (locales ? avecCalculs(locales, reponse.parties) : locales))
    if (envoyeesVersion === versionEnvoi.current) { setLongueur(reponse.longueur); setModifie(false) }
    queryClient.setQueryData(cle, reponse)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queryClient, project.id])

  const enregistrer = useMutation({
    scope: { id: `plan-${project.id}` },      // l'un après l'autre : un envoi plus ancien n'arrive jamais en dernier
    mutationFn: async ({ corps }: { corps: CorpsPlan; version: number }) =>
      (await api.put<VuePlan>(`/projects/${project.id}/plan-memoire`, corps, { params })).data,
    onSuccess: (reponse, envoi) => { setErreur(null); lire(reponse, envoi.version) },
    onError: () => setErreur(MESSAGE_ECHEC),
  })
  const valider = useMutation({
    scope: { id: `plan-${project.id}` },
    mutationFn: async (corps: CorpsPlan) => (await api.post<VuePlan>(`/projects/${project.id}/plan-memoire/valider`, corps, { params })).data,
    onSuccess: (reponse) => { setErreur(null); lire(reponse, versionEnvoi.current); setModifie(false) },
    onError: (err) => {
      const detail = axios.isAxiosError(err) ? err.response?.data?.detail : null
      setErreur(typeof detail === 'string' ? detail : MESSAGE_ECHEC)
      setEchecValidation((n) => n + 1)
    },
  })

  // Prendre le plan de l'acheteur, ou le plan habituel : le serveur le propose avec les fiches et les parties ajoutées du plan enregistré.
  // Ce qui n'est pas encore enregistré part donc d'abord.
  const changerDePlan = useMutation({
    scope: { id: `plan-${project.id}` },
    mutationFn: async ({ modele, enAttente }: { modele: ModeleDePlan; enAttente: CorpsPlan | null }) => {
      if (enAttente) await api.put(`/projects/${project.id}/plan-memoire`, enAttente, { params })
      const propose = (await api.get<VuePlan>(`/projects/${project.id}/plan-memoire`, { params: { ...params, modele } })).data
      return (await api.put<VuePlan>(`/projects/${project.id}/plan-memoire`, corpsPlan(propose.parties), { params })).data
    },
    onSuccess: (reponse) => {
      queryClient.setQueryData(cle, reponse)
      relireAilleurs(reponse)
      setVue(reponse)
      setParties(reponse.parties)
      setLongueur(reponse.longueur)
      setOuvertes(new Set())
      setErreur(null)
      setAutrePlan(null)
      document.querySelector('main h1')?.scrollIntoView({ block: 'center' })
    },
    onError: (_erreur, { enAttente }) => { if (enAttente) setModifie(true) },
  })

  // « Valider le plan » a échoué : la page revient au message (jury, tour 3 : au téléphone, le bouton est dans la barre du
  // bas et le message sous l'en-tête, hors de l'écran : on appuyait et rien ne semblait se passer). Le message reste dit
  // une seule fois, à sa place.
  useEffect(() => {
    if (echecValidation === 0) return
    document.querySelector('main [data-message="erreur"]')?.scrollIntoView({ block: 'center' })
  }, [echecValidation])

  // Enregistrement automatique : quelques instants après le dernier geste.
  useEffect(() => {
    if (!modifie || !parties || valider.isPending) return
    const minuteur = setTimeout(() => enregistrer.mutate({ corps: corpsPlan(parties, longueur), version: versionEnvoi.current }), DELAI_ENREGISTREMENT_MS)
    return () => clearTimeout(minuteur)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [parties, longueur, modifie])
  // On quitte l'écran avant cet instant (une autre étape, un autre lot) : le dernier geste part quand même.
  const partir = useRef<(() => void) | null>(null)
  partir.current = modifie && parties && !valider.isPending ? () => enregistrer.mutate({ corps: corpsPlan(parties, longueur), version: versionEnvoi.current }) : null
  useEffect(() => () => partir.current?.(), [])

  const changer = (suivant: PartiePlan[]) => {
    versionEnvoi.current += 1
    setParties(suivant)
    setModifie(true)
  }
  const changerLongueur = (choix: ChoixLongueur | null) => {
    versionEnvoi.current += 1
    setLongueur(choix)
    setModifie(true)
  }
  // La partie que l'écran suit : une nouvelle, parfois loin du formulaire, ou une qui passe dans un autre chapitre (sa rangée est refaite,
  // et le focus se perdrait avec l'ancienne).
  const [suivie, setSuivie] = useState<string | null>(null)
  useEffect(() => {
    if (!suivie) return undefined
    const minuteur = setTimeout(() => {
      const actions = document.querySelector<HTMLElement>(`main [data-partie="${suivie}"] [aria-haspopup="menu"]`)
      setSuivie(null)
      if (!actions) return
      actions.focus({ preventScroll: true })
      const { top, bottom } = actions.getBoundingClientRect()
      if (top < MARGE_VUE || bottom > window.innerHeight - MARGE_VUE) actions.scrollIntoView({ block: 'center' })
    }, 0)
    return () => clearTimeout(minuteur)
  }, [suivie])
  const bouger = (p: PartiePlan, sens: -1 | 1) => {
    const suivant = deplacer(parties ?? [], p.cle, sens)
    changer(suivant)
    if (suivant.some((q) => q.cle === p.cle && groupeDe(q) !== groupeDe(p))) setSuivie(p.cle)
  }
  const ouvrante = useRef<string | null>(null)      // la partie qui ouvrait le chapitre quand on a commencé à en changer le titre
  const basculerFiche = (c: string) =>
    setOuvertes((o) => { const n = new Set(o); if (n.has(c)) n.delete(c); else n.add(c); return n })
  const voir = versLeDossier(source.ouvrir)

  // C3 (FICHE_PROPOSEE, éteinte par défaut côté serveur) : « Ce que vous voulez dire » proposé pour chaque fiche, à prendre ou non.
  const { fiche_proposee: fichesProposees } = useFonctionsIA()
  const [propositions, setPropositions] = useState<Record<string, string> | null>(null)
  const proposer = useMutation({
    mutationFn: async () =>
      (await api.post<{ propositions: Record<string, string> }>(`/projects/${project.id}/plan-memoire/proposer-voulu`, undefined, { params, timeout: 120_000 })).data,
    onSuccess: (r) => { setPropositions(r.propositions); setOuvertes((o) => new Set([...o, ...Object.keys(r.propositions)])) },
  })
  const laisserProposition = (c: string) => setPropositions((p) => {
    if (!p) return p
    const reste = { ...p }
    delete reste[c]
    return reste
  })

  const recoupes = useMemo(() => (parties ? recoupements(parties) : new Map<string, { cle: string; titre: string }>()), [parties])

  const groupes = useMemo(
    () => (parties ? parGroupe(parties.filter((p) => !p.retiree)).filter((g) => g.parties.length > 0) : []),
    [parties])

  if (isLoading || (!parties && !isError)) {
    return (
      // la bande dans `resume` (là où sera la vraie), la section dans les sections : rien ne descend à l'arrivée du plan
      <GabaritEtape titre="Plan du mémoire" utilite={UTILITE}
        resume={<div role="status" aria-busy="true"><span className="sr-only">Chargement du plan</span><SqueletteBandeEtape cases={3} /></div>}>
        <SqueletteSectionEtape />
      </GabaritEtape>
    )
  }
  if (isError || !parties || !vue) {
    return (
      <GabaritEtape titre="Plan du mémoire" utilite={UTILITE}>
        <EtatErreur
          titre="Le plan n’a pas pu s’ouvrir"
          detail="La connexion au serveur a échoué. Votre plan n’est pas touché : il reviendra tel que vous l’avez laissé."
          onReessayer={() => { void refetch() }} enCours={isFetching}
        />
      </GabaritEtape>
    )
  }

  const gardees = parties.filter((p) => !p.retiree)
  const ecartees = demandesEcartees(parties, vue.chapitres)
  const habituelles = parties.filter((p) => p.retiree && !ecartees.some((e) => e.cle === p.cle))
  const parChapitres = enChapitres(parties)
  const tousLesGroupes = parGroupe(parties)
  const numeros = numerosDuPlan(parties, numerosDeLAcheteur(parties, vue.chapitres))
  const acheteur = vue.plan_acheteur
  const citee = parChapitres && acheteur?.suivi ? acheteur.source.document : null      // la case « Parties » nomme déjà cette pièce
  const resume = vue.resume
  const fiches = gardees.filter((p) => p.fiche.voulu.trim() || p.fiche.references !== null || p.fiche.personnes !== null || p.fiche.materiel !== null).length
  const valideEtAJour = vue.valide && !modifie && !enregistrer.isPending
  const enCours = valider.isPending || enregistrer.isPending || changerDePlan.isPending
  const complet = parties.length >= MAX_PARTIES

  const cartes = [
    carteParties(parties, acheteur, ecartees.length, voir),
    resume.sous_criteres_total > 0
      ? {
        libelle: 'Critères du règlement', valeur: `${resume.sous_criteres_servis} sur ${resume.sous_criteres_total}`,
        etat: vue.a_couvrir.length === 0 ? ETAT_PRET : ETAT_A_VERIFIER,
        // tous servis : la pastille « Prêt » le dit ; une jauge pleine, à la couleur de l'action, le contredisait (jury, tour 1)
        jauge: vue.a_couvrir.length === 0 ? undefined : { rempli: resume.sous_criteres_servis, total: resume.sous_criteres_total },
        detail: vue.a_couvrir.length === 0 ? 'Chaque sous-critère est servi par une partie.' : `${vue.a_couvrir.length} à couvrir`,
      }
      : { libelle: 'Critères du règlement', valeur: 'Non détaillés', detail: 'Le règlement ne détaille pas de sous-critères.' },
    {
      libelle: 'Fiches remplies', valeur: fiches > 0 ? String(fiches) : libelleFichesRemplies(fiches), rien: 'Aucune' as const,
      detail: 'Facultatif\u00a0: ce que Synorix a coché d’avance est gardé.',
    },
  ]

  const etat: EtatPlan = {
    valideEtAJour, valideLe: vue.valide_le, enregistre: vue.enregistre, modifie, enCours, enValidation: valider.isPending,
  }
  const versRedaction = () => navigate(`/projects/${project.id}/memoire`)
  // Le geste qui a échoué se rejoue depuis le message : la validation si c'est elle, sinon l'enregistrement.
  const corps = corpsPlan(parties, longueur)
  const reessayer = () => {
    if (valider.isError) valider.mutate(corps)
    else enregistrer.mutate({ corps, version: versionEnvoi.current })
  }
  const actionPrincipale = <BoutonPrincipalPlan etat={etat} onValider={() => valider.mutate(corps)} onRediger={versRedaction} />
  const prendreLAutrePlan = () => {
    if (!autrePlan) return
    setModifie(false)      // l'enregistrement en attente ne repassera pas l'ancien plan par-dessus le nouveau
    changerDePlan.mutate({ modele: autrePlan, enAttente: modifie ? corps : null })
  }
  const ajouterEtOuvrir = (ou: string, titre: string) => {
    const suivant = ajouter(parties, ou, titre)
    changer(suivant)
    const nouvelle = suivant.find((p) => !parties.some((q) => q.cle === p.cle))
    if (!nouvelle) return
    setOuvertes((o) => new Set(o).add(nouvelle.cle))
    setSuivie(nouvelle.cle)
  }
  const partieASupprimer = parties.find((p) => p.cle === aSupprimer)

  const rangees = (g: GroupePlan) => {
    const ouvre = partieQuiOuvre(parties, g.id)
    return g.parties.map((p) => (
      <PartiePlanCarte
        key={p.cle}
        partie={p}
        numero={numeros.parties.get(p.cle) ?? ''}
        chapitreOuvert={p.cle === ouvre ? numeros.chapitres.get(g.id) : null}
        citee={citee}
        ouverte={ouvertes.has(p.cle)}
        peutMonter={peutDeplacer(parties, p.cle, -1)}
        peutDescendre={peutDeplacer(parties, p.cle, 1)}
        seulementGardee={gardees.length <= 1}
        recoupe={recoupes.get(p.cle) ?? null}
        onBasculerFiche={() => basculerFiche(p.cle)}
        onRenommer={(t) => changer(renommer(parties, p.cle, t))}
        onRetirer={() => changer(basculerRetrait(parties, p.cle))}
        onSupprimer={() => setASupprimer(p.cle)}
        onMonter={() => bouger(p, -1)}
        onDescendre={() => bouger(p, 1)}
        onFiche={(f) => changer(changerFiche(parties, p.cle, f))}
        onVoirSource={voir}
        proposition={fichesProposees ? propositions?.[p.cle] ?? null : null}
        onIgnorerProposition={fichesProposees ? () => laisserProposition(p.cle) : undefined}
      />
    ))
  }
  return (
    <>
      <GabaritEtape
        titre="Plan du mémoire"
        utilite={UTILITE}
        actionPrincipale={actionPrincipale}
        message={erreur
          ? (
            <Message ton="erreur" action={<Bouton variante="secondaire" onClick={reessayer} disabled={enCours}>Réessayer</Bouton>}>
              {erreur}
            </Message>
          )
          : acheteur && horsDuPlanDemande(vue) ? <PlanNonSuivi plan={acheteur} onSuivre={() => setAutrePlan('acheteur')} />
          : valideEtAJour ? <Message ton="succes">Le plan est validé : la rédaction le suivra, partie par partie.</Message> : undefined}
        resume={<BandeResume cartes={cartes} libelle="Résumé du plan" />}
        barre={<BarrePlan etat={etat} onValider={() => valider.mutate(corps)} onRediger={versRedaction} />}
        panneau={source.panneau}
      >
        {resume.sous_criteres_total > 0 && vue.a_couvrir.length > 0 && (
          <SectionEtape
            titre="Ce que le règlement note"
            description={<>Chaque sous-critère du <Sigle code="RC" /> doit être servi par au moins une partie du plan.</>}
          >
            <Carte sansMarge>
              <ul aria-label="Sous-critères à couvrir">
                {vue.a_couvrir.map((c) => (
                  <li key={c.nom} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-bord px-4 py-3 first:border-t-0 sm:px-5">
                    <div className="min-w-0 flex-1 basis-64">
                      <p className="text-sm font-medium text-fg">{libellePoids(c.nom, c.poids)}</p>
                      <EtatElement
                        etat="a-couvrir" className="mt-1"
                        source={sourceCriteres ? { libelle: `${sourceCriteres.document}${sourceCriteres.page ? ` · page ${sourceCriteres.page}` : ''}`, onVoir: () => source.ouvrir(sourceCriteres) } : undefined}
                      />
                    </div>
                    <Bouton
                      variante="secondaire"
                      disabled={complet}
                      onClick={() => ajouterEtOuvrir(c.chapitre ?? c.partie ?? 'partie_c', c.nom)}
                      aria-label={`Ajouter une partie pour ce critère : ${c.nom}`}
                    >
                      <Plus aria-hidden /> Ajouter une partie pour ce critère
                    </Bouton>
                  </li>
                ))}
              </ul>
            </Carte>
          </SectionEtape>
        )}

        <DemandesEcartees demandes={ecartees} onRemettre={(c) => changer(basculerRetrait(parties, c))} onVoirSource={voir} />

        <LongueurPlan
          dossier={vue.limite_dossier} choix={longueur} parties={gardees.length} demandees={partiesDemandees(parties, vue.chapitres)}
          onChoisir={changerLongueur} onVoirSource={voir}
        />

        {fichesProposees && (
          <SectionEtape titre="Ce que vous voulez dire, partie par partie">
            <ProposerFiches
              enCours={proposer.isPending}
              nombre={propositions ? Object.keys(propositions).length : null}
              erreur={proposer.isError ? detailErreur(proposer.error, 'Les propositions n’ont pas pu se faire. Rien n’a été décompté ; réessayez dans un instant.') : null}
              onProposer={() => proposer.mutate()}
            />
          </SectionEtape>
        )}

        {groupes.map((g, i) => (parChapitres ? (
          <ChapitrePlan
            key={g.id} numero={numeros.chapitres.get(g.id) ?? ''} titre={g.titre} nombre={g.parties.length}
            demande={vue.chapitres.find((c) => c.id === g.id)?.demande ?? null} citee={citee} pages={pagesDuChapitre(g.id, vue.limite_dossier, longueur)} ajoute={g.id.startsWith('chap_')}
            description={i !== 0 || !acheteur || (!acheteur.suivi && !acheteur.sanction) ? undefined : (
              <>
                {acheteur.suivi && (acheteur.origine === 'criteres'
                  ? <>Ces chapitres sont les critères que note le <Sigle code="RC" />, hors prix, dans son ordre. Le plan y range les parties qui y répondent et celles que le dossier demande.</>
                  : <>Ces chapitres sont ceux que l’acheteur demande, dans son ordre. Le plan y range les parties qui servent un sous-critère du <Sigle code="RC" /> et celles que le dossier demande.</>)}
                {acheteur.suivi && acheteur.sanction && ' '}
                {acheteur.sanction && <>Le règlement y tient&nbsp;: «&nbsp;{espacesFr(acheteur.sanction)}&nbsp;»</>}
              </>
            )}
            onEntree={() => { ouvrante.current = partieQuiOuvre(parties, g.id) }}
            onRenommer={(t) => changer(renommerChapitre(parties, g.id, t, ouvrante.current))}
            onVoirSource={voir}
          >
            {rangees(g)}
          </ChapitrePlan>
        ) : (
          <SectionEtape
            key={g.id} titre={`${g.titre} · ${g.parties.length} ${g.parties.length > 1 ? 'parties' : 'partie'}`}
            description={i === 0 ? <>Le plan retient les parties qui servent un sous-critère du <Sigle code="RC" /> et celles que le dossier demande.</> : undefined}
          >
            <Carte sansMarge><ul aria-label={g.titre}>{rangees(g)}</ul></Carte>
          </SectionEtape>
        )))}

        <PartiesHabituelles parties={habituelles} chapitres={vue.chapitres} onAjouter={(cle) => changer(basculerRetrait(parties, cle))} />

        <AjouterPartie
          chapitres={parChapitres} complet={complet} onAjouter={ajouterEtOuvrir}
          ou={parChapitres
            ? [...groupesOuAjouter(parties).map((g) => ({ valeur: g.id, libelle: [numeros.chapitres.get(g.id), g.titre].filter(Boolean).join('. ') })),
              ...(tousLesGroupes.length < MAX_CHAPITRES ? [{ valeur: NOUVEAU_CHAPITRE, libelle: 'Un nouveau chapitre, à la fin' }] : [])]
            : tousLesGroupes.map((g) => ({ valeur: g.id, libelle: g.titre.split(' — ')[0] }))}
        />

        {acheteur && !horsDuPlanDemande(vue) && <AutrePlan plan={acheteur} onPrendre={setAutrePlan} />}
      </GabaritEtape>
      {acheteur && autrePlan && (
        <ConfirmerPlan
          vers={autrePlan} plan={acheteur} enCours={changerDePlan.isPending} erreur={changerDePlan.isError}
          onFermer={() => { setAutrePlan(null); changerDePlan.reset() }} onConfirmer={prendreLAutrePlan}
        />
      )}
      {partieASupprimer && (
        <DeleteConfirmModal
          title={`Supprimer «\u00a0${partieASupprimer.titre}\u00a0»\u00a0?`}
          detail="La partie et ce que vous avez écrit dans sa fiche s’effacent du plan."
          onConfirm={() => { changer(supprimerAjout(parties, partieASupprimer.cle)); setASupprimer(null) }}
          onCancel={() => setASupprimer(null)}
        />
      )}
    </>
  )
}
