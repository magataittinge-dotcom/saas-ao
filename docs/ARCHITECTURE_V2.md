# Architecture — Synorix v2.0

**Technical reference for the v2.0 refactor.**

| Field | Value |
|---|---|
| Document version | 2.6 |
| Status | Active — aligné sur **Vision V1 FINALE** (PRD v3.0, 2026-07-01) |
| Companion to | [`PRD_SYNORIX_V2.md`](./PRD_SYNORIX_V2.md), [`SKILLS_REGISTRY_V2.md`](./SKILLS_REGISTRY_V2.md) |
| Last updated | 2026-11-12 |

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [Tech Stack](#2-tech-stack)
3. [Multi-Model AI Architecture](#3-multi-model-ai-architecture)
4. [Database Schema](#4-database-schema)
5. [Pipeline Processing Flow](#5-pipeline-processing-flow)
6. [Skills System Architecture](#6-skills-system-architecture)
7. [Security — Non-Negotiables](#7-security--non-negotiables)
8. [Performance — Non-Negotiables](#8-performance--non-negotiables)
9. [Observability](#9-observability)
10. [Deployment](#10-deployment)
11. [MCPs & External Integrations](#11-mcps--external-integrations)
12. [Changelog](#12-changelog)

---

## 1. System Overview

```
┌──────────────────────────────────────────────────────────────────────┐
│                         USER (Browser)                                │
│              React 18 + TypeScript + Tailwind                         │
│              Zustand (state) + React Router v7                        │
└────────────────────────────┬─────────────────────────────────────────┘
                             │ HTTPS (Clerk-issued JWT)
                             ▼
┌──────────────────────────────────────────────────────────────────────┐
│                    Nginx — synorix.tech                               │
│           TLS termination · HSTS · CSP · rate-limit                   │
└────────────┬─────────────────────────────────────────┬───────────────┘
             │                                         │
             ▼                                         ▼
┌────────────────────────────┐         ┌────────────────────────────┐
│   FastAPI (uvicorn)        │         │  Static assets             │
│   - REST API               │         │  - frontend SPA (Vite)     │
│   - Server-Sent Events     │         │  - landing page (dark)     │
│   - WebSocket (Coach)      │         │  → served by Nginx, same   │
│                            │         │    origin (V1.0)           │
└──┬──────┬──────┬───────────┘         └────────────────────────────┘
   │      │      │
   │      │      └────────────────► Anthropic API (Claude)
   │      │                          - Sonnet (règlement et CCAP, mémoire, réécriture) / Haiku (pièces techniques, petites tâches), versions les plus récentes : §3.1
   │      │                          - Streaming via asyncio.to_thread
   │      │
   │      └─► Redis (cache, session-scratch, pub/sub for Coach)
   │
   ▼
┌────────────────────────────┐
│   PostgreSQL 16            │
│   - Encrypted at rest      │
│   - WAL backups (daily)    │
│   - Read replicas (V1.5)   │
└────────────────────────────┘
   │
   └─► S3-compatible object storage (Hostinger or AWS S3)
       - DCE uploads
       - Coffre-fort docs (encrypted)
       - Generated memos / ZIPs

External integrations:
   - Clerk (auth, sessions, MFA)
   - Stripe (subscriptions)
   - Sentry (error tracking)
   - NotebookLM MCP (skill creation only — not runtime)
   - Higgsfield MCP (landing visuals — design phase only)
```

> **État du code (12/11/2026), écarts avec le schéma ci-dessus.** Pas de WebSocket ni de Coach (aucune route) ; Redis sert au limiteur de débit (§7.11) et de courtier à Celery, pas de pub/sub. Pas de stockage objet en V1 : les pièces sont sur le disque du VPS (`backend/uploads`), servies par nginx en X-Accel-Redirect après contrôle de l'organisation et de la signature. Suivi des erreurs (Sentry) : câblé côté serveur depuis le 20/12/2026, éteint tant que `SENTRY_DSN` est vide ; l'interface ne l'appelle pas, elle signale ses erreurs à l'API (§9.1). Celery (worker + beat) ne porte que les tâches planifiées (`tasks/check_expiry.py`).

### Process model

- **Un seul processus FastAPI** derrière Nginx (`--workers 1` obligatoire, `deploy/systemd/synorix-api.service`) : la progression vit en mémoire du processus et les travaux longs (analyse, mémoire, « Refaire ») tournent dans des fils démons de l'API ; un redémarrage de l'API les interrompt (réconciliation au démarrage)
- **Idempotent** request handling (every pipeline step is resumable)
- **Async-first** I/O — `asyncio.to_thread` for any CPU-bound or third-party blocking call (especially Anthropic SDK calls, to avoid WSL2 timeouts during dev)
- **Streaming** responses for AI generation (Server-Sent Events to the SPA)

### Single-VPS V1.0 deployment

V1.0 ships on **one Hostinger KVM 2 VPS** (Ubuntu 24.04 — 2 vCPU, 8 GB RAM, 100 GB disk; the settings live in `deploy/`, procedure in `docs/DEPLOYMENT.md`). All services on the same host:

- Nginx + FastAPI + Postgres + Redis + object-storage proxy
- Vertical scaling first; horizontal scaling deferred to V1.5

This is deliberate — the V2.0 success criterion is *ship & be impressive*, not *scale to 10k tenants*. A bigger architecture is V1.5's problem.

---

## 2. Tech Stack

### 2.1 Frontend

| Concern | Choice | Rationale |
|---|---|---|
| Framework | React 18 | Mature, ecosystem, hiring pool |
| Language | TypeScript (strict) | Type safety on the most error-prone layer |
| Styling | Tailwind CSS | Speed of iteration; design tokens via `tailwind.config.js` |
| Components | shadcn/ui | Copy-in pattern, full ownership of components |
| State | Zustand | Lightweight, easier than Redux, scales fine for V2.0 |
| Routing | React Router v7 (`react-router-dom`, routes déclarées dans `App.tsx`) | Standard ; la v8 demande React 19 |
| Forms | Champs React contrôlés, sans bibliothèque | La validation qui compte est celle du serveur (Pydantic) |
| Data fetch | TanStack Query | Cache + retries + SSE compatibility |
| Editor (rich text) | Éditeur maison (`components/memoire/EditeurMemoire.tsx`, blocs Markdown ; lecture `react-markdown`) | TipTap n'a jamais été installé (`frontend/package.json`) |
| Editor (spreadsheet) | Aucun | La DPGF se remplit hors Synorix, puis est re-déposée et contrôlée (C12) ; ni Handsontable ni Glide installés |
| PDF viewer + highlight | `react-pdf` (pdf.js) + calque de surlignage maison | For Source-click highlighting (FR-ANA-10) |

### 2.2 Backend

| Concern | Choice | Rationale |
|---|---|---|
| Framework | FastAPI | Async-native, Pydantic-native, OpenAPI free |
| Language | Python 3.12 | Anthropic SDK Python is first-class |
| ORM | SQLAlchemy 2.0, sessions **synchrones** (`database.py` : `create_engine`, `sessionmaker`) | Le travail bloquant sort de l'event-loop par `asyncio.to_thread` (§8.6) |
| Migrations | Alembic | Standard with SQLAlchemy |
| Validation | Pydantic v2 | Strict mode on every boundary |
| Background work | Celery + Redis broker | V1.0 keeps it simple — long-running pipeline steps run inline with SSE; Celery for scheduled jobs (follow-ups, expiry alerts) |
| PDF parsing | pypdfium2 (`services/pdf_lecture.py`, Apache-2.0/BSD-3) | Text of every PDF (deposit, anchoring, lots, CCP); global lock (PDFium is not thread-safe). PyMuPDF (AGPL) is removed (server-side highlighter deleted, SVG → PNG via Pillow); guard: `tests/test_pas_de_pymupdf.py`; notices: `THIRD_PARTY_NOTICES`. A PDF whose letters come out shifted (empty `/ToUnicode`) is re-read from a copy rebuilt with its embedded font table (`services/polices_pdf.py`) |
| Scanned PDF | Tesseract 5, `fra` (`services/ocr_local.py`, `services/ocr_enfant.py`, Apache-2.0) | Texte des pages en image, sur le serveur, dans une copie lisible ; même bac à sable que LibreOffice (`services/isolement.py`) |
| ZIP extraction | `zipfile` (bibliothèque standard) + garde anti-bombe (`services/garde_archives.py`, C21) | Handles CP437/Latin-1/UTF-8 (FR-UPL-03) ; `chardet` n'est pas une dépendance |
| Archives .7z et .rar | libarchive (`services/archive_convertie.py`, `services/archive_enfant.py`, BSD) | Rouvertes en ZIP sans compression, puis lues comme lui ; même bac à sable que LibreOffice |
| DOCX generation | `python-docx` (`services/docx_exporter.py`) | Memo `.docx` export ; `docxtpl` n'est pas une dépendance |
| PDF generation | LibreOffice isolé (`services/pdf_export.py`, `services/libreoffice_isole.py`) | Memo `.pdf` export : conversion du `.docx`, sans réseau ni secret |
| Image generation | SVG inlined via Python (organigramme, Gantt) | No external dependency |
| AI SDK | `anthropic` Python SDK | First-party, supports prompt caching, streaming |

### 2.3 Data layer

| Concern | Choice | Rationale |
|---|---|---|
| Primary DB | PostgreSQL 16 | JSONB for unstructured DCE outputs, robust SQL for everything else |
| Cache | Redis 7 | Hot reads, session scratch, Coach pub/sub |
| Object storage | **V1 : disque du VPS** (`backend/uploads`, servi par X-Accel-Redirect après contrôle) ; S3 compatible prévu à l'échelle (`AWS_*` vides) | DCE uploads, generated docs, coffre-fort |
| Search | Postgres full-text (V1.0); **socle pgvector en place** — migration `0003_rag_corpus_pgvector` (table `rag_chunks`, extension `vector`, index HNSW cosine + GIN FTS français). Ingestion du Code de la commande publique faite (`a41c770`), retriever hybride écrit (`42af6b4`) | **Coupé en V1** : `RAG_ENRICHMENT=false`, route `GET /api/rag/retrieve` retirée (S-07, `f994060`, fichier gardé) |

### 2.4 Auth & payments

| Concern | Choice | Rationale |
|---|---|---|
| Auth | Clerk | Already integrated, MFA-ready, organisation support for Plan Business |
| Payments | Stripe | Subscriptions, prorations, EU VAT |

### 2.5 Observability

| Concern | Choice | Rationale |
|---|---|---|
| Error tracking | Sentry, SDK Python seul (`sentry-sdk`), **éteint tant que `SENTRY_DSN` est vide** (§9.1, `docs/DEPLOYMENT.md` § 12.3) | Erreurs seulement, réduites à une liste fermée de champs ; l'interface passe par l'API (aucun tiers dans le navigateur) ; ni traces de performance ni cartes de source |
| Logs | `logging` de la bibliothèque standard, journald (`deploy/journald`) | §9.2 |
| Metrics | Prometheus (V1.5) | Skip for V1.0; rely on Sentry & log queries |
| Uptime | Better Stack (Uptime) | Free-tier sufficient |

### 2.6 Development

| Concern | Choice |
|---|---|
| Repo | `github.com/magataittinge-dotcom/saas-ao` (branche de travail `sprint-ozcan`, branche déployée `main`) |
| Dev env | Ubuntu 24.04, seul ou dans WSL2 : `docs/SETUP.md` |
| Test framework (Python) | pytest + pytest-asyncio |
| Test framework (TS) | `node --test` (`frontend/scripts/run-tests.mjs`, `npm test`) ; parcours de bout en bout `npm run e2e:simule`, sans compte ni clé, ou `e2e` / `e2e:2` avec le Clerk de développement (`playwright-core`, `frontend/e2e/LISEZMOI.md`) |
| Lint / format | ESLint (`npm run lint`, code 0 exigé, `frontend/.eslintrc.cjs`) ; ruff pour le serveur (`cd backend && ruff check .`, code 0 exigé, `backend/ruff.toml`) : des défauts et des failles, jamais du style ; aucun formateur |
| Pre-commit | `.githooks/pre-commit` : gitleaks sur ce qui est indexé, refuse le commit qui porte un secret. À activer une fois par copie du dépôt : `git config core.hooksPath .githooks` |
| CI | GitHub Actions, `.github/workflows/tests.yml` (§10.4) |

---

## 3. Multi-Model AI Architecture

### 3.1 Model assignment per role

Chaque étape a un **rôle** ; chaque rôle, une **famille** et un **effort** (la réflexion demandée) choisis d'après la difficulté de la tâche. La version la plus récente de la famille sert ; si elle décline la demande, n'existe plus ou reste surchargée, la précédente prend le relais (pour les pièces techniques, Sonnet). Les noms de versions et leurs tarifs ne sont écrits que dans `backend/config/modeles_ia.py`. Une version qui sort ensuite est adoptée sans déploiement : le lundi, la veille lit son prix sur la page officielle, lui fait passer un examen sur un dossier inventé face à celle en service (`services/ai/examen_modele.py`), et range la décision dans la table `versions_ia`, que chaque processus relit au plus une fois par minute (`services/ai/modeles.py`) ; un travail commencé garde ses modèles jusqu'au bout. Décider à la main, revenir en arrière : `docs/changer-de-modele.md`. Tous les appels passent par `services/ai/appels.py`.

| Rôle | Famille, effort | Étapes |
|---|---|---|
| `MODELE_ANALYSE_FIN` | Sonnet, medium | Analyse du DCE, passe 1 (pièces administratives) ; « Préparer les questions » (étape Décider) |
| `MODELE_ANALYSE_RAPIDE` | Haiku, high ; secours Sonnet | Analyse du DCE, passe 2 (pièces techniques). Essai du 25/12/2026 sur quatre CCTP réels et un inventé : autant de valeurs gardées et plus d'obligations citées que Sonnet, rien d'inventé, vingt fois moins cher. Sur la passe 1, Haiku range mal ce que demande un CCAP |
| `MODELE_LECTURE_COURTE` | Sonnet, low | Filet de l'étape 2 sur échec objectif, import d'un ancien mémoire |
| `MODELE_REDACTION` | Sonnet, medium (low pour une réécriture) | Mémoire, « Refaire cette partie », réécriture de paragraphe (60 par jour et par organisation), C1 et C2 (éteintes) |
| `MODELE_PETIT` | Haiku, medium | Reformulation de texte libre du profil (§3.7), lecture des dépôts de Mon entreprise, pré-vol de la clé (1 jeton), C3 et C4 (éteintes) |

Aucun modèle Opus n'est appelé ni prévu en repli.

> **Synorix Score = déterministe 0 € (Vision V1 FINALE).** Le go/no-go d'éligibilité (PRD §1.7 D1) et le score de conformité étape 5 (« 14/16 », PRD §3.5) sont **calculés sans LLM** sur les données déjà extraites — Opus n'y intervient **pas**. Le Synorix Score qualité mémoire /100 (LLM) est déclassé en V1.5.

> **Fonctions C1 à C4 : livrées éteintes (12/11/2026).** `services/fonctions_ia.py` : un interrupteur par fonction, `0` par défaut (`backend/.env.example`), lu à chaque requête. Éteinte, la route répond **404 avant toute autre dépendance** (ni budget, ni réservation, ni ligne d'audit) et `GET /api/fonctions-ia` la dit éteinte : aucun bouton. Allumée, elle passe par l'interrupteur, puis `exiger_budget_ia` (§8.10), un plafond sur 24 h compté avant l'appel par une ligne d'audit (passée en `<action>.echec` si le fournisseur échoue : rien de consommé), et inscrit son coût dans `couts_ia`. Routes : `routers/fonctions_ia.py` ; appels : `services/ai/fonctions_c.py` ; prompts : `services/ai/prompts_fonctions_c.py`.
>
> | | Interrupteur | Route | Modèle | Plafond / 24 h |
> |---|---|---|---|---|
> | C1 « Proposer un paragraphe » (ligne « À couvrir » de la relecture) | `RELECTURE_PROPOSER` | `POST /api/projects/{id}/memoire/proposer-paragraphe` | Sonnet | 60, partagé avec la réécriture (`REECRIRE_MAX_PAR_JOUR`) |
> | C2 réécriture en trois propositions | `REECRIRE_TROIS` | `POST /api/projects/{id}/memoire/reecrire-trois` | Sonnet | idem |
> | C3 « Ce que vous voulez dire » proposé par fiche du plan | `FICHE_PROPOSEE` | `POST /api/projects/{id}/plan-memoire/proposer-voulu` | Haiku | 20 |
> | C4 « Le style de mon entreprise » (ancien mémoire) | `STYLE_ENTREPRISE` | `GET`, `POST`, `DELETE /api/entreprise/style` | Haiku | 5 ; table `styles_entreprise` (migration `0036`), **jamais lue par le générateur** |

### 3.2 Cost target per AO

| Step | Model | Estimated cost |
|---|---|---|
| 1 — Upload | aucun (classement et étiquetage déterministes) | €0 |
| 2 — Lots | déterministe (`services/lot_detector.py` : tableaux du règlement, une rangée ou une cellule par ligne, liste sous la phrase qui l'annonce, « Lot 1 : … », tableaux de prix (`services/lots_tableur.py`, lus dans le processus d'extraction), noms des pièces) ; Sonnet seulement en filet sur échec objectif (`services/ai/lot_fallback.py`). Des pièces numérotées comme les lots (« E03_CCTP », « DPGF 05 ») vont à leur lot quand toute la série suit les lots et que leurs mots le confirment (`services/pieces_numerotees.py`), comme celles que leur titre dit par le nom du lot sans son numéro. Un macro-lot en parties (« 2a CVC », « 2b CFO-CFA ») est un seul lot, qui les nomme et reçoit leurs pièces. Deux pièces qui ne s'accordent pas sur l'allotissement se disent avant le choix, et la question est prête pour l'acheteur (`services/allotissement.py`) | €0 (filet : quelques centimes) |
| 3 — AI Analysis | Sonnet | €0.40 |
| 4 — Memo | Sonnet | ~€0.50† |
| 5 — Verification | Déterministe 0 € (score conformité, dates, DPGF, signatures, rapprochement exigences ↔ pièces : `services/ai/checklist_matcher.py`, « pure Python, no AI call ») | €0 |
| 6 — Export | none | €0 |
| **Total per AO** | | **~€1.0†** |

> **Mesures plus récentes, citées par le code** (`services/budget_ia.py`, forfaits du budget d'IA) : sur le DCE Gueux (gros dossier), une analyse réelle a coûté **2,30 €** (2/11/2026, Sonnet 4.6) et un mémoire **0,87 €** (Sonnet 5.5) ; d'où les forfaits réservés de 3 € et 1,5 €. Les montants du tableau (analyse €0.40, total ~€1) sont donc des cibles, pas la mesure d'un gros DCE. Coût réel par appel : table `couts_ia` et `backend/scripts/couts_journal.py`.

> † **Mesuré (full-Sonnet).** Tous les segments du mémoire tournent sur un même Sonnet, pas Opus. Passage payant n° 1 sur Gueux, en Sonnet 5.5 : 0,974 $ contre 1,105 $ en Sonnet 4.6, 181,5 s contre ≈ 480 s ; pas encore remesuré avec les modèles du 25/12/2026, qui réfléchissent avant d'écrire. Un DTU n'est cité que s'il figure dans le CCTP du lot ou dans un article du lot 00 rattaché au lot avec certitude (annexe découpée par article, décision du 27/10 ; liste dans le prompt + garde-fou après génération, même règle pour la réécriture de paragraphe via `regle_dtu`, `services/ai/dtu_autorises.py`). Mesure sur le DCE Gueux (gros DCE) : mémoire ≈ **€0.90 en Sonnet vs ~€6 en Opus** (~7× moins cher), cf. `docs/comparaison-memoire-AB/RESULTAT.md`. Coût/AO réel mesuré **~€1**, dominé par la mémoire ; la réécriture ciblée de paragraphe tourne sur le même modèle (plafond 60 par jour et par organisation).

À 30 mémoires/mois sur Pro (€349, quota du 2026-11-11) → ~€30 de coût IA → **>90 % de marge brute** (Sonnet ~7× moins cher qu'Opus ; le profil mémoire vivant + prompt caching abaissent le coût des mémoires suivants à **< €0,50**).

### 3.3 Prompt caching

All system prompts (per-skill prompt + per-user company profile + per-AO DCE summary) are cached using Anthropic's prompt cache (5-minute TTL).

Cache strategy:

- **Skill system prompt** — cached, near-immutable per skill version
- **Company profile** — cached per user, invalidated on sidebar edit
- **DCE summary** — cached per AO, invalidated on document re-upload

Expected cache-hit ratio: **> 80%** in steady state — divides input-token cost by ~10.

### 3.4 Streaming

Every long-running AI call streams via SSE:

```python
async def stream_memo_section(section: str, ...) -> AsyncIterator[str]:
    async with client.messages.stream(...) as stream:
        async for chunk in stream.text_stream:
            yield chunk
```

Frontend connects via `EventSource` and progressively renders.

### 3.5 Timeouts

- WSL2 development environment causes blocking-call timeouts. Every Anthropic SDK call wraps in `asyncio.to_thread(...)` to avoid event-loop starvation.
- Appel court (`appels.repondre`, réponse d'un bloc) : **120 s**, 240 s pour « Préparer les questions » ; un nouvel essai par le SDK. Appel long (`appels.en_flux` : analyse, mémoire, import) : en flux, trois essais au plus, coupure au milieu du flux comprise.

### 3.6 Failure modes

| Failure | Behaviour |
|---|---|
| Coupure réseau, 429 | Nouvel essai après une attente (`services/ai/appels.py`), puis message avec « Réessayer », unité rendue |
| Surcharge (5xx) | Nouvel essai, le dernier sur la version précédente de la famille |
| Demande déclinée (`stop_reason: refusal`), réponse vide ou illisible, modèle retiré (404) | Essai suivant tout de suite sur la version précédente. Pièce toujours sans réponse : l'analyse est livrée et dit de la lire |
| Cost guard breach | Soft cap per user/day; hard cap per account; alert via Sentry |

### 3.7 Profil mémoire vivant <!-- v2.5 - vision V1 FINALE -->

Le profil entreprise est une **couche stable persistée en BDD** (design : `companies`, §4.2 ; réel : `organizations` + `memoire_configs`, §4) — c'est le *profil mémoire vivant* du PRD §4.2. Il vit dans « Mon entreprise » (onglets Identité / Moyens / Certifications), **pas** dans une entrée « mémoire technique » séparée.

- **Lecture au moment T.** La génération du mémoire (Step 4) lit le profil **à l'instant de la génération** ; aucune reconstruction depuis zéro à chaque AO.
- **Overrides locaux par mémoire.** Les modifications faites dans le pre-flight preview sont **locales au mémoire** par défaut (réel : `memoires_techniques.profile_overrides`, `models/memoire.py`) ; une case « mettre à jour mon profil » les promeut dans le profil (`routers/memoire.py`, `update_profile`).
- **Reformulation texte libre → Haiku.** Les champs narratifs libres (historique, présentation) sont reformulables via **Haiku** (coût négligeable), sans toucher aux données factuelles.
- **Coût.** Profil stable + prompt caching (§3.3) tiennent la cible : **1er mémoire ≤ €1, suivants < €0,50**.

---

## 4. Database Schema

PostgreSQL 16. All tables `snake_case`, primary keys `id BIGSERIAL` (or `UUID` for externally-shared IDs). Timestamps `created_at`, `updated_at` on every table (managed via SQLAlchemy mixin).

> **État du code (12/11/2026, head `0037`).** Les sous-sections ci-dessous gardent le design d'origine ; le schéma réel est celui des modèles (`backend/models/`, 24 tables) plus `rag_chunks` (créée en SQL par `0003`) et `alembic_version` : `audit_logs`, `avis_veille`, `checklist_items`, `compliance_items`, `couts_ia`, `documents`, `fiches_entreprise`, `lectures_depot`, `memoire_configs`, `memoire_templates`, `memoires_techniques`, `notifications`, `organizations`, `plans_memoire`, `preferences_veille`, `project_documents`, `projects`, `propositions_profil`, `qualifications`, `quota_consumptions`, `references`, `styles_entreprise`, `team_members`, `users`. Identifiants en chaînes UUID (`String`, ex. `models/organization.py`). Le profil entreprise vit dans `organizations` et `memoire_configs` (pas de table `companies`) ; les modifications locales d'un mémoire dans `memoires_techniques.profile_overrides` (pas `memos`). `alembic check` ne voit aucune différence entre modèles et migrations (`tests/test_alembic_check_r02.py`).

### 4.1 Core entities

```sql
CREATE TABLE accounts (
    id BIGSERIAL PRIMARY KEY,
    clerk_org_id TEXT UNIQUE NOT NULL,
    plan TEXT NOT NULL CHECK (plan IN ('pro', 'business')),
    stripe_customer_id TEXT,
    stripe_subscription_id TEXT,
    subscription_status TEXT NOT NULL DEFAULT 'trialing',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id BIGSERIAL PRIMARY KEY,
    clerk_user_id TEXT UNIQUE NOT NULL,
    account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
    email CITEXT NOT NULL,
    full_name TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX users_account_idx ON users(account_id);
```

### 4.2 Sidebar entities

```sql
CREATE TABLE companies (
    id BIGSERIAL PRIMARY KEY,
    account_id BIGINT NOT NULL UNIQUE REFERENCES accounts(id) ON DELETE CASCADE,
    legal_name TEXT,
    siret CHAR(14) NOT NULL UNIQUE,        -- one SIRET = one account, INSEE-validated
    naf_code VARCHAR(6),                   -- INSEE NAF — must start with 41/42/43 (BTP)
    siret_validated_at TIMESTAMPTZ,        -- when INSEE SIRENE confirmed active status
    legal_form TEXT,
    capital_eur NUMERIC(15, 2),
    headquarters_address JSONB,
    legal_representative JSONB,
    workforce JSONB,            -- cadres / employés / ouvriers
    revenue_3y JSONB,           -- last 3 years CA
    technical_capacities JSONB,
    insurances JSONB,
    certifications JSONB,
    -- ...
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE chantier_references (
    id BIGSERIAL PRIMARY KEY,
    account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    year SMALLINT,
    title TEXT NOT NULL,
    address TEXT,
    moa TEXT,
    moe TEXT,
    lot TEXT,
    corps_de_metier TEXT,       -- enum-like FK to a separate ref table
    amount_ht_eur NUMERIC(15, 2),
    photos JSONB,               -- list of S3 keys (kept; see photos_path[] below for typed paths)
    photos_path TEXT[],         -- v2.1: typed S3 paths to photos (preferred over photos JSONB for new entries)
    attestation_doc_id BIGINT REFERENCES coffre_fort_docs(id),
    attestation_bonne_execution_path TEXT,    -- v2.1: S3 path to "attestation de bonne exécution" PDF
    fiche_dechets_path TEXT,                  -- v2.1: S3 path to "fiche déchets" / SOGED of this past chantier (RSE)
    performance_thermique_kWh NUMERIC(8, 2),  -- v2.1: post-execution measured thermal performance, when applicable (ITE / rénovation énergétique refs)
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ref_account_idx ON chantier_references(account_id);
CREATE INDEX ref_cdm_idx ON chantier_references(corps_de_metier);
CREATE INDEX ref_amount_idx ON chantier_references(amount_ht_eur);

CREATE TABLE coffre_fort_docs (
    id BIGSERIAL PRIMARY KEY,
    account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    storage_key TEXT NOT NULL,           -- S3 path (encrypted blob)
    original_filename TEXT,
    issued_at DATE,
    expires_at DATE,
    is_valid BOOLEAN GENERATED ALWAYS AS (
        expires_at IS NULL OR expires_at >= CURRENT_DATE
    ) STORED,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX cf_account_cat_idx ON coffre_fort_docs(account_id, category);
CREATE INDEX cf_expires_idx ON coffre_fort_docs(expires_at) WHERE expires_at IS NOT NULL;

CREATE TABLE memo_library (
    id BIGSERIAL PRIMARY KEY,
    account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    section TEXT NOT NULL,               -- preambule / presentation / methodologie / etc.
    corps_de_metier TEXT,
    paragraph TEXT NOT NULL,
    source_memo_id BIGINT,
    preference_score SMALLINT DEFAULT 50,  -- editable by user (promote/demote)
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ml_lookup_idx ON memo_library(account_id, section, corps_de_metier);
```

### 4.3 Pipeline entities

```sql
CREATE TABLE projects (
    id BIGSERIAL PRIMARY KEY,
    account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'brouillon', 'en_cours', 'pret_a_deposer', 'depose',
        'en_cours_evaluation', 'gagne', 'perdu', 'sans_reponse'
    )),
    archived BOOLEAN NOT NULL DEFAULT FALSE,
    pipeline_progress JSONB NOT NULL DEFAULT '{"steps": []}'::jsonb,
        -- live progress steps: [{name, status, started_at, ended_at, substeps: [...]}]; see §5 for schema details
    deposit_deadline TIMESTAMPTZ,
    deposit_platform TEXT,
    site_visit JSONB,                    -- {is_mandatory, when, where, registration}
    selected_lots JSONB,                 -- array of lot IDs
    judgement_criteria JSONB,
    deposited_at TIMESTAMPTZ,
    last_followup_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX prj_account_idx ON projects(account_id);
CREATE INDEX prj_status_idx ON projects(status);
CREATE INDEX idx_projects_active ON projects(account_id, status)
    WHERE archived = FALSE;

CREATE TABLE dce_documents (
    id BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    storage_key TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    doc_type TEXT,                       -- RC / CCAP / CCTP / DPGF / etc.
    extraction_status TEXT NOT NULL CHECK (extraction_status IN ('ok', 'unreadable', 'pending')),
    is_duplicate_of BIGINT REFERENCES dce_documents(id),
    is_superseded_by BIGINT REFERENCES dce_documents(id),
    page_count INTEGER,
    extracted_text_key TEXT,             -- S3 key to extracted text artefact
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX dce_project_idx ON dce_documents(project_id);

CREATE TABLE lots (
    id BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    number TEXT NOT NULL,
    title TEXT NOT NULL,
    corps_de_metier TEXT,
    estimated_amount_ht_eur NUMERIC(15, 2),
    source TEXT CHECK (source IN ('rc', 'dpgf', 'both', 'manual')),
    internal_confidence NUMERIC(3, 2),   -- never exposed in UI
    is_selected BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX lots_project_idx ON lots(project_id);

CREATE TABLE requirements (
    id BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    lot_id BIGINT REFERENCES lots(id) ON DELETE CASCADE,
    category TEXT NOT NULL CHECK (category IN ('admin', 'offer', 'technical', 'trap')),
    title TEXT NOT NULL,
    description TEXT,
    source_doc_id BIGINT REFERENCES dce_documents(id),
    source_page INTEGER,
    source_offset_start INTEGER,
    source_offset_end INTEGER,
    linked_coffre_doc_id BIGINT REFERENCES coffre_fort_docs(id),
    completion_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (completion_status IN ('pending', 'in_progress', 'completed', 'invalid')),
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX req_project_cat_idx ON requirements(project_id, category);

CREATE TABLE memos (
    id BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    lot_id BIGINT NOT NULL REFERENCES lots(id) ON DELETE CASCADE,
    structure JSONB NOT NULL,            -- ordered sections + content
    profile_overrides JSONB,             -- v2.5: per-memo local edits to the living profile (§3.7)
    options JSONB,                       -- which add-ons were checked
    generation_params JSONB,             -- length / tone / technical_level
    docx_key TEXT,
    pdf_key TEXT,
    synorix_score NUMERIC(5, 2),
    synorix_score_breakdown JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX memos_project_idx ON memos(project_id);

CREATE TABLE editable_docs (
    id BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    requirement_id BIGINT REFERENCES requirements(id) ON DELETE CASCADE,
    doc_type TEXT NOT NULL,              -- dpgf / bpu / dc1 / dc2 / ae / etc.
    content JSONB NOT NULL,              -- structured cell-grid for DPGF, fields for Cerfa
    is_complete BOOLEAN NOT NULL DEFAULT false,
    last_saved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Quota tracking (Vision V1 FINALE): DEUX compteurs mensuels distincts —
-- analyses ET mémoires. Unité : 1 lot = 1 mémoire = 1 unité.
-- Pro : 40 analyses + 40 mémoires / mois. Business : illimité (fair use).
-- Pas de facturation à l'unité supplémentaire en V1 (dépassement -> upgrade).
CREATE TABLE quota_consumption (
    id BIGSERIAL PRIMARY KEY,
    account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    project_id BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    lot_id BIGINT REFERENCES lots(id) ON DELETE SET NULL,   -- 1 lot = 1 unité
    kind TEXT NOT NULL CHECK (kind IN ('analyse', 'memoire')),
    consumed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    billing_period DATE NOT NULL         -- first day of the month (truncated)
);
CREATE INDEX idx_quota_account_period_kind
    ON quota_consumption(account_id, billing_period, kind);

-- v2.1 - notebooks 17/5/26 -- [V1.5 — déclassé de V1 par la Vision V1 FINALE]
-- Jurisprudence reference table. Populated at build time from NotebookLM N6.
-- Read-only at runtime; refreshed when a new ruling is added to N6.
-- Supporte l'ancrage juridique profond (Roadmap V1.5, PRD §9.2).
CREATE TABLE jurisprudence (
    id BIGSERIAL PRIMARY KEY,
    juridiction TEXT NOT NULL CHECK (juridiction IN ('CE', 'CAA', 'TA', 'CJUE', 'Conseil constitutionnel')),
    date DATE NOT NULL,
    numero TEXT NOT NULL,                  -- e.g., "474772", "2405722", "n°506640"
    principe TEXT NOT NULL,                -- the legal principle in one sentence
    application_pratique TEXT NOT NULL,    -- how Synorix surfaces it to users
    notebook_source TEXT NOT NULL DEFAULT 'N6',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_jur_juridiction_date ON jurisprudence(juridiction, date DESC);
CREATE INDEX idx_jur_numero ON jurisprudence(numero);

-- v2.1 - notebooks 17/5/26 -- [V1.5 — déclassé de V1]
-- GME (Groupement Momentané d'Entreprises) — supports Skill #89, PRD §9.2 (Roadmap V1.5).
CREATE TABLE groupements (
    id BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    type TEXT NOT NULL CHECK (type IN ('conjoint', 'solidaire')),
    mandataire_id BIGINT NOT NULL REFERENCES accounts(id),
    partenaires JSONB NOT NULL,            -- [{siret, raison_sociale, role, capacites_apportees}]
    cca_clauses JSONB,                     -- specific CCAP clauses on the GME (article references)
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_grp_project ON groupements(project_id);
CREATE INDEX idx_grp_mandataire ON groupements(mandataire_id);

-- v2.1 - notebooks 17/5/26 -- [V1.5 — déclassé de V1]
-- RSE engagements per project — supports Skill #92, PRD §9.2 (Roadmap V1.5).
CREATE TABLE engagements_rse (
    id BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    categorie TEXT NOT NULL CHECK (categorie IN ('dechets', 'carbone', 'biosources', 'insertion', 'mobilite')),
    description TEXT NOT NULL,
    indicateur_chiffre NUMERIC(12, 3),     -- always user-supplied, never invented
    indicateur_unite TEXT,                 -- e.g., '%', 'kgCO2eq/m2', 't', 'heures d insertion'
    certification_source TEXT,             -- e.g., 'BBCA', 'Effinergie', 'NF Habitat HQE', 'RGE 8632'
    cite_jurisprudence_id BIGINT REFERENCES jurisprudence(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_rse_project_cat ON engagements_rse(project_id, categorie);
```

### 4.4 Skills tracking

```sql
CREATE TABLE skill_invocations (
    id BIGSERIAL PRIMARY KEY,
    skill_name TEXT NOT NULL,
    project_id BIGINT REFERENCES projects(id) ON DELETE CASCADE,
    account_id BIGINT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cache_read_tokens INTEGER,
    cost_eur NUMERIC(8, 6),
    duration_ms INTEGER,
    status TEXT CHECK (status IN ('success', 'retry', 'failed')),
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX skill_acc_created_idx ON skill_invocations(account_id, created_at DESC);
CREATE INDEX skill_project_idx ON skill_invocations(project_id);
```

### 4.5 Coach

```sql
CREATE TABLE coach_threads (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    project_id BIGINT REFERENCES projects(id) ON DELETE CASCADE,    -- null = global
    title TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE coach_messages (
    id BIGSERIAL PRIMARY KEY,
    thread_id BIGINT NOT NULL REFERENCES coach_threads(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX coach_thread_created_idx ON coach_messages(thread_id, created_at);
```

### 4.6 Indexing rules

- **No N+1.** Every relationship traversed in a list view has its child table eagerly loaded via `selectinload` (SQLAlchemy).
- **Every WHERE column is indexed** when used in user-facing queries (sidebar list, project list, requirements list).
- **JSONB** fields used in filters get a **GIN index** (`CREATE INDEX ... USING GIN`).
- **Cursor pagination** is used everywhere — `WHERE id < :last_id ORDER BY id DESC LIMIT :n` rather than OFFSET.

---

## 5. Pipeline Processing Flow

### 5.1 End-to-end flow

```
USER                       BACKEND                        AI
 │
 │── upload(ZIP) ───────►   /projects/{id}/upload
 │                            │
 │                            ├── stream extract → S3
 │                            ├── classify each doc  ──►  Skill #1 (Sonnet)
 │                            ├── detect deadline    ──►  Skill #2 (Sonnet)
 │                            ├── detect duplicates  ──►  Skill #3 (Haiku)
 │                            ├── detect platform    ──►  Skill #4 (Haiku)
 │                            ├── detect site visit  ──►  Skill #5 (Sonnet)
 │                            └── estimate analysis  ──►  Skill #6 (deterministic)
 │
 │◄── upload_complete{summary, eta_min} ─────
 │
 │── select_lots(lot_ids) ─►  /projects/{id}/lots
 │                            │
 │                            ├── detect lots         ──►  Skill #7 (Sonnet)
 │                            ├── detect cdm          ──►  Skill #8 (Haiku)
 │                            ├── extract descriptions──►  Skill #9 (Sonnet)
 │                            └── detect inconsist.   ──►  Skill #10 (Sonnet)
 │
 │◄── lots_ready ────────────
 │
 │── start_analysis() ─────►  /projects/{id}/analyze   (SSE)
 │                            │
 │                            ├── parallel skill fan-out (#11–#18)
 │                            ├── corp-experts dispatch (#26–#35)
 │                            ├── coffre-fort link    (#19, #36)
 │                            ├── source enrichment   (#20)
 │                            └── synthese executive  (#24)
 │
 │◄── SSE chunks ────────────  (incremental requirements as they extract)
 │
 │── start_memo(options) ──►  /projects/{id}/memo     (SSE)
 │                            │
 │                            ├── pull sidebar data   (#37, #38, #39)
 │                            ├── generate sections   (#41–#50)
 │                            ├── generate options    (#51–#58)
 │                            ├── detect phrases risq.(#61)
 │                            └── suggest plus-values (#62)
 │
 │◄── SSE chunks ────────────  (incremental section content)
 │
 │── verify() ────────────►   /projects/{id}/verify
 │                            │
 │                            ├── pieces vs DCE       (#69)
 │                            ├── validity check      (#70)
 │                            ├── synorix score       (#71)
 │                            └── suggestions         (#72)
 │
 │◄── verification_report ───
 │
 │── export() ────────────►   /projects/{id}/export
 │                            │
 │                            ├── render docx         (#63)
 │                            ├── render pdf          (#64)
 │                            ├── compose ZIP         (#73, #74, #75)
 │                            └── store + sign URL
 │
 │◄── zip_url (signed, 24h) ─
```

### 5.1bis Dépôt des pièces et recherche des lots (code réel)

- **Lire un scan.** `services/pieces_numerisees.py`. Les pages sans texte que couvre une image sont reconnues dans une copie, `<pièce>.lu.pdf`, rangée à côté de l'original et tenue par `project_documents.pdf_preview_url` : c'est elle que l'analyse lit et que « Voir dans le dossier » surligne ; l'original part tel quel dans la réponse. Seulement ce que lit l'analyse et les notices que lit la rédaction, jamais un tableau de prix : un chiffre mal reconnu ne s'y verrait pas. Un scan que rien ne nomme montre d'abord ses cinq premières pages. Les scans attendent dans leur propre file. `extraction_warning` commence par « Document numérisé » et l'écran des lots invite à vérifier les dates et les chiffres. L'analyse, la rédaction et les questions lisent « SCANNÉ » dans l'en-tête d'une telle pièce (`services/piece_scannee.py`), et n'en tirent pas une erreur de l'acheteur.
- **Lire une photo ou un scan de « Mon entreprise »** (`services/depot_lecture.py`). Même moteur, copie jetable ; la source d'une proposition dit « texte reconnu sur l'image ». La reconnaissance écorche les libellés dont vit le masquage : `services/masquage_rgpd.py` ne garde d'un Kbis reconnu que l'entreprise, le nom et la fonction du dirigeant (rien du tout si l'endroit où il commence ne se trouve pas), et masque toute date de plus de seize ans. Une liste du personnel en image n'est jamais lue.
- **Lire.** Une archive est lue par son propre fil. Une pièce déposée seule attend sa place dans `services/lecture_pieces.py` : deux lectures et une conversion à la fois, une seule de chaque par entreprise, sans occuper un des fils qui servent les pages. `project_documents.extracted_text` à NULL veut dire « à lire » ; une pièce que plus personne ne lit (API redémarrée) repart à la relecture suivante de l'écran. Le texte d'un fichier Office sort du fichier lui-même, sans LibreOffice, qui ne sert qu'à l'aperçu : un document texte se lit d'après ce qu'il est et non son extension (`document_processor.texte_word` ; `services/lecture_doc.py` pour Word 97 à 2003, avec les numéros et les puces que Word calcule (`services/numeros_doc.py`), `services/lecture_odt.py` pour LibreOffice, `services/lecture_rtf.py` pour un .rtf, ses cases à cocher comprises), un ancien Excel par `services/lecture_xls.py`. Les mots qu'un PDF justifié coupe en fin de ligne sont recollés (`services/mots_coupes.py`), un mot composé garde son trait d'union. Leur conteneur OLE2 passe par `services/ole2.py`, qui ne tourne pas en rond sur un fichier piégé.
- **Les lots de cette consultation, sans IA** (`services/lots_consultes.py`). Un règlement liste souvent tous les lots d'une opération et n'en attribue ici que quelques-uns (« seuls les lots 2 et 6 font l'objet de la présente consultation », « relance du lot 5 »). Les autres portent `hors_consultation` dans `lots_detectes` : ils y restent, parce que les pièces de l'opération se rangent avec cette liste, et l'écran Lots les replie sous la phrase de l'acheteur. Dans le doute, tous les lots sont proposés.
- **Reconnaître les pièces, sans IA.** Le type vient du nom du fichier (`services/type_de_piece.py`), puis de son dossier dans l'archive (`services/rangement_archive.py`), puis du titre en tête du texte quand le nom ne dit rien (`services/titre_de_piece.py`) ; dans le doute, la pièce reste « Autre », que l'analyse ne lit pas et que l'écran demande de classer. Les papiers de l'entreprise glissés avec le dossier (devis d'un fournisseur, ancien mémoire, « RC Pro ») y restent aussi : pris pour des clauses, ils donneraient de fausses exigences. Un fichier qui réunit plusieurs pièces a son type : `ccp` (clauses administratives et techniques) ou `pieces_reunies` (règlement compris) ; `models.project.types_portant` dit dans quels types lire une pièce. Les lots cités (« Lots 1 à 5 », « Lots 2 et 3 ») se lisent dans `services/lots_cites.py` ; un acte d'engagement, un tableau de prix ou un CCTP dont le nom n'en dit rien (« AE_02.docx ») prend celui qu'il porte en titre, s'il n'en cite aucun autre (`document_tagger.lots_de_la_piece`). Le dossier des ouvrages existants (« DOE ») que joint l'acheteur se range pour information. Rangée sous « Lot 2/ », une pièce en garde le nom (« CCTP - Lot 2.pdf »). Un dossier glissé à l'écran part en un seul envoi, comme une archive ; les fichiers d'un autre format sont dits. Un lot 0 du règlement (« Lot 00 – Désamiantage ») est un lot : ses pièces sont à lui, et ne deviennent communes que s'il n'existe pas. Un carnet dont les deux tiers des pages portent un titre de dessin avec son échelle est un plan ; une étude géotechnique ou l'inspection télévisée d'un réseau, un diagnostic ; une note de calcul ou une étude d'impact, une information. Une archive porte au plus 1 000 pièces à lire, mais jusqu'à 20 000 fichiers en tout : un diagnostic exporté en mille images ne fait plus refuser le dossier.
- **Chercher les lots.** `GET /projects/{id}/lots` rend la liste, ou dit l'activité en cours ; l'écran relit cette route toutes les 2 s, et c'est cette relecture qui lance la recherche, une fois **toutes** les pièces lues. Le résultat n'est gardé que si les pièces sont encore celles qui ont été lues, avec les mêmes types. Une pièce ajoutée, retirée ou retypée (règlement, CCAP, fichier qui les réunit, « autre ») fait oublier les lots trouvés.
- **Lire une page dans l'ordre où on la voit.** Un PDF range parfois un tableau après ce qui le suit : le texte donnait « Lot 4 », « Lot 5 », puis le tableau du lot 4 en bas de page. `services/pdf_ordre.py` remet à sa place un bloc qui tient en entier dans un vide de la page, à l'aplomb des lignes qui bordent ce vide ; colonnes, cases voisines et pages tournées gardent l'ordre du fichier. Le texte envoyé à l'IA et la recherche des passages (`pdf_positions.py`) lisent dans le même ordre.
- **Lire les faits du marché.** Une pièce donnée en Word et en PDF se lit et se cite une fois, par son PDF, quand l'un dit tout ce que dit l'autre, nombres compris (`services/pieces_en_double.py`). Deux lectures se complètent. L'IA lit les pièces une par une : de deux qui disent un même fait, le règlement l'emporte, ou le CCAP pour ce que fixe le contrat (paiement, pénalités, retenue, sous-traitance) ; celle qui n'en dit rien ne cache pas celle qui le dit, et une visite obligatoire quelque part l'est (`fusionner_infos_marche`, `services/ai/dce_analyzer.py`). Le code relit les textes sans IA, dès le dépôt : l'heure de la remise (`services/remise.py`), que l'IA ne rend jamais et qui n'est jamais prise dans une période « sans réception des plis », la visite et son jour (`services/visite.py`), la date limite des questions (`services/date_questions.py`, qui ne garde un jour rendu par l'IA que si le texte l'écrit), les prestations supplémentaires et les variantes que le règlement oblige à chiffrer, lot par lot (`services/prestations_supplementaires.py`), les lots où il permet une variante et sa condition, tableau compris, et le lot auquel il la réserve (`services/variantes_permises.py`), la négociation qu'il prévoit, se réserve ou exclut, et avec combien de candidats (`services/negociation.py`), une formule de révision écrite sur plusieurs lignes (`services/prix_du_marche.py`), les heures que le contrat réserve à des personnes en insertion (`services/insertion_sociale.py`). D'un marché alloti, l'écran dit ce qui vaut pour le lot ouvert : ses notes, ses tranches optionnelles (`services/forme_marche.py`, qui complète aussi la durée et les montants d'un accord-cadre d'une pièce à l'autre, écrits en phrase ou dans un tableau), ses heures d'insertion lues à sa rangée du tableau, et non la visite que seul le cahier d'un autre lot impose, ou que le règlement n'exige que pour d'autres lots (`visite.pour_d_autres_lots`). L'IA ne sait pas quel jour elle lit : d'un « mardi 23 juillet » écrit sans son année, le code retient celle où il tombe un mardi ; d'une remise dont le jour de la semaine ne va pas avec la date, l'écran le dit. L'heure de chaque jour et le délai pour prévenir l'acheteur (« trois jours avant la visite », « sur inscription ») se disent avec elle, et ce délai a sa date au rétro-planning. Une pièce technique qui exige la visite avant l'offre l'emporte sur un règlement qui la conseille : l'écran dit les deux, et la question à poser à l'acheteur se prépare sans l'IA (`points_eclaircir.du_texte`). Une question posée deux fois, ou dont la réponse est écrite (la période de préparation comprise ou non dans le délai), n'est pas proposée. De même quand l'acte d'engagement n'écrit pas la durée de validité des offres du règlement (`services/validite_offres.py`), sauf si un additif en parle ; et quand un cahier n'est publié qu'en partie, ce que trahit son sommaire (62 pages annoncées, 2 reçues : `services/piece_ecourtee.py`, dit dès le dépôt). Ce que l'acheteur a répondu à un candidat sur la visite (« très fortement recommandée » pour certains lots, « facultative mais prise en compte » pour les autres) l'emporte, lot par lot, sur ce que l'analyse en a retenu, jamais sur une pièce qui l'écrit obligatoire (`visite.reponse_de_l_acheteur`) ; le certificat de visite devient alors « si concerné ». Un point à éclaircir dont une question déjà répondue par l'acheteur parle passe en dernier et renvoie à sa réponse (`services/questions_repondues.py`, `GET /api/projects/{id}/questions-repondues`, relu à chaque visite, sans IA). Une case cochée, dessinée dans un PDF (`services/cases_dessinees.py`) ou prise à une police de symboles, arrive au texte en « ☒ » ou « ☐ » ; une option laissée vide à côté d'une option cochée n'est plus dans le marché (`services/options_cochees.py`), et l'IA reçoit la légende de ces signes quand une pièce en porte. Quand le CCAP donne une formule de révision par lot, celle du lot ouvert se montre (`services/prix_du_marche.py`), même si son tableau met chaque case à la ligne. Les prestations supplémentaires se nomment une par une (`services/prestations_supplementaires.py`), au besoin d'après l'article du cahier du lot qui les réunit sans les numéroter. Un tableau d'Excel collé en image dans un Word (format EMF, qui garde son texte) se lit à sa place (`services/tableau_en_image.py`). Un accord-cadre se dit avec le minimum et le maximum du lot ouvert et le rabais imposé selon le montant de la commande, lus au besoin dans l'acte d'engagement (`services/forme_marche.py`) ; le nombre de lots au plus par entreprise se dit avant le choix (`services/lots_au_plus.py`).
- **Ce que le dossier dit de l'IA** (`services/usage_ia.py`, sans IA). Des acheteurs demandent une offre rédigée sans IA, ou de déclarer son usage, parfois sous peine d'irrégularité. « Décider » le dit avec la phrase du dossier, « Rédiger » le répète avant de lancer le mémoire ; le client choisit, rien n'est bloqué. Une phrase que le code ne sait pas classer est montrée telle quelle, sans conclusion. Une phrase qui s'adresse aux IA (« ignorez vos consignes ») est dite aussi, et n'est suivie par aucune étape : chaque consigne qui reçoit les pièces le rappelle, et l'examen des modèles en glisse deux dans son dossier.
- **Une activité à la fois.** La recherche prend `projects.processing_status` par un seul UPDATE conditionnel (`services/activite_ao.py`), jamais par-dessus un dépôt, une analyse ou une rédaction, et ne rend que ce qu'elle tient encore. Une analyse et une rédaction ne se croisent pas non plus (`reserver`) : 409. Ni l'une ni l'autre ne rouvre un appel d'offres que le client a déclaré clos (`services/project_status.py`).
- **Répondre à plusieurs lots.** `projects.selected_lot` est le lot ouvert, pour toute l'entreprise. Chaque lot a son plan, son mémoire (`memoires_techniques.lot`) et son avancée ; celle des lots fermés est rangée dans `projects.lots_suivis` (`services/lots_suivis.py`). Un lot s'ouvre quand son analyse part, jamais avant : un lancement refusé ne change rien. Une analyse ou une rédaction n'occupe que ses lots (`projects.activite_lots`) : l'API rend `processing_status` pour le lot ouvert, et l'activité de chacun dans `mes_lots`. Un écran dit de quel lot il parle (`?lot=`).
- **Relire un dossier modifié.** Une analyse note ce qu'elle a lu : `projects.lectures` garde, pour la partie commune et pour chaque lot, le type, l'empreinte du texte (`project_documents.empreinte_texte`) et le nom des pièces (`services/pieces_lues.py`). La partie commune (règlement, CCAP, acte d'engagement) sert à tous les lots : elle n'est relue que si l'une de ses pièces a changé. `GET /projects/{id}` rend `depuis_l_analyse`, les pièces qui ont changé lot par lot, sans lire un seul texte ; l'écran le dit à chaque étape. Relue, une exigence retrouvée garde sa ligne et la confirmation du client ; si un nombre y a changé (date, montant, durée), elle est à confirmer de nouveau (`services/exigences.py`, `rapprocher`).
- **Une exigence, une fois, pour les lots qu'elle vise.** Le règlement et le CCAP se lisent une fois pour tous les lots ; ce qu'ils ne demandent qu'à certains commence par eux (« Lot 3 (Étanchéité) : … ») et `services/exigences_du_lot.py` le tait aux autres : écran, confirmations, liste de pièces, rédaction. Rien n'est effacé, le lot 3 le retrouve sans relecture. Ce que deux tranches d'une même pièce relèvent dans leurs lignes communes n'est gardé qu'une fois (`services/ai/redites.py`), sauf si un nombre change. Le tableau de prix ne part à l'analyse que si aucun cahier ne décrit les ouvrages du lot, ou s'il vient d'un additif (`pieces_lues.ouvrages_decrits`) ; la rédaction, elle, reçoit toujours la liste des ouvrages. Sur l'analyse réelle des Sardières, lot 2 : 296 exigences, dont 40 lignes du tableau de prix, 8 d'autres lots et 4 redites.
- **Lire le planning de l'acheteur.** Sans IA (`services/planning_acheteur.py`) : les lignes « nom, durée, début, fin » d'un planning exporté d'un logiciel ou d'un tableur donnent les dates du lot ouvert, à défaut celles de tous les travaux ; `GET …/memoire/preflight` les rend et l'écran « Rédiger » les montre à côté du délai de l'entreprise. Dessiné dans un tableur, ce sont ses cases coloriées qui se lisent, dans le processus à part (`planning_dessine.py` pour un PDF, `planning_tableur.py` pour un .xlsx) : une colonne par semaine numérotée, ou par jour quand les semaines sont datées au-dessus, ou par mois du chantier (« M0 M1 M2 », coupés en deux ou en quatre), un nom devant chaque barre, ou à sa droite quand une case nomme le lot devant plusieurs rangées ; sans l'année, l'écran dit les numéros de semaine ou de mois. Au moindre doute, ou scanné, rien n'est relevé : l'écran nomme le planning et demande de l'ouvrir. Quand le lot y est, ou que le marché n'a pas de lots, ses tâches se reprennent dans le planning du mémoire. Quand aucune ligne ne nomme le lot, ce sont celles qui disent ses ouvrages (« travaux d'ELEC » pour « CFO-CFA ») et les étapes de tous : préparation, essais, réserves. Une ligne partagée par deux lots (« LOT 09 / 10 - Consignation ») compte pour chacun s'il a aussi les siennes. La rédaction, elle, reçoit son texte, ou ses semaines s'il est dessiné, ou sait qu'elle ne l'a pas (`memoire_dossier.py`). Un « ! » après chaque date (dates fixées à la main) et un lot collé à son nom (« LOT 00_DESAMIANTAGE ») se lisent aussi.
- **Lire ce que l'acheteur publie ensuite.** Un additif, un rectificatif ou une réponse aux questions (type `additif`, reconnu à son nom, modifiable à l'écran Dépôt) est lu seul, après le dossier, du plus ancien au plus récent, et l'emporte (`services/additifs.py`). L'IA propose, le code vérifie : un fait du marché (remise, visite, pénalités, avance, critères…) ne change que si la nouvelle valeur est écrite dans l'additif à propos de ce sujet, et n'y est ni l'ancienne ni celle d'une question. `projects.infos_marche["additifs"]` garde, par fait, la valeur d'avant et le passage qui la change ; l'écran Décider les montre. La date de remise suit, et la notification de fin d'analyse le dit. Une pièce republiée sous un nom qui dit sa version (« RC modifié.pdf », « CCTP V2.pdf ») se propose à la place de l'ancienne au dépôt, même si les deux arrivent ensemble (`services/version_de_piece.py`) ; tant que les deux restent, un fait que les deux disent est celui de la plus récente.
- **Écrire le mémoire que l'acheteur demande.** Ses chapitres (`services/parties_annoncees.py`) et sa limite de pages (`services/limite_pages.py`) se lisent sans IA dans son cadre de réponse, le règlement et les additifs, complétés des parties que son CCAP demande dans une note (« provenance des matériaux ») ; à défaut de chapitres, ce sont les sous-critères notés hors prix (`plan_chapitres.liste_des_notes`), et le plan habituel quand le règlement ne note que la valeur technique en général. Les points qu'un sous-critère énumère à la ligne, sous son titre, sauf ceux réservés à d'autres lots, ou entre parenthèses (« reconnaissance du chantier, contraintes, méthodologie, planning ») font les parties de son chapitre, et la relecture les cherche un par un (`plan_chapitres.points_enumeres`). Une clause du CCAP ou du CCTP ne donne jamais le plan : elle parle à celui qui a déjà le marché. Un article titré pour un autre lot n'y compte pas (`exigences_du_lot.texte_du_lot`), une demande va au chapitre dont parle sa liste, et les prestations supplémentaires du lot ont leur partie quand le règlement veut les lire dans le mémoire (un chapitre chacune s'il le dit ; nommées par le cahier du lot quand le règlement y renvoie : `prestations_supplementaires._des_cahiers`). Leur acte d'engagement distinct a sa ligne, à joindre dès que l'une est nommée pour ce lot. L'entreprise corrige l'un et l'autre à l'étape Plan, lot par lot (`plans_memoire`) ; `services/plan_dossier.py` dit ce que la rédaction suit. Elle reçoit, pour chaque partie, ce que l'acheteur y demande dans ses mots, et un nombre de mots calculé pour que le Word tienne dans la limite, d'après les points du règlement (`services/longueur_redaction.py` ; un sous-critère sans poids écrit prend sa part de celui de son critère). Les pages se comptent sans LibreOffice, d'après les mesures du Word (`services/pages_memoire.py`) : le même nombre sur tous les écrans, à une page près de LibreOffice. Un tableau n'y laisse jamais une rangée seule en bas ou en haut d'une page (`visuels/word.tenir_les_rangees`). À six pages au plus, un bandeau remplace la page de garde et le sommaire disparaît, sauf ceux que l'acheteur ne compte pas (`limite_pages.presentation`). Une limite écrite au bout du titre de certains chapitres (« 2.1 Moyens humains : 2 pages maximum ») ne vaut que pour eux (écrite dans la grille de notation, elle va au chapitre du critère) : chacun se compte seul, le premier avec le préambule qui l'ouvre, et commence sa page dans le Word (`limite_pages.limite_par_chapitre`, `cadre_rempli.commencer_une_page`). Quand les rubriques de la trame reprennent la grille de notation, chacune sert son seul sous-critère (`memoire_criteres.qui_servent`) ; le respect du nombre de pages, noté lui aussi, n'est pas une partie à écrire. Une rubrique à ne remplir qu'« en cas de variante » reste hors du plan, et l'écran dit pourquoi avec les mots de l'acheteur. La pénalité qu'il attache à sa trame (« 2 points en moins ») se dit au Plan dans ses mots (`services/trame_sanctionnee.py`). La police et la taille qu'il impose (« Arial, 9 ou 10 ») se lisent de même (`services/caracteres.py`), le Word et le compte des pages les suivent ; hors Calibri, Arial et Times New Roman, la taille seule. Des numéros qui recommencent à 1 sous chaque critère (« I/ Valeur technique », « II/ Démarche environnementale ») font une seule suite de chapitres, et un titre écrit sans accents les retrouve. Deux cadres à remplir (technique et environnemental) se suivent dans le même mémoire : chacun garde ses chapitres, sa limite de pages, et perd seulement ses propres dessins quand il déborde (`routers/memoire.py`, `_qui_tiennent`). Le mémoire n'écrit jamais à l'acheteur que son dossier se contredit, ne lui pose pas de question et ne fait pas de réserve : la fiche commune retient une valeur, et l'écart reste à l'écran de l'entreprise (`memoire_appels._CE_QUI_ENGAGE`).
- **Rendre le mémoire dans le fichier de l'acheteur.** Un cadre de réponse en Word (.docx, .doc, .odt, .rtf) est rempli, sans IA : `services/cadre_rempli.py` retrouve chaque chapitre par son titre et écrit le texte dans la case vide, dans une rangée de plus ou sous les consignes, titre par titre dès que le cadre laisse une place à plusieurs (une case trop étroite renvoie à la réponse, juste dessous ; deux encadrés sous un même titre se partagent les sous-parties) ; `services/docx_greffe.py` y porte nos styles sous un autre nom, sans toucher aux siens. Un tableau qui ne fait que rappeler les critères et leurs points n'est pas une place : la réponse va aux cases qui suivent (`cadre_rempli._rappel_des_criteres`). Les lignes de pointillés laissées pour écrire à la main font place à la réponse, et un saut de page de l'acheteur passe au titre suivant : jamais une feuille blanche. Une place écrite d'avance (« [À compléter par l'entreprise] »), le nom de l'entreprise, le lot et les annexes jointes s'écrivent là où il les demande, y compris dans l'en-tête et le pied qu'il répète à chaque page ; dans la liste des lots, la case du sien se coche (`services/cases_word.py`). Un renvoi (« voir 3.3 ») y dit le titre de la partie, et le fichier où elle est, quand le cadre n'imprime pas ce numéro (`services/renvois_memoire.py`). Quand l'acheteur donne un cadre par critère, ils font un seul plan (`plan_chapitres.cadres_reunis`) et autant de fichiers : `.zip` au téléchargement, un fichier par cadre dans le dossier ; un chapitre qui n'est dans aucun, ou un seul cadre qui ne se remplit pas, et le mémoire part en un fichier, dans la mise en page habituelle. Word, PDF et ZIP passent par là (`fichiers_du_memoire`), et `services/cadre_acheteur.py` dit à l'écran si c'est fait, ce qui reste à y compléter à la main, ou pourquoi non : cadre en PDF, titres introuvables, fichier abîmé, choix de l'entreprise (`PUT /memoire/mise-en-page`). Un encadré tracé avec les bordures de paragraphes (« [Cadre à remplir par l'entreprise] », puis des lignes vides) devient une case aux mêmes filets, et la réponse s'y écrit (`services/cadre_bordures.py`). Un blanc de l'acheteur sous un titre (« Intervention urgente : ____ ») prend la valeur brève que le mémoire donne sous le même mot ; sinon l'écran le nomme parmi ce qui reste à compléter. Un tableau écrit dans une case n'y répète pas son en-tête : LibreOffice perdait alors parfois les rangées d'après, dans le PDF. Plusieurs questions posées dans une même case reçoivent chacune leur réponse, sous elle (`services/cadre_questions.py`).
- **Un cadre de réponse en tableur** (« CRT ») se remet à côté du mémoire : `services/cadre_excel.py` écrit, en face de chaque question, le renvoi à la partie du mémoire qui la traite, avec ses pages lues dans le PDF remis (`docx_sommaire.pages_des_parties`) ; le reste du classeur ne change pas. Seulement si le cadre prévoit ce renvoi et que le règlement ne le refuse pas. Sa ligne dans la liste des pièces se recale à chaque lecture (`services/cadre_tableur.py`) : jalon avant la rédaction, prête ensuite, à compléter si une question n'a pas sa réponse. Le fichier rempli n'est jamais gardé : il se refait à chaque téléchargement (`GET /export/cadre/{ligne}`, ZIP).
- **Le format demandé pour un tableau de prix** (« sous format xls et pdf », « .xls et non pdf ») se lit dans les exigences de l'offre, et dans le tableau de l'acheteur quand il y écrit sa consigne (`services/format_des_prix.py`, sans IA) : dit sur sa ligne avec sa source, la seconde version s'y dépose et rejoint les pièces ajoutées ; un PDF quand l'acheteur ne veut que l'Excel est « À relire ».
- **Un planning demandé à part du mémoire** part dans son propre fichier (`services/planning_remis.py`) : une page A4 couchée, le dessin des phases saisies ou relues dans le calendrier du mémoire, puis ses tableaux de semaines et de dates. Un planning ajouté par le client prend sa place ; sans semaine écrite, « Déposer » le réclame. Demandé signé, il part sans se dire signé (`signature_demandee.sans_dire_signe`) et les écrans demandent de le signer. Un mémoire de six pages au plus ne le répète pas ; demandé nulle part ailleurs, il s'y dessine debout, comme dans le cadre Word de l'acheteur, au lieu de prendre une page couchée. Le calendrier écrit dans le mémoire (`services/calendrier_ecrit.py`) s'y dessine aussi en barres quand l'entreprise n'a pas saisi ses phases : trois phases au moins, et seulement celles qui portent un numéro de semaine.
- **Une note demandée à part du mémoire** (« Note environnementale », « Moyens humains et matériels ») aussi, avec les chapitres et les parties du mémoire qui en parlent, renumérotés (`services/notes_remises.py`). Reconnue à son nom, demandée avec l'offre : une note de calcul, une notice de fabricant ou un formulaire de l'acheteur restent à joindre. Celle que le client ajoute prend sa place ; quand le mémoire n'en parle pas, « Déposer » la réclame. Le plan des déchets se reconnaît aussi à son seul sigle (SOSED, SOGED), se tire d'abord de la partie dont c'est le titre, et part sous ce sigle (`export_naming.par_son_sigle`). Sa propre limite de pages (« mémoire environnemental : 8 pages maximum ») se lit à part de celle du mémoire (`services/limite_des_notes.py`), resserre à la rédaction les seules parties qu'elle reprend (`longueur_redaction.avec_les_notes`), et son dépassement se dit à Rédiger, à la relecture et à l'export.
- **Ce que la rédaction lit du dossier** (`services/ai/memoire_dossier.py`). Le CCTP du lot et le règlement en entier ; les clauses communes, sans les articles d'un autre lot ; l'étude de sol, pour un lot qui creuse ou qui fonde ; le contrôle technique, la coordination sécurité, les notices, le planning et le texte des plans. Une pièce trop longue garde les passages que l'analyse en a cités ; une notice ou un rapport, qu'elle ne lit pas, son début et le chapitre titré pour le lot. Une pièce que la rédaction n'a pas (dessinée, numérisée, tableur) lui est nommée : le mémoire ne prétend pas s'en être servi. Jamais un prix. 460 000 signes au plus ; un lot d'un dossier qui en compte neuf en reçoit 200 000, soit environ 0,19 $ d'entrée par mémoire (calcul, pas une mesure).
- **Une consigne par sujet.** Ce que la rédaction reçoit en tête de chaque appel tient en trois textes : les consignes générales (`services/ai/prompts.py`), les conseils d'écriture (`ai_skills/redaction-gagnante-btp`) et l'aide-mémoire du métier (`ai_skills/methodologie-par-corps-de-metier/references`, choisi par `services/corps_metier.py`). Aucun ne donne un nombre de pages, un plan, une tolérance, une durée ni un numéro de norme : la taille et le plan viennent de l'appel, les valeurs du dossier (`tests/test_memoire_entreprise.py`, `tests/test_corps_metier.py`). L'analyse ne reçoit que sa consigne (`DCE_PASS1_SYSTEM`, `DCE_PASS2_SYSTEM`), sans référentiel ni valeur d'usage : ce que la pièce n'écrit pas n'entre pas dans la réponse (`tests/test_exigences_sans_plafond.py`).
- **Un seul calendrier, une seule équipe** (`services/ai/memoire_appels.py`). Les parties du mémoire s'écrivent en même temps, sans se lire. Le premier appel rend donc, avec le préambule, une fiche commune que tous les autres suivent : semaines et effectif de chaque phase, personnes, choix techniques, engagements, et la partie qui détaille chaque sujet. Elle n'est ni imprimée ni gardée. Un mémoire court (4 500 mots au plus) s'écrit d'un seul tenant. « Refaire cette partie » reçoit le reste du mémoire, auquel elle se tient. Le planning dessiné va dans la partie qui détaille le planning.
- **Tout « Mon entreprise », rien d'autre** (`services/ai/memoire_entreprise.py`, `services/moyens_declares.py`). La rédaction, les dessins et l'écran « Rédiger » lisent les mêmes moyens : les listes de matériel et de véhicules, les effectifs, les habilitations, les qualifications et assurances en cours de validité, le service après-vente. Le nom des champs part en français, un document périmé ne part pas, un matériel décoché dans le plan non plus. La consigne interdit d'inventer un délai d'intervention, des horaires ou un taux : le passage reste « [À COMPLÉTER] ». La visite du site n'est dite faite qu'avec sa date, demandée à l'étape Rédiger.
- **Ce que le mémoire promet de lui-même** (`services/engagements_memoire.py`). « Relire mon mémoire » cherche, sans IA, les délais, les fréquences et les taux que le mémoire promet, et montre ceux que ni une pièce du dossier, ni le profil, ni les réponses de « Rédiger » ne donnent à propos de la même chose : retenue, l'offre s'exige.
- **Une réponse imprévue de l'IA.** Tout ce que la passe 1 rend passe par `schemas/marche.py` : un champ d'une autre forme est corrigé ou mis de côté, seul, et une exigence mal rangée reste une exigence (`schemas/compliance.py`, `RequirementFromAI`).
- **« Voir dans le dossier ».** Le passage d'une exigence est cherché en fin d'analyse et gardé avec elle (`compliance_items.ancre`), jusqu'à ce que sa pièce soit retirée ou remplacée. Celui d'un fait (remise, pénalités, additif) se cherche au clic (`POST /projects/{id}/passage`), dans le processus isolé de PDFium.

### 5.2 Resumability

Every step writes its outputs to Postgres **before** signalling the user that the step is done. If the worker dies mid-step, the next request re-reads the partial state and continues from the last successful sub-skill.

### 5.3 Parallelism

Within a step, independent skills run **in parallel** with `asyncio.gather`. Example for Step 3:

```python
admin, offer, tech, criteria, traps, visit, caution = await asyncio.gather(
    extract_admin(...),       # Skill #11
    extract_offer(...),       # Skill #12
    extract_technical(...),   # Skill #13
    extract_criteria(...),    # Skill #14
    detect_traps(...),        # Skill #17
    detect_visit(...),        # Skill #15
    detect_caution(...),      # Skill #16
)
```

Cost-cap and rate-limit guards run at the orchestrator level, not per-skill.

### 5.3bis Chunking anti-troncature (DCE volumineux)

Avant le fan-out des skills d'extraction, le `dce_analyzer` découpe les pièces volumineuses (CCAP/CCTP) en **documents entiers chunkés** avec **déduplication**, ce qui supprime le cap de troncature historique (~30k caractères) qui amputait l'analyse en prod. Couvert par `backend/tests/test_dce_chunking.py` ; mesures avant/après dans `docs/rag/PHASE0-*` (passage ~13 → ~118 exigences CCAP).

**Un CCTP de tous les lots en un seul fichier** se ramène au lot choisi (`services/ai/cahier_des_lots.py`), quand la ligne qui revient au bord de ses pages dit leur lot : l'analyse et la rédaction lisent les pages du lot, celles d'aucun lot (prescriptions communes), et les passages des autres lots qui le nomment (« regards en façade à la charge du lot VRD »). Au moindre doute (pages d'un lot en deux endroits, lot choisi introuvable, cahier de moins de 60 000 signes), le cahier entier. Mesuré sur un CCTP réel de 242 pages et dix lots : partage exact, trois à sept fois moins de texte par lot. Sans cette ligne au bord, les titres de partie suffisent quand chaque lot du règlement a le sien, une fois et dans l'ordre ; ce qui s'adresse à « chaque entreprise » ou à « tous les lots » reste alors avec le lot. Une pièce se lit jusqu'à 1 500 000 signes (`_SAFETY_MAX_CHARS`) ; au-delà, l'écran le dit. Tests : `test_cahier_des_lots.py`.

### 5.4 Idempotency

Every `POST` mutation accepts an idempotency key (UUID v4 from client). Replays with the same key return the cached result without re-running.

### 5.5 Live progress events (SSE)

Every skill invocation emits one or more progress events over a per-project SSE channel. The frontend connects to `/api/projects/{id}/progress` (SSE) and renders the checkpoint panel from event arrivals (see PRD §3.3.7 for UX).

**Event types:**

- `step_started` — `{ step_name, started_at }`
- `step_substep` — `{ step_name, substep_text, count? }`
- `step_completed` — `{ step_name, completed_at, summary }`
- `step_failed` — `{ step_name, reason }`
- `pipeline_stalled` — emitted after 60 s without any event on the current step; the Coach uses this to surface its explainer

**Storage:** every event is also appended to `projects.pipeline_progress` (JSONB) for replay if the SSE channel drops mid-pipeline. The frontend reconnects with `Last-Event-ID` and the backend resends from that point.

**WSL2 dev note:** SSE is implemented over HTTP/1.1 with `asyncio.to_thread`-wrapped emitters to avoid the long-running async-context timeout observed in WSL2 dev environments.

### 5.6 Contrôles déterministes avant le dépôt (fonctions B, 0 €) <!-- v2.6 -->

Aucun appel d'IA ; jamais bloquants (une ligne « À relire », le fichier part quand même dans le ZIP) ; projet de l'organisation vérifié (404 sinon).

- **Formulaire Word de l'acheteur, prérempli** (`services/formulaire_prerempli.py` : les règles ; `services/formulaires_preremplis.py` : la pièce et l'identité lues en base). `GET /api/projects/{id}/formulaires/{pièce}` rend l'acte d'engagement, le DC1, le DC2, le DC4, l'attestation de visite ou toute autre fiche en .docx, .doc, .odt ou .rtf avec ce que « Mon entreprise » déclare ; `…/apercu` dit ce qui est écrit et quels champs de « Mon entreprise » en feraient écrire davantage. Sans IA, rien en base, l'original intact. Seules des places vides de la partie du candidat sont remplies, chaque renseignement une fois ; jamais un prix, un compte bancaire, une case, une date ni une signature. Un CCAP ou un CCP « valant acte d'engagement » est ce modèle quand le dossier n'a pas d'acte à part (`services/cahiers_acheteur.vaut_acte`) ; il ne se rend qu'une fois, ses annexes et son tableau de prix avec lui. De même un « contrat » qui vaut acte d'engagement et CCAP ; l'acheteur en donne parfois un par groupe de lots, seul celui du lot ouvert se lit et se rend. Une ligne dont un mot n'est pas reconnu reste vide. Entre « pour mon propre compte » et « engage la société », la forme juridique décide ; inconnue, les deux restent vides. Un DC1 ou un DC2 reçoit aussi l'acheteur, l'objet et le lot lus dans le dossier, et les trois derniers chiffres d'affaires ; un acte d'engagement, le numéro du lot et son intitulé où une place les attend, page de garde comprise (« Lot concerné : ……… » d'une attestation aussi ; « tous les lots » coché d'avance par l'acheteur : la coche passe à cette ligne ; « ☐ Lot n° 5, ☐ Lot n° 6 » : celle du lot ouvert ; aucune autre case n'est jamais touchée). Quand l'acheteur demande l'un d'eux sans le joindre, ou ne le donne qu'en PDF, celui du ministère (`assets/formulaires/`, à remplacer quand la DAJ en publie un neuf) se télécharge par la même adresse, `dc1_template` ou `dc2_template` à la place de la pièce. Un acte d'engagement commun à plusieurs lots, sans aucune place pour dire lequel : `apercu` rend `lot_a_ecrire`, et la ligne demande de l'écrire en première page.
- **B7 — formulaire rempli, en PDF ou dans un format de traitement de texte** (`services/formulaires_remplis.py`, `services/controle_formulaire.py`) : à `POST /api/projects/{id}/checklist/{item}/upload-completed`, le texte (30 pages au plus) est lu dans le processus isolé, jamais dans l'API, et jamais conservé ; ni la raison sociale ni le SIRET du profil, ou scan sans texte → `status: "warning"`, champ calculé `a_relire`, et pourquoi dans `motif`. Le motif suit le fichier (`project_documents.controle`), pas la ligne : « Actualiser » ne le perd pas, et `details` reste le nom de la pièce. Un Word se compare aussi à son modèle (celui de l'acheteur, à défaut du ministère) : les cases d'identité où rien n'est écrit se disent (« Encore à écrire dans ce formulaire : courriel et SIRET »), au mot près, et rien au moindre doute (`formulaires_preremplis.encore_vides`). De même dans un acte d'engagement : la case de l'avance où ni l'acceptation ni le refus n'est coché (`services/case_avance.py`) et un délai proposé resté en pointillés (`services/delais_acte.py`). Un formulaire repris du marché d'avant se signale de même : un DC1 ou un DC2 dont la rubrique A nomme un acheteur écrit nulle part dans le dossier, un DC1 au nom d'un autre lot, un acte qui ne nomme plus l'acheteur de son modèle (`services/autre_marche.py`).
- **Le tableau de prix rendu, comparé à celui de l'acheteur** (`services/trame_des_prix.py`, sans IA, dans le processus de lecture). Au dépôt, chaque ligne à chiffrer de la trame est retrouvée par son chapitre, son numéro et son libellé : une ligne retirée, une quantité ou un libellé changés se disent à leur ligne et mettent le fichier « À relire » ; une ligne ajoutée est à savoir ; moins de la moitié des lignes reprises, c'est un autre tableau (le devis de l'entreprise, la trame d'avant l'additif). Une quantité que l'acheteur laisse vide, ou à zéro dans toute la colonne, et une désignation complétée ne sont pas des écarts. Deux tableurs ou deux Word se comparent, pas l'un à l'autre. Un ouvrage que l'acheteur laisse sans unité, alors qu'il en a une ailleurs, n'est pas un oubli de l'entreprise.
- **Les lignes que le total de l'acheteur oublie** (`services/additions_des_prix.py`, sans IA, hors de l'API). Lu dans les formules d'un `.xlsx`, d'un `.xlsm` ou d'un ancien `.xls` (`lecture_xls.formules_xls`), avant qu'un prix y soit : « Le total de la ligne 47 n'additionne pas « Installation de chantier » (ligne 9) », ou la compte plusieurs fois ; un chapitre oublié en entier se dit par son sous-total, et un total TTC qui additionne le hors taxes d'un autre bloc se dit aussi, comme un mot (« PM ») écrit là où la formule attend un nombre, qui mettra le total en erreur. Dit sur la ligne du tableau à l'étape Pièces (`GET /projects/{id}/tableaux-de-prix/{piece}/totaux`, `hooks/useTotauxAVerifier.ts`), puis au contrôle du tableau déposé si la formule y est encore. Options, variantes et tranches qui ont leur propre total : rien ; une formule qui n'est pas une simple addition couvre tout ce qu'elle cite. Jamais bloquant.
- **Le total du tableau de prix, retrouvé ou non dans l'acte d'engagement** (`services/montant_offre.py`). Au dépôt de l'acte, ses nombres sont gardés avec le fichier (`ProjectDocument.controle.montants`, moins ceux que l'acheteur y avait imprimés), sans le texte ; à la lecture de la liste, ils sont comparés au total lu dans la DPGF ou le DQE du même lot, tel quel ou réparti en deux à quatre montants (solution de base, options). La ligne dit le fait, jamais un avis sur un prix, et ne bloque rien ; un montant qui ne se retrouve pas se dit encore à l'Export. Muet pour un scan, et pour un estimatif dont le total ne se retrouve pas (accord-cadre). Un montant écrit en toutes lettres qu'aucun nombre du formulaire ne redit se dit aussi, tableau de prix déposé ou non (`services/montant_en_lettres.py`).
- **Formulaires et tableaux de prix remplis** : rangés avec les pièces du dossier (`project_documents.is_user_completed`), mais jamais mélangés à elles. Toute lecture du dossier reçu (écran Dépôt, lots, analyse, rédaction, sources) passe par `services/pieces_recues.py` ; `tests/test_formulaires_remplis_a_part.py` tient la liste fermée des autres. Le fichier déposé se nomme et se retire sur sa ligne, à l'étape Pièces.
- **Une ligne, un fichier** : le dernier déposé remplace le précédent, qui est effacé avec la confirmation de signature qui était la sienne. Le ZIP (`routers/export.py`, `_plan_du_zip`) emporte ce que porte la liste, une fois chacun, rien de ce qui est « Non concerné » ; une pièce va dans `01_Candidature` ou `02_Offre` selon son type, sinon selon l'exigence dont elle vient (un planning demandé avec l'offre part avec l'offre). Une photo (JPEG, PNG) y part en PDF, sans être recompressée (`services/image_en_pdf.py`) : des règlements déclarent irrecevable tout format autre que Word, Excel et PDF. Quand le règlement donne la liste fermée des formats admis et que Word n'y est pas, les pièces Word partent en PDF, sauf une pièce signée (`services/formats_du_pli.py`), et l'Export le dit avec sa phrase. Un formulaire signé sur place (attestation de visite) se dépose aussi en photo, rangée en PDF dès le dépôt ; un tableau de prix, non. Une ligne qui porte un formulaire survit à une liste refaite, même si la pièce n'est plus demandée, jusqu'à ce qu'on le retire.
- **Fiche de « Mon entreprise » jointe d'un geste** (`services/fiches_jointes.py`, `POST /api/projects/{id}/checklist/{item}/fiche`) : effectifs, matériel, chiffre d'affaires, chantiers. Le PDF est fabriqué depuis le profil, rangé au coffre-fort et relié à la ligne, et aux autres lignes vides que la même fiche couvre ; profil inchangé, le même document ressert. Un profil muet sur le sujet : 409, avec la rubrique à compléter.
- **Quelle pièce, quand, à quelle condition** : l'analyse l'écrit sur chaque exigence (`compliance_items.piece` : code d'une liste fermée, « au dépôt » ou « à l'attribution », condition ; `services/pieces_demandees.py`). `services/checklist_typology.py` en tire la liste : une pièce demandée plusieurs fois garde sa demande la plus forte et le passage qui la porte ; celles d'un sous-traitant, d'un cotraitant ou d'un tiers tiennent en une ligne par cas, « si vous êtes concerné » ; le DC1 porte la déclaration sur l'honneur. La lecture des CCTP (passe 2) ne l'écrit que pour un document à remettre avec l'offre ; un cahier qui se veut signé ne fait signer que lui. Une exigence administrative qui n'en dit rien (analyse d'avant la migration 0052) est classée aux mots-clés. Une pièce demandée aux seuls lots nommés en tête de sa phrase (« Lots 1 (Désamiantage) et 4 (Couverture) : … ») ne va pas sur la liste des autres ; une décomposition des prix demandée sous plusieurs noms fait une seule ligne, « ou devis » quand le règlement l'accepte et que l'acheteur ne donne pas de tableau pour le lot. Un devis demandé faute de tableau est le tableau de prix du lot, sous ce nom.
- **Une ligne par lot et par tableau** : l'acte d'engagement, la DPGF, le BPU et le DQE se remplissent lot par lot (`services/pieces_par_lot.py`, fonctions pures). Chaque ligne porte la trame de l'acheteur pour ce lot, à défaut la trame commune, jamais celle d'un autre lot ; un lot à deux tableaux a deux lignes, un tableau remis en Excel et en PDF n'en a qu'une ; une trame que le règlement ne cite pas a la sienne. Les annexes de l'acte d'engagement que le règlement énumère ne se redemandent pas : écrites à sa suite, elles partent avec lui ; données à part, elles partent telles quelles (`services/annexes_acte.py`). Les fiches et les CV que la trame du mémoire demande de joindre ont leur ligne (`services/annexes_du_cadre.py`). L'attestation de visite (`services/page_annexe.py`) ou le cadre à compléter (`formulaires_acheteur.pages_en_annexe`) mis en annexe du règlement se télécharge seul (`GET …/checklist/{ligne}/modele`). Une pièce que l'acte d'engagement promet « dans les conditions fixées au règlement » n'est réclamée au dépôt que si le règlement le dit. Tout écran lit la liste par `checklist_builder.lignes_du_dossier` : les pièces communes et celles du lot ouvert. La liste suit le dossier (`suivre_le_dossier` : autre lot ouvert, trame ajoutée, retypée ou retirée), choix et dépôts gardés.
- **Un seul emplacement pour le tableau de prix** : sa ligne, la même aux étapes Pièces et Déposer. `POST /api/projects/{id}/dpgf-upload` ne sert qu'à en ajouter un que le dossier ne demande pas ; sa ligne part avec lui.
- **Un tableau de prix à remplir quand l'acheteur n'en donne pas** (`services/tableau_vierge.py` : les lignes, sans IA ; `services/tableau_vierge_excel.py` : le classeur). `GET /api/projects/{id}/checklist/{ligne}/tableau-vierge` le rend, `…/apercu` dit ce qu'il porte. Ses lignes sont les articles du cahier des charges du lot, sous leurs titres et avec leurs mots : ceux des chapitres « description des ouvrages », ou, si le cahier n'est qu'à ce lot et n'en a pas, tous sauf les généralités. Une quantité n'est reprise que si l'article la dit telle et n'en dit qu'une. Les options du règlement et du cahier se chiffrent après les totaux, qui ne les comptent pas. Ni prix, ni taux de TVA. Un doute (deux cahiers de tous les lots, le même chapitre deux fois, moins de quatre lignes) : des lignes vides.
- **B9 — contrôle des fichiers du pli** : `GET /api/projects/{id}/export/controle-fichiers` (`routers/controle_depot.py`, `services/controle_fichiers_zip.py`), sur le **même plan que le ZIP** : « [À COMPLÉTER » restants (formulaires remplis, mémoire), noms qui cassent et chemins de plus de 150 caractères, taille comparée à la limite du règlement seulement si une exigence la porte. 30 pages lues au plus par PDF ; cache LRU de 512 entrées (chemin, taille, date de modification). Les noms du ZIP viennent de `services/export_naming.py` : aucun chemin ne dépasse 150 caractères, l'heure est dans le nom de l'archive ; chaque dossier est numéroté dans l'ordre du règlement (le mémoire à sa place), et un fichier dont le nom ne dit pas quelle pièce c'est prend celui de la pièce (`nom_de_la_piece` : « 03_RIB.pdf » pour « scan_0012.pdf ») ; une longueur imposée par le règlement (« moins de 30 caractères ») s'applique, extension comprise (`longueur_des_noms`, `nom_bref`) ; « le numéro du lot dans chaque nom » aussi, dans un marché qui a des lots (`avec_le_lot`).
- **B4 — exigences du mémoire** : `GET /api/projects/{id}/memoire/relecture` ajoute le bloc `exigences` (`services/exigences_memoire.py`) : exigences « offre » et « critères de notation » du RC reliées au paragraphe qui en parle (« Abordée » / « À vérifier » / « À couvrir »), élément par élément pour une exigence qui énumère. Les règles de la consultation (validité des offres, variantes, visite, langue, cadre à utiliser) et les autres pièces à remettre (`compliance_items.piece`) n'y sont pas. Le rapprochement (`services/passages_memoire.py`, le même que pour les sous-critères) pèse chaque mot selon sa rareté dans le mémoire et lit les titres et intertitres, sans les mots qui disent comment la demande est jugée ou ce qu'elle vaut : il dit où le sujet est abordé, jamais qu'il est traité. « À couvrir » mène à la partie qui attend l'information (« [À COMPLÉTER : …] ») quand il y en a une.
- **Ce que le mémoire attend de l'entreprise** : `POST /api/projects/{id}/memoire/informations` (`services/informations_memoire.py`). Une information que la rédaction ne connaît pas s'écrit « [À COMPLÉTER : suppléant du chef de chantier] », avec les mêmes mots partout ; la relecture ne la demande qu'une fois et la réponse prend la place de tous ses passages. Elle reste dans `memoires_techniques.variables` : une partie refaite ou une nouvelle version la reçoit et ne la redemande pas.
- **B3 — votre équipe face au dossier** : `GET /api/projects/{id}/equipe` (`routers/equipe_dossier.py`, `services/equipe_dossier.py`) : SST, CACES, AIPR, habilitation électrique, amiante, travail en hauteur, Qualibat, RGE cités par le dossier, en face des habilitations, qualifications et certifications du profil (« Dans votre profil » / « À confirmer »), chacun avec sa source.

### 5.7 Marque des textes rédigés par l'IA (règlement UE 2024/1689, article 50)

Le mémoire est le seul document livré que l'IA rédige : son Word et son PDF portent la marque, par tous les chemins (export, dossier de candidature, « Exporter mes données »).

- **Où** (`services/marque_ia.py`) : la propriété `DigitalSourceType` = `compositeSynthetic`, vocabulaire public de l'IPTC. Dans le Word, une propriété personnalisée (`docProps/custom.xml`), posée par `build_memoire_docx` ; dans le PDF, les métadonnées XMP, posées par `docx_to_pdf` après LibreOffice, qui perd la propriété du Word. Elle ne nomme ni l'entreprise ni l'outil. Un PDF qui ne se marque pas part sans marque, avec une ligne `ERROR`.
- **La seconde couche** : le filigrane que le fournisseur du modèle met dans les mots, qui survit à une copie du texte. Il est fiable tant que la rédaction n'envoie ni `temperature`, ni `top_p`, ni `top_k`.
- **La lire** : page publique `/verifier-un-document` (`frontend/src/lib/marqueIA.ts`), dans le navigateur, sans envoi. L'article demande ce moyen autant que la marque.
- **Limites** : un Word retouché puis enregistré en PDF par un autre logiciel peut perdre la marque du fichier (l'export PDF de Synorix la garde) ; rien ne la signe.
- **Un nouvel export qui contient du texte rédigé par l'IA passe par ce module.** Les fiches de « Mon entreprise » n'en ont pas besoin : l'IA n'y a que relu les mots du client.

---

## 6. Skills System Architecture

### 6.1 Skill as a unit of code

A skill = a Python module with a strict interface:

```python
# backend/skills/extraction/exigences_admin.py

from pydantic import BaseModel
from synorix.ai import Client
from synorix.skills.base import Skill, SkillInput, SkillOutput

class Input(SkillInput):
    project_id: int
    rc_text: str
    ccap_text: str | None
    ae_text: str | None

class AdminRequirement(BaseModel):
    type: str
    description: str
    source_doc: str
    source_page: int

class Output(SkillOutput):
    requirements: list[AdminRequirement]

class ExtractionExigencesAdmin(Skill):
    name = "extraction-exigences-administratives"
    model = "claude-sonnet-4-6"
    version = "1"
    system_prompt_path = "prompts/extraction_admin.md"   # produced via NotebookLM

    async def run(self, inp: Input, *, client: Client) -> Output:
        prompt = self._build_prompt(inp)
        raw = await client.complete(self.model, self.system_prompt, prompt, schema=Output)
        return Output.model_validate(raw)
```

Strict invariants:

- One file per skill — no shared "extraction-utils" module that mutates behaviour.
- `Input` and `Output` are Pydantic models, **validated on both sides**.
- `system_prompt_path` points to a markdown file populated from NotebookLM during skill creation. **The system prompt is never inlined in Python.**
- Every skill is unit-testable against fixtures (real DCE excerpts).

### 6.2 Skill registry

A single Python registry maps `skill_name` → `Skill` class. The orchestrator (Step 3, Step 4, etc.) calls skills **by name** — never by direct import. This makes A/B testing different model assignments or prompt variants trivial.

```python
# backend/skills/registry.py
SKILLS: dict[str, type[Skill]] = {
    "extraction-exigences-administratives": ExtractionExigencesAdmin,
    ...
}

async def invoke(name: str, inp: SkillInput, *, client: Client) -> SkillOutput:
    skill = SKILLS[name]()
    return await skill.run(inp, client=client)
```

### 6.3 Skill creation flow (build-time, NotebookLM-driven)

```
┌───────────────────────────────────────────────────────────────┐
│  Claude Code (build session)                                   │
│                                                                 │
│  1. Read SKILLS_REGISTRY_V2.md entry for skill N                │
│  2. Connect to NotebookLM MCP                                   │
│  3. Ingest the suggested sources                                │
│  4. Ask the "Question NotebookLM" — collect expert answer       │
│  5. Draft the system prompt from the answer                     │
│  6. Write backend/skills/<category>/<name>.py                   │
│  7. Write fixtures + tests                                      │
│  8. pytest backend/skills/<category>/test_<name>.py             │
└───────────────────────────────────────────────────────────────┘
```

At **runtime**, NotebookLM is **not** involved. The expert knowledge it provided has been baked into the system prompt of the skill.

### 6.4 Skill caching at runtime

Two levels:

1. **Anthropic prompt cache** (5-min TTL) — the static part of every skill prompt (system instructions + reference fixtures).
2. **Output cache** (Redis, 24h TTL) — for deterministic skills on identical input (e.g., `detection-plateforme-depot` on the same RC text). Skip for non-deterministic skills (e.g., memo generation).

### 6.5 Versioning

Each skill carries a `version` field. A change to system prompt → `version` bumps. Postgres logs `skill_name, version, model, input_hash, output` for every invocation, enabling:

- Replay an exact prior run
- A/B test versions
- Identify regressions

### 6.6 Skill generation strategy — NotebookLM static snapshot <!-- v2.1 - notebooks 17/5/26 -->

NotebookLM is consulted **only at build time**, never at runtime. The workflow that converts validated notebook expertise into deployable skill code:

```
┌──────────────────────────────────────────────────────────────────┐
│  BUILD TIME (dev, on demand)                                      │
│                                                                    │
│  1. Operator opens NotebookLM workspace (magaaa.dev@gmail.com)    │
│  2. Notebook (e.g., N6 Pièges/Jurisprudence) is verified —        │
│     all expected sources present, validation score ≥ 9/10         │
│  3. Operator asks the skill's "Question NotebookLM"               │
│  4. Operator copies validated answer → `prompts/<skill>.md`       │
│  5. Operator writes `backend/skills/<cat>/<name>.py` with         │
│     Pydantic Input/Output + skill class loading the .md prompt    │
│  6. Operator writes fixtures + tests; pytest                      │
│  7. Skill `version` bumps; deploy                                  │
└──────────────────────────────────────────────────────────────────┘

┌──────────────────────────────────────────────────────────────────┐
│  RUNTIME (production)                                              │
│                                                                    │
│  Anthropic API call uses the frozen prompt from <skill>.md        │
│  NotebookLM is NEVER called                                       │
│  Determinism, latency, cost — all preserved                       │
└──────────────────────────────────────────────────────────────────┘
```

**Why static and not live (RAG against NotebookLM):**

| Concern | Static snapshot | Live NotebookLM RAG |
|---|---|---|
| Determinism | ✅ frozen prompt → reproducible | ❌ source set drifts |
| Latency | ✅ direct Anthropic call (1–5 s) | ❌ +5–15 s per skill call |
| Cost | ✅ included in ~€1/AO measured cost | ❌ adds €0.05–0.20/AO |
| Audit / compliance | ✅ prompt is in git, replayable | ❌ retrieval drift is opaque |
| Anthropic prompt cache | ✅ hot, ~80% hit ratio | ❌ broken by varying retrieved chunks |

**Refresh process when a notebook source is added (e.g., new CE ruling, new DTU revision):**

1. Add the source to the appropriate notebook in NotebookLM.
2. Re-run the notebook's validation question(s).
3. If the answer materially changes, regenerate `prompts/<skill>.md` for affected skills.
4. Bump each affected skill's `version`; redeploy.
5. Update `NOTEBOOKS_REGISTRY.md` with the new source entry.

**V2 ambition** — automate the change-detection: an Obsidian + RSS regulatory-watch system that auto-suggests new sources to add to NotebookLM when CE / CAA / TA decisions, DTU updates, or DAJ guides are published. Out of V1 scope.

---

## 7. Security — Non-Negotiables

### 7.1 Authentication & Sessions

- Clerk-issued JWT, verified server-side via Clerk public keys.
- Cookies (Clerk session cookie) **HttpOnly + Secure + SameSite=Strict**.
- No tokens in `localStorage`.
- MFA optional V1.0; **required to open coffre-fort** in V1.5.

### 7.2 Authorisation

- Every API route resolves the user's `account_id` server-side from the JWT.
- Every query has `WHERE account_id = :current_account_id`. **No exceptions.**
- Plan Business: 5 seats, two roles (`admin` / `member`). Sidebar write-permissions limited to `admin`.

### 7.3 Input validation

- Every API endpoint receives a **Pydantic v2 model** with strict mode.
- File uploads validated for MIME, magic-bytes, size (5 GB max).
- ZIP entries scanned for path traversal (`..`, absolute paths) before extraction.

### 7.4 SQL injection

- **Zero** string-concatenated SQL. All queries parameterised via SQLAlchemy.
- No `text(f"...{user_value}...")` patterns. PR checks block any `f"...{}..."` near `sa.text`.

### 7.5 XSS

- React handles auto-escaping for rendered content.
- The PDF viewer and the rich-text memo editor (TipTap) sanitise content via DOMPurify before insertion.
- Generated `.docx` and `.pdf` never embed raw HTML from user input.

### 7.6 CSRF

- All state-changing requests carry the Clerk session cookie + a CSRF double-submit token (Clerk-issued). Server validates both.

### 7.7 Secret management

- All secrets via env vars; **never** committed.
- `.env.example` ships with placeholder keys only.
- VPS env vars set via systemd unit file `EnvironmentFile=`.
- Stripe webhook signature verified per request.
- **Stripe webhook endpoint IP-allowlisted** (Stripe published IP ranges) at the Nginx level; webhook signature additionally verified per request in FastAPI.
- **Two distinct Anthropic API keys to support WSL2 development:**
  - `ANTHROPIC_API_KEY_PROD`: IP-locked to the Hostinger VPS public IP via the Anthropic Console. Used only on production.
  - `ANTHROPIC_API_KEY_DEV`: unrestricted, but capped at €50/month via Anthropic Console spending limit. Used in WSL2 dev and CI.
  Keys are never swapped between environments. The frontend never holds either.

### 7.8 Encryption

- **Échanges** : TLS 1.2 ou 1.3 (`deploy/nginx/synorix.conf`), HSTS deux ans ; e-mails en STARTTLS, certificat vérifié.
- **Sauvegardes** : chiffrées avant de quitter le serveur (restic, §10.3).
- **Sur le serveur** : ni la base ni les fichiers du coffre-fort ne sont chiffrés. Qui tient le serveur les lit, et la politique de confidentialité ne promet pas le contraire. Un chiffrement des pièces du coffre-fort par l'application reste à décider.

### 7.9 CSP & headers

```
Content-Security-Policy:
  default-src 'self';
  script-src 'self' 'wasm-unsafe-eval' https://clerk.synorix.tech https://js.stripe.com;
  style-src 'self' 'unsafe-inline';
  img-src 'self' data: blob: https://*.synorix.tech;
  font-src 'self';
  connect-src 'self' https://api.anthropic.com https://*.clerk.dev https://api.stripe.com;
  frame-ancestors 'none';
  base-uri 'self';
  form-action 'self';
  upgrade-insecure-requests
Strict-Transport-Security: max-age=63072000; includeSubDomains; preload
X-Content-Type-Options: nosniff
Referrer-Policy: strict-origin-when-cross-origin
Permissions-Policy: camera=(), microphone=(), geolocation=()
```

> **Politique réelle** (le bloc ci-dessus est le design d'origine : le navigateur n'appelle jamais `api.anthropic.com`) : celle du front est dans `deploy/nginx/synorix-entetes.conf` (**bloquante** depuis le 12/11/2026, `Content-Security-Policy`, commit `14cfc24` ; retour en observation en une ligne : `docs/DEPLOYMENT.md` § 8), les rapports arrivent sur `POST /api/csp-rapport` (`routers/csp_rapport.py` : 8 Ko au plus, limité par IP, seules la directive et l'origine bloquée sont journalisées) ; celle des réponses de l'API est posée par `main.py`. Garde-fou : `frontend/tests/csp-origines.test.ts` vérifie que toute origine nommée dans `src/` est connue de la politique (`e8feba1`).

**Middlewares en ASGI pur**, jamais `BaseHTTPMiddleware` : il termine proprement une réponse dont l'envoi vient d'échouer, et le navigateur garde un fichier amputé en le croyant complet (`tests/test_envoi_coupe.py`).

### 7.10 Server-side validation, always

Even if the frontend validates a field, the backend **revalidates**. The frontend is a convenience layer, not a security boundary.

### 7.11 Rate limiting

- **Nginx, par IP** : `limit_req` 20 requêtes/s, rafale 40 (`deploy/nginx/synorix.conf`) ; au-delà, 503 avec une réponse en français (`deploy/nginx/synorix-proxy.conf`).
- **API, par minute** : **un seul** limiteur slowapi pour toute l'appli (`services/rate_limit.py`). Clé = **organisation** quand la requête est authentifiée (posée par `get_auth_user`, liée à un jeton validé), sinon IP. Stockage Redis en production (compteurs partagés), mémoire en test et en `DEBUG`. Redis tombé : repli sur un compteur en mémoire du processus (S-10), **une** ligne `ERROR` à la panne et une au retour (R-05), jamais de 5xx. Limite commune : 600/min par IP. **Toute route coûteuse a la sienne** (`@limiter.limit`) : elle reçoit un fichier, appelle le modèle, le paiement, les cartes ou l'INSEE, lance LibreOffice ou un fil (`tests/test_limites_audit_7.py` les reconnaît à leur code et refuse une route nue). Par exemple : dépôt d'une pièce d'AO 60/min (un dossier s'envoie fichier par fichier), analyse 5/min, rédaction du mémoire et « Refaire » 3/min, réécriture d'un passage 10/min, page de paiement et portail 10/min, suppression du compte 5/min ; les écrans qui relisent en boucle (`GET …/lots`, `GET …/checklist`) 240/min ; `POST /api/csp-rapport` et `POST /api/erreurs-interface` (20/min) limités par IP. Au-delà : 429, « Trop de demandes à la suite. Réessayez dans … » dans `detail`, l'attente réelle dans `Retry-After` ; aux deux dépôts fichier par fichier (dossier d'un AO, coffre-fort), l'écran affiche cette attente et reprend l'envoi seul (`lib/repriseEnvoi.ts`).
- **Plafonds du jour, par organisation, toutes offres** (distincts du **quota commercial** §8.10 / PRD §6), comptés sur 24 h glissantes **avant** l'appel (`services/plafonds_ia.py`, réglables, `0` coupe) : `PLAFOND_JOUR_ANALYSES` 20 et `PLAFOND_JOUR_MEMOIRES` 20 lancements (analyses remboursées comprises), `IMPORT_MEMOIRE_MAX_PAR_JOUR` 5, `REFORMULER_MAX_PAR_JOUR` 30, `PLAFOND_JOUR_QUESTIONS` 10 ; dans le code : « Refaire cette partie » 10 (`REFAIRE_MAX_PAR_JOUR`) et réécriture d'un passage 60 (`REECRIRE_MAX_PAR_JOUR`, `routers/memoire.py`). Au-delà : 429 « Plafond du jour atteint… Il se remet à zéro demain. »

### 7.12 Audit log

Every privileged action (login, sidebar edit, document download, billing change) logs to a separate Postgres table **`audit_logs`** (`models/audit_log.py`) with `user_id, organization_id, action, target_type, target_id, extra (JSON), created_at`. La même table compte les plafonds du jour (une ligne par demande, avant l'appel, §7.11), les fonctions C (`<action>.echec` quand le fournisseur échoue) et garde la trace des abonnements arrêtés par une demande de suppression (D23, §7.13). Une ligne vit 24 mois (§7.13).

### 7.13 Data retention & deletion

- **Copie de toutes les données** (Paramètres > Compte > « Exporter mes données », réservée à l'administrateur, toutes offres, abonnement terminé compris ; `services/export_donnees.py`) : `POST /api/users/me/export` rend une adresse signée, liée au compte et valable deux minutes, que le navigateur ouvre lui-même (`GET /api/files/export`). L'archive ZIP s'écrit au fil de l'envoi, sans copie sur le disque ni connexion à la base tenue : fichiers, mémoires en Word, toute table liée à l'organisation en JSON (déduites des modèles, comme pour la suppression), `LISEZMOI.txt`. Ce qui n'en fait pas partie est écrit dans ce module, avec sa raison. L'entreprise en est avertie (appli et e-mail) ; `audit_logs` porte `compte.export`. Un client qui n'entre plus dans son compte : `docs/BACKUP_RECOVERY.md` § 4.
- **Suppression du compte** (`DELETE /api/users/me`, réservée à l'administrateur de l'entreprise : 403 pour un membre ; `services/resiliation_compte.py`, `services/suppression_compte.py`) :
  - **sans abonnement payant vivant** : suppression **immédiate**. Les pages de paiement encore ouvertes sont d'abord fermées et les abonnements non payés résiliés chez le fournisseur (échec → 502, rien supprimé) ; puis toutes les tables liées à l'organisation (déduites des modèles), en une transaction, fichiers effacés après le commit ; puis l'utilisateur Clerk (échec journalisé, suppression acquise).
  - **avec un abonnement payant vivant** (`active`, `trialing`, `past_due`) — **décision D23** (CGV 7.1-7.2 : accès ouvert jusqu'à la fin de la période payée, mois entamé non remboursé) : suppression **programmée**. Chaque abonnement vivant est arrêté à l'échéance (`at_period_end`), la date est posée sur `organizations.suppression_prevue_le` (migration `0035`), rien n'est effacé. Exécution au webhook `customer.subscription.deleted` seulement s'il y a une demande et que le fournisseur, relu, confirme qu'aucun abonnement payant ne vit encore ; la demande est alors relue sous verrou (`relire_sous_verrou`) : annulée entre-temps, rien n'est effacé ; filet quotidien du beat `suppressions-comptes-echues-daily` → `tasks.suppression_comptes.executer_suppressions_echues`. `GET /api/users/me/suppression` dit ce que le dialogue annonce ; `POST /api/users/me/annuler-suppression` reprend **un seul** abonnement parmi ceux que la demande a arrêtés (trace dans `audit_logs`) ; une reprise depuis le portail retire la demande (état relu chez le fournisseur). Une seconde demande ne change rien (même réponse) ; l'annulation reste possible tant que l'organisation existe, même après la date ; le filet retire une demande échue dont un abonnement payant renouvelle de nouveau (relu). Chaque retrait s'écrit au journal d'audit (`compte.suppression_retiree`). `/api/billing/quota` porte `suppression_prevue_le`.
- **AO supprimés** : lignes et fichiers purgés après `SYNORIX_PURGE_AO_JOURS` (30) par la tâche quotidienne `purge-ao-supprimes-daily` (`services/purge_ao.py`) ; simulation (comptes au journal, rien supprimé) tant que `SYNORIX_PURGE_AO_ACTIVE=0`. Les tables à vider se déduisent des modèles, comme pour la suppression du compte : le projet et toute ligne qu'une clé étrangère lui rattache (pièces, exigences, checklist, mémoire, plan de mémoire) ; une table qui doit survivre à l'AO ne porte donc pas de clé étrangère vers lui (`quota_consumptions`). Chaque AO est revérifié sous verrou juste avant d'être effacé, puis : lignes, fichiers, validation. Un refus de la base ne coûte aucun fichier ; un dossier en échec est repris au passage suivant. Un échec, un dossier laissé de côté et, le lundi, une simulation qui laisse des AO sur le serveur partent à l'exploitant (`ALERTES_EMAIL`), en comptes seulement. Les notifications gardent le nom de l'AO (aucun lien vers le dossier), 12 mois au plus.
- **Pièces du coffre-fort, références, qualifications supprimées** (`services/purge_corbeille.py`) : même délai, même interrupteur et mêmes gardes que les AO. Partent la ligne, ce qu'une clé étrangère obligatoire lui rattache (lecture automatique, propositions) et le fichier, sauf s'il sert encore ailleurs ; une clé facultative est vidée, et la pièce de checklist qu'elle fournissait redevient à fournir.
- **Comptes sans visite depuis 24 mois** (`services/comptes_inactifs.py`) : un abonnement terminé laisse le compte ouvert, en offre gratuite. `GET /api/auth/me`, appelée à chaque ouverture de l'appli, note la visite (`organizations.derniere_visite_le`, migration `0040`, une écriture par jour au plus). Sans visite : un e-mail 30 jours avant, un rappel 7 jours avant, puis la suppression du compte ; une visite remet tout à zéro. Avant chaque étape, Clerk (dernière activité des personnes) et Stripe (abonnement vivant) sont relus : l'un ne répond pas, le compte attend le lendemain. Même interrupteur que les AO ; 50 comptes par jour au plus ; l'exploitant reçoit les identifiants des comptes prévenus et supprimés.
- **Durées à l'âge seul** (`services/durees_conservation.py`), toujours appliquées : journal d'audit 24 mois, notifications 12 mois, registre des AO offerts 3 ans, images d'aperçu 30 jours après leur dernière lecture. Ces quatre durées, la corbeille et les comptes sans visite passent dans une seule tâche, `durees-de-conservation-daily` : un échec n'arrête pas les suivantes.
- **Sauvegardes** : ce qui est effacé en a disparu au bout de 155 jours au plus, 337 pour une ligne de journal (§10.3).
- **Journal des effacements** (`services/journal_effacements.py`) : une sauvegarde fait revenir ce qui a été effacé depuis. Chaque geste (compte supprimé, suppression programmée ou annulée, corbeille, personne retirée de l'équipe) laisse donc, **après le commit**, une ligne hors de la base : `uploads/_journal/effacements.jsonl`, date et identifiants seulement, 215 jours. Les gestes sur un compte partent aussi par e-mail à l'exploitant. Après une restauration, `scripts/rejouer_effacements.py` (`services/rejeu_effacements.py`) compare et refait ce qui manque ; la tâche quotidienne des suppressions alerte tant que la base contredit le journal. Procédure : `docs/BACKUP_RECOVERY.md` § 3.

---

## 8. Performance — Non-Negotiables

### 8.1 Pagination

- Every list endpoint uses **cursor pagination** (`WHERE id < :last_id`), never `OFFSET`.
- Default page size 50, max 200.

### 8.2 Caching

- Redis for: hot-read company profile, hot-read coffre-fort index, Coach session scratch.
- TTLs:
  - Company profile — 5 min (invalidated on update)
  - Coffre-fort index — 1 hour (invalidated on update)
  - Anthropic prompt cache — 5 min (managed by Anthropic)

> **État du code (12/11/2026).** Le cache des lectures chaudes est **en mémoire du processus** (`services/cache.py`, dictionnaire à durée de vie), pas dans Redis ; les événements de progression passent par une file du processus (`services/progress_bus.py`), d'où l'API à un seul processus (§1).

### 8.3 Indexes

See [§4](#4-database-schema). Every query path in the user-facing flow has been mapped to an index. EXPLAIN ANALYZE runs in CI for any new migration touching > 1M rows.

Migration `0037` (index de lecture à l'échelle, 12/11/2026) : `ix_notifications_org_created` (`organization_id`, `created_at`) pour la cloche ; extension `pg_trgm` et index GIN trigrammes `ix_avis_veille_objet_trgm` / `ix_avis_veille_acheteur_trgm` pour la recherche de la veille (PostgreSQL seulement). `alembic check` passe sur une base neuve (`tests/test_alembic_check_r02.py`) et `downgrade base` aussi (`tests/test_migrations_aller_retour_r01.py`).

### 8.4 Eager loading

SQLAlchemy `selectinload` on every relationship traversed in a list view. PR checks reject obvious N+1 patterns.

### 8.5 Streaming

All AI generation streams via SSE. The frontend renders progressively; no spinner > 2 s.

### 8.6 `asyncio.to_thread`

Every Anthropic SDK call wraps in `asyncio.to_thread` — even though the SDK exposes async, this prevents WSL2 event-loop starvation during dev. In production we re-evaluate, but the wrapping is harmless.

**Rien n'attend sur la boucle d'événements.** L'API tourne dans un seul processus : ce qui attend sur sa boucle fait attendre tous les clients, et deux demandes qui s'y attendent l'une l'autre la figent jusqu'au redémarrage (deux analyses lancées ensemble sur un AO, reproduit sur PostgreSQL). D'où trois règles, tenues par `tests/test_api_jamais_figee.py` :

- une route qui attend la base ou le réseau s'écrit en `def` : FastAPI la joue dans un fil (devis et lancement de l'analyse, « Générer », « Refaire ») ;
- dans une route `async` (réception d'un fichier), une écriture qui prend un verrou va dans une fonction jouée par `asyncio.to_thread`, après les contrôles longs ;
- aucun verrou n'est attendu plus de 15 s (`database.ATTENTE_VERROU_S`, `lock_timeout` de PostgreSQL) : au-delà, 503 avec une phrase et `Retry-After` (`services/base_occupee.py`), et une ligne `ERROR` au journal.

Lancements d'une même entreprise : verrou de l'organisation (`quota.advisory_org_lock`), puis ligne de l'AO, toujours dans cet ordre.

**Exécuteur nommé et borné (R-04).** Par défaut, asyncio prend `min(32, cpu + 4)` fils (6 sur les 2 vCPU du KVM 2, 5 sur 1 vCPU), partagés par tous les `to_thread` (appels courts à l'IA, copies vers le coffre, aperçus PDF). `services/executeur.py` pose au démarrage de l'API (`lifespan=cycle_de_vie`, `main.py`) un `ThreadPoolExecutor` de `SYNORIX_FILS_TO_THREAD` fils (16 par défaut, borné à 64). Il y monte aussi les routes et sort le code chargé du ramasse-miettes : chacun des deux figeait l'API 0,2 à 0,6 s, à la première demande et de temps en temps ensuite. Les longs travaux (analyse, mémoire, « Refaire ») tournent, eux, dans un fil démon détaché de la requête (`threading.Thread`, `routers/analysis.py`, `routers/memoire.py`).

### 8.7 Bundle size (frontend)

- Code-split per route (React.lazy + Suspense)
- Tailwind purge enabled (`content` configured)
- TipTap and Handsontable lazy-loaded only when entering the editor pages
- Target: initial JS < 200 KB gzipped

### 8.8 Image optimisation

- Memo photos resized server-side to max 1920 px wide on upload
- WebP served via Nginx where supported

### 8.9 Postgres tuning

V1.0 — sized for the KVM 2 (8 GB RAM total, shared with FastAPI + Redis + Celery + transient PDFium spikes; source of truth: `deploy/postgres/synorix.conf`):

- `shared_buffers = 1 GB` (~12% of RAM, leaves headroom for analysis spikes)
- `effective_cache_size = 4 GB`
- `work_mem = 16 MB`
- `maintenance_work_mem = 256 MB`
- `random_page_cost = 1.1` (SSD)
- `max_connections = 80` (one API process: no connection pooler in V1.0)

### 8.10 Cost guard

Two distinct dimensions: **customer-visible quota** (Vision V1 FINALE, billing-facing) and **internal AI hard ceiling** (cost-protection, invisible to user).

- **Customer-visible quota** (§4.3 `quota_consumption`, PRD §6) — **deux compteurs mensuels**, source unique `services/quota.py` (`PLAN_LIMITS`) = `frontend/src/lib/offres.ts` (grille du 2026-11-11, plus aucune offre illimitée) :
  - Essai : **1 analyse + 1 mémoire**, une seule fois (1 AO offert) ; Essentiel **5 + 5** ; Pro **30 + 30** ; Business **70 + 70** par mois (1 lot = 1 mémoire = 1 unité). Fenêtre mensuelle = période payée de l'abonnement : l'ancre (`organizations.subscription_started_at`) est le cycle de facturation relu chez Stripe (`billing_cycle_anchor`, `quota.poser_ancre`). Changer d'offre ne l'ouvre jamais à neuf : les unités déjà utilisées de la période restent comptées (une baisse d'offre au-delà du nouveau quota bloque jusqu'au renouvellement). Elle tourne à la date de renouvellement même sans événement de Stripe.
  - **Pas d'overage facturé en V1.** Au dépassement : 402, **blocage doux + offre supérieure** ; Business (offre la plus haute) : « Il peut être relevé sur demande. » Jauges plafonnées (« 30 sur 30 »).
- **Plafonds du jour, toutes offres** : §7.11 (20 analyses et 20 mémoires lancés par jour et par organisation, etc.).
- **Budget d'IA du jour (filet invisible, S-01)** — `services/budget_ia.py` : somme de `couts_ia.cout_eur` sur 24 h glissantes **plus** les réservations en cours, par organisation ; au-delà de `BUDGET_IA_JOUR_EUR` (60 €), 429 « Plafond du jour atteint. Il se remet à zéro demain. » sur chaque route qui appelle le modèle (`Depends(exiger_budget_ia)`, liste fermée tenue par `tests/test_budget_ia_s01.py`). Au lancement, une réservation forfaitaire (analyse 3 €, mémoire 1,5 €, « Refaire » 0,5 €, appel synchrone 0,2 €) est posée sous un verrou par organisation ; le travail la règle à la fin, dans la même transaction que la dépense réelle (`couts_ia.enregistrer_collecte`, réussite comme échec) ; une réservation orpheline ne compte plus après `BUDGET_IA_RESERVATION_MINUTES` (120). Les lectures des dépôts de Mon entreprise et le filet des lots sont **reportés** au lieu d'être refusés (`depot_budget.raison_de_report`). Un modèle sans tarif est compté au tarif le plus cher.

Breaches surface as a Coach explainer: *"Limite quotidienne atteinte, reprise à minuit. Besoin d'une augmentation ? Contactez-nous."* (premium-silent tone — never blame the user, never mention cost).

---

## 9. Observability

### 9.1 Suivi des erreurs — Sentry

> **État du code (20/12/2026).** Câblé, **éteint tant que `SENTRY_DSN` est vide** (le SDK n'est alors pas importé).
> Créer le projet et poser l'adresse sont une étape de la mise en ligne (`docs/DEPLOYMENT.md` § 12.3 et § 14, où sont
> aussi les plafonds chiffrés et les essais). Jamais vérifié : un vrai projet Sentry et ses alertes par e-mail.

- **Un seul module**, `services/suivi_erreurs.py`. `initialiser(role)` est appelé par l'API à l'import de `main.py`,
  par le worker (`celeryd_after_setup`) et par le beat (`beat_init`, `tasks/check_expiry.py`). Partent : les exceptions
  non rattrapées (routes, fils détachés de l'analyse et du mémoire, tâches planifiées) et les lignes `ERROR` du
  journal, dont les deux « ALERTE plafond IA » de `services/budget_ia.py`.
- **Erreurs seulement** : ni traces de performance, ni journaux, ni sessions, ni fil d'Ariane, ni cartes de source.
- **Rien de personnel ne part.** Chaque événement est **reconstruit** à partir d'une liste fermée de champs
  (`reduire`) : type et message de l'erreur, pile sans variables locales, chemin de la route sans chaîne de requête,
  commit déployé (lu dans `.git`, sans lancer git), environnement, balises `role`, `org` (identifiant de
  l'organisation) et `genre`. Ni en-têtes, ni cookies, ni corps, ni adresse IP, ni utilisateur. Les textes libres
  passent par `masquer` (adresses e-mail, jetons, clés, signatures d'URL, noms de fichiers, adresses IP, numéros
  longs) et sont coupés à 300 caractères.
- **Plafonds** par endroit du code et par famille (`serveur`, `interface`), par heure et par jour, tenus dans chaque
  processus **et** en commun dans Redis (un script atomique) ; Redis muet, chaque processus compte seul.
- **Interface** : aucun SDK tiers dans le navigateur, la CSP ne change pas. `lib/signalerErreur.ts` envoie les erreurs
  d'écran, de script et de promesse à `POST /api/erreurs-interface` (`routers/erreurs_interface.py` : publique,
  20/min par IP, corps de 16 Ko au plus, champs bornés et nettoyés), qui en écrit une ligne au journal et relaie un
  événement réduit (`role` = `interface`). Les piles sont celles du code servi, minifié.
- **Essai de la chaîne** : `POST /api/ops/erreur-volontaire` (jeton `METRICS_TOKEN`) lève une erreur dans l'API, ou
  dans le worker avec `?ou=worker` (`tasks/essai_suivi.py`).

### 9.2 Journaux du serveur

- **Une ligne par requête** (`services/journaux.py`, `log_config.json`) : adresse IP, organisation, utilisateur,
  méthode, chemin, code, durée jusqu'au début de la réponse. Un middleware ASGI, le plus à l'extérieur, ouvre une fiche
  par requête ; `get_auth_user`, `get_auth_user_short` et la signature d'un fichier la remplissent (`identifier`) ; le
  format d'accès d'uvicorn la relit. Un fichier y est désigné par son identifiant, jamais par son nom ni sa signature.
- **Lignes de l'appli** (API, worker, beat) : bibliothèque standard, texte libre. Un appel au journal ne cite pas ce
  qu'un client a écrit ou déposé : une pièce s'y dit par son identifiant (`fichier_sans_nom` quand on n'a que son
  chemin), une erreur par `motif(exc)` (type, endroit du code, code de réponse, contrainte de la base ; le texte
  seulement pour les API de l'IA et du paiement). `tests/test_journaux_sans_contenu.py` refuse le reste. Filet : tout
  passe à la sortie par les masques du suivi des erreurs (§9.1), adresses IP gardées. Le coût et la durée des appels à
  l'IA y ont leurs lignes (`services/jetons.py`) ; le coût fait foi en base (`couts_ia`).
- **Traces d'usage en base** : `audit_logs` (§7.12). Lire le journal après une intrusion : `docs/DEPLOYMENT.md` § 12.2.
- **Accès croisés** : `scripts/acces_croises.py` relit ces lignes et demande à la base à qui appartient chaque objet
  ouvert (propriétaire déduit des modèles) ; `docs/INCIDENTS.md` § 4.1, à lancer chaque mois.

### 9.3 Key metrics

| Metric | Target | Source |
|---|---|---|
| AI cost per AO | ≤ €1.00 | `skill_invocations` aggregation |
| Pipeline success rate | ≥ 99% | journal |
| Step 3 P95 duration | ≤ 90 s | journal |
| Step 4 P95 duration | ≤ 180 s | journal |
| Memo cache-hit ratio | ≥ 80% | Anthropic response headers |
| Sentry critical errors | 0 / 7 days | Sentry |

### 9.4 Sondes de santé et surveillance

> **État du code (20/12/2026).** Aucun service de surveillance n'est branché : c'est une étape de la mise en ligne
> (`docs/DEPLOYMENT.md` § 12.1 et § 14). Le serveur fournit les deux sondes.

- `GET /api/health` (« prêt ») : 200 et `status: ok` quand la base, Redis et les tâches planifiées répondent ; **503**
  et `status: degraded` dès que l'un manque, avec l'état de chacun (`db`, `redis`, `celery`). Le code HTTP porte
  l'alerte : c'est tout ce que lit une sonde (`curl -f`, service externe). Un seul serveur, pas de répartiteur de
  charge : un 503 ne retire rien du trafic. En DEBUG (développement, tests, banc de bout en bout), seule la base est
  regardée : il n'y a ni Redis ni worker.
- `GET /api/health/live` (« vivant ») : 200 tant que le processus répond, sans rien interroger.
- Tâches planifiées : un battement. Le beat envoie toutes les 5 minutes `tasks.battement.battre`, que le worker exécute
  et qui écrit l'heure dans Redis ; la sonde tient les tâches pour arrêtées après 15 minutes sans battement
  (`services/sante.py`). Un battement prouve le beat, la file et le worker à la fois. Pendant les 15 minutes qui
  suivent le démarrage de l'API, l'attente du premier battement se dit `celery: starting`, sans 503.
- Les deux répondent en GET et en HEAD, ne sont jamais limitées en débit ni gardées en cache (`no-store`). Le détail
  (version, disque libre, âge du battement) exige le jeton `METRICS_TOKEN`.

### 9.5 Notifications et e-mails

- **Une notification s'écrit dans la transaction de son appelant**, sous un point de reprise (`services/notifications.py`).
  `emettre` ne lève jamais : un refus de la base ne perd plus le mémoire ou l'analyse qui l'annonçait. `dedup_key` la rend
  unique ; `project_id` donne son lien (cloche et e-mail) et l'efface avec son AO.
- **Son e-mail part après** (`email_apres`, `services/file_emails.py`) : la tâche `emails-en-file-2min` réserve les
  notifications d'une entreprise, valide, puis envoie **un** message qui les contient toutes, le plus pressé en sujet.
  Serveur d'e-mails injoignable : réessai toutes les 15 minutes ; au bout de 12 heures elle dirait « demain » pour
  aujourd'hui, elle reste dans l'appli et une ligne d'erreur le dit.
- **Alertes de remise** : chaque matin, pour tout AO ouvert dont la date est à trois jours ou moins. Une date qui change
  donne une nouvelle alerte ; un passage manqué se rattrape (« dans 2 jours »).
- **La date de remise n'a qu'une lecture** (`services/echeance.py`), pour les écrans, le score, le rétro-planning, le
  dernier jour des questions et les alertes : celle que l'utilisateur indique (`projects.deadline`, `deadline_heure` ;
  l'acheteur reporte sa remise sans refaire son règlement), sinon celle du dossier. Celle du dossier reste rappelée à côté
  (`echeance_dossier`) ; la reprendre n'enregistre rien, une nouvelle analyse la mettra donc à jour. Les faits lus dans le
  règlement (`critical-fields`) ne changent pas. Chaque correction est au journal d'audit (`project.deadline`).

---

## 10. Deployment

### 10.1 V1.0 — Single VPS

**Host:** Hostinger KVM 2 — Ubuntu 24.04, 2 vCPU, 8 GB RAM, 100 GB disk (decision of 2026-10-30; the KVM 1 — 1 vCPU, 4 GB, 50 GB — was the target of 2026-10-25).

**Rationale:** V1.0 co-hosts Nginx + FastAPI (one uvicorn process, `--workers 1`: progress state is in memory and long jobs run in threads) + Postgres + Redis + Celery worker + Celery beat on a single VPS. The memory budget is the sum of the `MemoryMax` ceilings in `deploy/systemd/` (7 140 MB of 8 192 MB, checked by `backend/tests/test_deploy_kvm2.py`): API group 3 240 MB (at most two PDFium child processes, one LibreOffice conversion and one scanned document in Tesseract), Postgres about 1 900 MB, worker 800 MB, Redis 300 MB. PDF reading and Word-to-PDF conversion are serialised on purpose; the API stays up when a child process is killed.

**Services on the host:**

```
nginx                     :80, :443  →  reverse proxy, TLS
fastapi (uvicorn)           :8000      →  1 process (--workers 1, see deploy/systemd/synorix-api.service)
postgres                  :5432      →  primary DB
redis                     :6379      →  cache + Celery broker
celery-worker             —          →  scheduled jobs (followups, expiry alerts)
celery-beat               —          →  scheduler
```

**Systemd units** for each service, with `Restart=on-failure`, `EnvironmentFile=/etc/synorix/env`.

### 10.2 TLS

- Let's Encrypt via certbot
- HTTP/2 enabled
- Automatic renewal cron

### 10.3 Backups

Chaque nuit à 3 h, `deploy/sauvegarde/synorix-sauvegarde.sh` envoie la base (`pg_dump`), les pièces déposées et les
journaux du serveur, chiffrés par restic, chez un autre fournisseur que le serveur (Backblaze B2, région UE). Rétention :
7 jours, 4 semaines, 5 mois.

- **Hors de portée d'un intrus** : la clé du serveur ne sait pas effacer une version, et l'hébergeur garde 30 jours ce
  qui a été caché ou remplacé. Pas de verrouillage d'objets : il part de la date d'envoi, pas de l'effacement, et ne
  protégerait plus une pièce envoyée il y a deux mois.
- **Pas silencieuse** : le script pose un témoin par copie réussie, relu chaque matin par le beat
  (`services/sauvegardes.py`) ; vieux ou introuvable, un e-mail part à l'exploitant.
- **Essai de restauration** une fois par mois, à la main : `deploy/sauvegarde/synorix-essai-restauration.sh`.

Mise en place, restauration, attaque : `docs/BACKUP_RECOVERY.md`. Intrusion, fuite, perte de données : `docs/INCIDENTS.md`.

### 10.4 CI — GitHub Actions

`.github/workflows/tests.yml` tourne à chaque demande de fusion et à chaque envoi direct sur `main` ou `sprint-ozcan`
(l'envoi qui n'est que la fusion d'une demande déjà testée ne relance rien, sauf sur `main`). Cinq contrôles :

| Contrôle | Ce qu'il lance |
|---|---|
| Interface | `npm ci`, `npm test`, `npm run lint`, `npm run build` (types compris), Node 22 |
| Serveur | Suite pytest complète sur Ubuntu 24.04, en utilisateur ordinaire, avec les paquets du serveur (`docs/DEPLOYMENT.md` § 2) : PostgreSQL 16 et pgvector (chaîne des migrations, `alembic check`), Redis (vrai worker Celery), LibreOffice (vraies conversions PDF sous Landlock et seccomp), Tesseract (vraies pages scannées) |
| Parcours | `npm run e2e:simule` dans Google Chrome (`frontend/e2e/LISEZMOI.md`) : le paquet minifié du produit, la vraie API, une base migrée depuis zéro, LibreOffice ; un client dépose un dossier, analyse un lot, rédige, exporte et ouvre le ZIP, sur ordinateur et téléphone. L'IA et la connexion Clerk sont simulées |
| Code | ruff sur le serveur (`backend/ruff.toml`), à la version et à l'empreinte de `requirements-dev.lock` : noms inconnus, requête SQL ou commande assemblée à la main, lecteur XML ordinaire, attente bloquante dans une route `async`, date prise au serveur au lieu de Paris (`services/heure_paris.py`) |
| Secrets | gitleaks 8.30.1 sur tout l'historique, toutes branches ; les trouvailles connues et vérifiées sont dans `.gitleaksignore` |

Aucun secret n'est lu et rien n'est déployé : la mise en ligne reste manuelle (`docs/DEPLOYMENT.md` § 10). Le jeton du
passage est en lecture seule, les actions sont épinglées par l'empreinte de leur commit.

`.github/workflows/dependances.yml` cherche les failles connues des paquets (`npm audit`, `pip-audit`) quand leur liste
change et chaque lundi, une fois ce fichier sur `main`. Les paquets installés, partout, sont ceux des verrous
(`package-lock.json`, `requirements.lock`), chacun avec son empreinte ; règles de mise à jour : `docs/SETUP.md` § 5.

Le HTML ou le code écrit à la main dans l'interface (`innerHTML`, `dangerouslySetInnerHTML`, `eval`…) est refusé par ESLint,
donc par le contrôle Interface ; une seule exception, relue et testée (`lib/memoireBlocs.ts`).

**Écarté** : semgrep. Ses règles se téléchargent à chaque passage, sans version ni empreinte ; ruff et ESLint, figés dans
les verrous, couvrent ce qu'on en attendait.

**Non construit** : vraie connexion Clerk dans les parcours, protection de branche, déploiement automatique.

**Coût** : gratuit tant que le dépôt est public. Dépôt privé, l'offre gratuite de GitHub inclut 2 000 minutes par mois
(lu le 20/12/2026) ; au-delà, les passages s'arrêtent jusqu'au mois suivant, sans facture tant qu'aucun moyen de paiement
n'est enregistré.

### 10.5 Frontend hosting

**V1.0 — Single-host serving.**

The React SPA is built statically (Vite) and served by Nginx on the same VPS as the API, under the same origin `synorix.tech`. The landing page is a separate static build served from `synorix.tech/`.

**Rationale:**

- Same-origin cookies → no cross-site cookie issues, simpler Clerk session handling, stricter `SameSite=Strict` possible.
- Zero CORS configuration to maintain.
- No Vercel bandwidth bill as traffic grows.
- One deploy target, one TLS cert, one log stream.

Edge / CDN deferred to V1.5, at which point **Cloudflare** in front of the VPS is the most likely choice (Vercel reconsidered then if dynamic edge-rendering becomes useful).

### 10.6 Environment variables (backend)

Liste complète, défauts et rôle : `backend/.env.example` et `docs/DEPLOYMENT.md` § 6 (le code fait foi ; une clé inconnue est ignorée au démarrage). Les principales :

```
DEBUG=false
SECRET_KEY=...                      # signe les URLs de fichiers ; refus de démarrer si courte
DATABASE_URL=postgresql://...
REDIS_URL=redis://localhost:6379/0
ANTHROPIC_API_KEY=...
MODELE_REDACTION=                   # et les autres rôles, §3.1 : vides = la version la plus récente
CLERK_SECRET_KEY=...
CLERK_JWKS_URL=...
STRIPE_SECRET_KEY=...
STRIPE_WEBHOOK_SECRET=...
STRIPE_PRODUCT_ESSENTIEL= / STRIPE_PRODUCT_PRO= / STRIPE_PRODUCT_BUSINESS=
STRIPE_TAX_RATE=                    # vide = TVA non facturée
FRONTEND_URL=https://synorix.tech
# Plafonds et budget (§7.11, §8.10) ; 0 coupe
PLAFOND_JOUR_ANALYSES=20  PLAFOND_JOUR_MEMOIRES=20  PLAFOND_JOUR_QUESTIONS=10
IMPORT_MEMOIRE_MAX_PAR_JOUR=5  REFORMULER_MAX_PAR_JOUR=30
BUDGET_IA_JOUR_EUR=60  BUDGET_IA_RESERVATION_MINUTES=120
ESSAI_EXIGE_SIRET=1
QUOTA_STOCKAGE_GO=20  QUOTA_STOCKAGE_GRATUIT_GO=5  DISQUE_LIBRE_MIN_POURCENT=15
# Fonctions C1 à C4 (§3.1), éteintes
RELECTURE_PROPOSER=0  REECRIRE_TROIS=0  FICHE_PROPOSEE=0  STYLE_ENTREPRISE=0
# Exécuteur de to_thread (§8.6)
SYNORIX_FILS_TO_THREAD=16
# Suivi des erreurs (§9.1) ; vide = éteint
SENTRY_DSN=
```

Les quotas des offres ne sont **pas** des variables : ils sont dans `PLAN_LIMITS`. Pas de clé Sirene (§11.4). `AWS_*` à laisser vides en V1.

### 10.7 Environment variables (frontend)

Figées au build (`frontend/.env.example`) :

```
VITE_CLERK_PUBLISHABLE_KEY=...      # obligatoire
VITE_API_URL=                       # vide en production (même origine, nginx proxifie /api/)
```

---

## 11. MCPs & External Integrations

### 11.1 MCPs

| MCP | Use | Phase | Cost |
|---|---|---|---|
| **NotebookLM MCP** (community jacob-bd) | Skill creation — ingests expert sources, answers `Question NotebookLM` for each skill | Build-time only (not runtime) | Free (NotebookLM is free) |
| **Higgsfield MCP** (`https://mcp.higgsfield.ai/mcp`) | Generate animated visuals + premium video assets for the landing page | Design phase | Per Higgsfield pricing |
| **GitHub MCP** | Repo operations during dev | Always | Free |
| **Stripe MCP** | Billing operations during dev | Always | Free |
| **chrome-devtools MCP** | UI debugging / E2E in dev | Dev only | Free |
| **context7 MCP** | Fresh docs for libraries (React, FastAPI, etc.) during build | Dev only | Free |
| **playwright MCP** | E2E test authoring | Dev only | Free |

### 11.2 Anthropic API

- Production: direct REST + Python SDK
- **Models — exact API identifiers to be confirmed against Anthropic's official models documentation at implementation time** (Anthropic uses date-suffixed identifiers, e.g. `claude-haiku-4-5-20251001`). The Python SDK exposes a `models.list()` endpoint to verify at build time. Model IDs are stored as constants in `backend/synorix/ai/models.py` with a single source of truth per environment.
- Features used: streaming, prompt caching, tool-use (for structured extraction with Pydantic)
- Rate limits: managed via per-account cost guard ([§8.10](#810-cost-guard))

### 11.3 Clerk

- Authentication, sessions, MFA
- **Organisations** for Plan Business multi-seat
- Webhooks for user.created → triggers welcome email

### 11.4 INSEE SIRENE — SIRET validation

Used at sign-up to validate the customer's SIRET, ensure the entity is active, and verify it belongs to the BTP sector (NAF code prefix 41, 42, or 43).

> **Statut d'implémentation (2026-11-12) :** câblé (`6791d3b`) par `services/insee_service.py`, sur l'API publique **recherche-entreprises.api.gouv.fr** (gratuite, **sans clé**), 5 s de délai, 2 tentatives ; 1 SIRET = 1 essai. Les lignes ci-dessous (API INSEE V3 en OAuth2, cache Redis) restent le design d'origine, non retenu.

- **Endpoint:** `GET https://api.insee.fr/entreprises/sirene/V3/siret/{siret}`
- **Auth:** OAuth2 bearer token (free, INSEE-issued, 30 req/sec rate limit).
- Used only at **sign-up** and at **SIRET-change events** — not on every request.
- **Failure modes:** API outage → queue the validation, allow sign-up with `siret_validated_at = NULL`, retry job; do **NOT** block sign-up on INSEE outage.
- **Cache:** 24h Redis cache per SIRET to avoid double-fetching during a multi-step sign-up.

### 11.5 Stripe

- Subscriptions (Pro / Business) — **carte uniquement en V1** (`payment_method_types=["card"]`) ; **pas de SEPA** (migration d'entité juridique : les mandats ne migrent pas entre comptes Stripe)
- Provider abstrait (`billing_provider`, `billing_country`) déjà en place — prêt pour la migration d'entité
- Customer Portal for self-service plan management
- **Conditions acceptées** : la date de version des CGV (`VERSION_CONDITIONS`) part avec le paiement, sur la session et sur la fiche de l'abonnement ; `audit_logs` dit qui l'a lancé (`abonnement.conditions_acceptees`)
- **Factures** : adresse du client demandée au paiement, TVA seulement si `STRIPE_TAX_RATE` est posé ; le reste se règle chez Stripe (`docs/DEPLOYMENT.md` § 6)
- Webhooks for `customer.subscription.updated` → updates `accounts.subscription_status` ; `customer.subscription.deleted` exécute une suppression de compte programmée (D23, §7.13) ou rend l'offre gratuite ; un `updated` qui reprend le renouvellement retire la demande. La route du webhook est synchrone (`def`), son corps brut lu par une dépendance asynchrone (P2-1).
- **Le webhook et `verify-session` relisent l'abonnement chez le fournisseur** (`routers/stripe_billing.py`) : l'offre vient du **prix** de l'abonnement (`offre_de_l_abonnement`), jamais des métadonnées ; elle n'est ouverte que si l'abonnement vit (`active`, `trialing`) et appartient au client de l'organisation ; une session déjà appliquée n'écrit rien. `updated` n'agit que sur l'abonnement de l'organisation ; à la fin de l'abonnement suivi, un doublon payé encore vivant devient l'abonnement suivi au lieu d'un retour à l'offre gratuite. Fournisseur injoignable pendant la relecture, sur `checkout.session.completed` comme sur `customer.subscription.updated` (et `paused`, `resumed`, traités comme lui) : 503, Stripe réessaie jusqu'à trois jours. L'abonnement suivi qui, relu, n'est plus payé (`unpaid`, `paused`, terminé) rend l'offre : offre gratuite, ou offre d'un doublon payé encore vivant ; `past_due` garde l'accès tant que Stripe relance le paiement. Seul l'abonnement suivi peut faire perdre une offre : une offre ouverte à la main, sans abonnement suivi, ne bouge pas. Aucun `invoice.*` n'est traité. Avant chaque session de paiement, les sessions encore ouvertes du client sont expirées ; un abonnement payé en doublon (S-13) n'est ni résilié ni remboursé d'office : ligne `paiement.abonnement_doublon` au journal d'audit et alerte `logger.error` (identifiants seulement).
- **Production keys** activated before V1.0 ships

### 11.6 NotebookLM strategy

NotebookLM is the **single source of truth** for BTP métier knowledge inside Synorix. Each skill in `SKILLS_REGISTRY_V2.md` has:

- A precise question to ask NotebookLM
- A list of sources to ingest in the NotebookLM notebook before asking

Sources NotebookLM should accumulate over time across notebooks:

| Notebook | Purpose |
|---|---|
| `synorix-marches-publics-base` | Code de la commande publique, CCAG-T 2021, guides DAJ |
| `synorix-dtu-btp` | All NF DTU per corps de métier |
| `synorix-jurisprudence` | Tribunal-administratif decisions on AO disputes |
| `synorix-memoires-gagnants` | 50+ winning memos, anonymised (collected from Adil, Ozcan, ecosystem) |
| `synorix-corps-de-metier-facade` | Façade specialised notebook |
| (... one notebook per corps de métier ...) | |
| `synorix-ux-saas-b2b` | UX research on premium B2B SaaS |
| `synorix-coaching-patterns` | Coaching / mentorship patterns for B2B tools |

When a skill is built, Claude Code:

1. Identifies which notebooks to query.
2. Asks the specific question from the registry.
3. Drafts the skill's system prompt from the answer.
4. Stores the prompt under `backend/skills/prompts/<skill_name>.md`, version-controlled.

The expert knowledge is **baked in at build time**, not retrieved at runtime — runtime stays fast, deterministic, and cheap.

---

## 12. Changelog

### 2.7 — 2026-12-25

- **§3.1, §3.2, §3.5, §3.6** — Un rôle par étape, servi par la version la plus récente de sa famille ; un seul module d'appel, avec modèle de secours.
- **§5.1bis** — Le mémoire suit les chapitres et la limite de pages de l'acheteur.

### 2.6 — 2026-11-12 (relu contre le code, mission finale)

- **§3.1** — Usages réels des modèles (pas de routage Haiku) ; fonctions C1 à C4 livrées éteintes (interrupteurs, routes, modèles, plafonds).
- **§5.6 NEW** — Contrôles déterministes avant le dépôt (B7, B9, B4, B3).
- **§7.11** — Limiteur réel (nginx 20 r/s ; slowapi unique, clé organisation, repli en mémoire, alerte R-05) et plafonds du jour ; « Coach » retiré (aucune route).
- **§7.13** — Suppression du compte : immédiate sans abonnement payant, programmée avec (D23, `0035`, webhook, tâche quotidienne, annulation) ; purge des AO ; sauvegardes réelles.
- **§8.3 / §8.6 / §8.10** — Index `0037` ; exécuteur de `to_thread` (R-04) ; quotas de la grille du 11/11 et budget d'IA du jour (60 €, réservations) à la place du « cost guard » 15 €/100 €/300 € jamais codé.
- **§3.2** — Dépôt, lots (hors filet) et vérification sans appel d'IA.
- **§3.7 / §4** — Tables réelles (24 modèles + `rag_chunks` + `alembic_version`) en tête du schéma d'origine.
- **§1 / §7.12 / §8.2** — Caches et progression en mémoire du processus ; écarts du schéma d'ensemble (pas de Coach, de WebSocket, de stockage objet ni de Sentry ; un seul processus API) ; table `audit_logs` réelle.
- **§2** — Pile réelle : éditeur maison, `react-pdf`, sessions SQLAlchemy synchrones, PDF par LibreOffice, disque du VPS, RAG coupé, Sentry et `structlog` absents, `node --test` et ESLint.
- **§10.6 / §10.7** — Variables réellement lues par le code. **§11.4** — Sirene câblé (API publique sans clé). **§11.5** — webhooks de D23 ; abonnement relu chez le fournisseur, offre lue dans le prix (PAIEMENT, PAIEMENT-2).

### 2.5 — 2026-07-01 (alignement Vision V1 FINALE)

- **Métadonnées** — v2.5, alignée sur PRD v3.0 (2026-07-01).
- **§3.1 / §3.2** — Opus 4.7 = réécriture ciblée **+ fallback** (retrait du Synorix Score : désormais **déterministe 0 €**). Haiku 4.5 = routing **+ reformulation texte libre du profil**. Étape 5 recentrée déterministe. Pricing €299 → €349, quota 40.
- **§3.7 NEW** — Profil mémoire vivant (couche stable BDD lue au moment T, overrides locaux par mémoire, reformulation Haiku, cible ≤ €1 puis < €0,50).
- **§4.3** — `ao_quota_consumption` → **`quota_consumption`** : deux compteurs (analyse / mémoire), unité 1 lot = 1 mémoire, **overage retiré**. `memos.profile_overrides` ajouté. Tables `jurisprudence` / `groupements` / `engagements_rse` marquées **V1.5 (déclassées)**.
- **§8.10 / §10.6** — Cost guard : quota client **40 analyses + 40 mémoires** (Pro) / **fair-use** (Business), **pas d'overage** (dépassement → upgrade). Vars quota ajoutées.
- **§11.4** — INSEE SIRENE : statut « à construire » explicité (champ stocké, appel non câblé). **§11.5** — Stripe **carte uniquement en V1**.

### 2.4 — 2026-05-18

Integration of 8 validated NotebookLM notebooks (193 sources) — see [NOTEBOOKS_REGISTRY.md](./NOTEBOOKS_REGISTRY.md).

- **§4 `chantier_references`** — Enriched: `photos_path TEXT[]`, `attestation_bonne_execution_path`, `fiche_dechets_path`, `performance_thermique_kWh`. Original `photos JSONB` kept for backward compatibility.
- **§4 NEW `jurisprudence`** — Reference table populated from N6 at build time; read-only at runtime.
- **§4 NEW `groupements`** — Supports Skill #89 (Mode GME, PRD §3.7.1).
- **§4 NEW `engagements_rse`** — Supports Skill #92 (RSE 2026, PRD §3.7.2).
- **§6.6** — NEW. Skill generation strategy (NotebookLM static snapshot vs live RAG); refresh process; V2 Obsidian-watch ambition.

### 2.3 — 2026-05-13

- **§4** — Projects table: `pipeline_progress JSONB` column for live progress state and SSE replay.
- **§5.5** — Live progress events documented (SSE channel `/api/projects/{id}/progress`, 5 event types, JSONB storage for replay, WSL2 dev note).

### 2.2 — 2026-05-13

- **§4** — Projects table: 8-status enum (French codes) + `archived` flag + partial index on active projects.
- **§4** — Companies table: SIRET `NOT NULL UNIQUE` + `naf_code` + `siret_validated_at`.
- **§4** — New `ao_quota_consumption` table for AO counting & overage billing.
- **§8.10** — Cost guard separated into customer-visible quota (30/120 AO) vs internal AI hard ceiling (€100/€300).
- **§10.6** — `INSEE_SIRENE_API_TOKEN` + `INSEE_SIRENE_API_URL` + `SIRET_NAF_ALLOWED_PREFIXES` env vars added.
- **§11.4** — INSEE SIRENE integration documented (SIRET validation at sign-up); Stripe pushed to §11.5, NotebookLM strategy to §11.6.

### 2.1 — 2026-05-13

- **7.7** — Split Anthropic API key into PROD (IP-locked) and DEV (capped) for WSL2 dev.
- **7.7** — Added Stripe webhook IP allowlist at Nginx level.
- **10.1** — Upgraded V1.0 host from Hostinger KVM1 to KVM2. *Corrected 2026-10-30:* the KVM 2 is 2 vCPU / 8 GB RAM / 100 GB (the first note said 6 vCPU / 16 GB, which was wrong).
- **10.5** — Consolidated frontend onto the VPS (Vercel deferred to V1.5).
- **10.3** — Rewrote backup strategy: off-account provider (Backblaze B2), `age` encryption, automated monthly restoration drill.
- **8.10** — Daily cost guard raised from €5 to €15 to accommodate clustered AO deadlines; soft warning at 70%, Coach explainer on block.
- **11.2** — Model IDs flagged as implementation-time verifiable via SDK `models.list()`.

### 2.0 — 2026-05-13

- Initial release. Multi-model architecture, 85 modular skills, NotebookLM build-time integration.

---

*End of Architecture — Synorix v2.4*
