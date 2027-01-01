# Installer le projet sur un poste

Ubuntu 24.04, le système du serveur, seul ou dans WSL. Les mêmes outils existent chez Homebrew pour macOS (jamais essayé).

## 1. Les outils

```bash
sudo apt install -y git python3.12-venv postgresql-16 postgresql-16-pgvector redis-server \
  libreoffice-core-nogui libreoffice-writer-nogui libreoffice-calc-nogui fonts-crosextra-carlito fonts-liberation \
  tesseract-ocr tesseract-ocr-fra libarchive13t64
sudo -u postgres createuser --superuser "$USER"   # poste de développement seulement
createdb saas_ao
```
À part : Node 22, Google Chrome (parcours de bout en bout), gitleaks (crochet avant commit).

## 2. Le code et le serveur

```bash
git clone git@github.com:magataittinge-dotcom/saas-ao.git && cd saas-ao && git checkout sprint-ozcan
git config core.hooksPath .githooks               # refuse un commit qui porte un secret
cd backend
python3.12 -m venv venv
venv/bin/pip install -r requirements-dev.lock     # versions et empreintes figées, celles de la production comprises
cp .env.example .env                              # puis remplir, voir plus bas
venv/bin/python -m alembic upgrade head           # à refaire après chaque `git pull`
venv/bin/uvicorn main:app --reload --port 8000
```
Dans `backend/.env`, pour un poste de développement :
- `DEBUG=true`, `SECRET_KEY` (`openssl rand -hex 32`) ;
- `DATABASE_URL=postgresql:///saas_ao?host=/var/run/postgresql` ;
- `CLERK_SECRET_KEY` et `CLERK_JWKS_URL` de l'instance Clerk de développement ;
- `ANTHROPIC_API_KEY` seulement pour de vrais appels, payants ; vide, tout le reste marche.

Tâches planifiées (expirations, purge, veille), facultatives sur un poste : `venv/bin/celery -A tasks worker -B`.
Réponse attendue de `curl -s localhost:8000/api/health` : `"status":"ok"`, `"db":"up"`.

## 3. L'interface

```bash
cd frontend
npm ci
cp .env.example .env     # VITE_CLERK_PUBLISHABLE_KEY : la clé publique de la même instance Clerk
npm run dev              # http://localhost:3000
```

## 4. Vérifier

Commandes de test : `CLAUDE.md`. Le plus parlant, sans compte ni clé, est `npm run e2e:simule` : le produit joué en entier
dans Chrome (`frontend/e2e/LISEZMOI.md`).

## 5. Ajouter ou monter un paquet

Une version publiée depuis moins de sept jours n'est pas prise : c'est le temps qu'il faut, en général, pour repérer une
version piégée. Aucun paquet n'exécute de script à l'installation.

**Serveur.** Changer `backend/requirements.txt`, puis régénérer les deux verrous (`pip install uv`) :
```bash
cd backend
uv pip compile requirements.txt -o requirements.lock --generate-hashes --universal \
  --python-version 3.12 --only-binary :all: --emit-build-options --exclude-newer P7D
uv pip compile requirements-dev.txt -c requirements.lock -o requirements-dev.lock --generate-hashes --universal \
  --python-version 3.12 --only-binary :all: --emit-build-options --exclude-newer P7D
```
Un paquet tiré par un autre : ajouter `--upgrade-package <nom>`. Un correctif de sécurité de moins de sept jours :
`--exclude-newer-package <nom>=<AAAA-MM-JJ>`. `tests/test_verrou_dependances.py` échoue si un verrou est en retard.

**Interface.** `npm install <paquet>@<version>` : `frontend/.npmrc` applique les deux règles (npm 11.10 ou plus récent ;
avec un npm plus ancien, ajouter `--before=<AAAA-MM-JJ>`).

Failles connues : `npm audit` et `pip-audit -r requirements.lock --disable-pip`, relancés par GitHub quand ces fichiers
changent et chaque lundi (`.github/workflows/dependances.yml`).

## Mise en ligne

[DEPLOYMENT.md](DEPLOYMENT.md) (serveur, nginx, services) et [BACKUP_RECOVERY.md](BACKUP_RECOVERY.md) (sauvegardes).
