"""Banc des journaux : la vraie appli (`main.app`) avec un compte, un AO et des routes d'essai.

`tests/test_journaux_audit_18_23.py` le lance dans un processus à part avec la commande de l'unité systemd, où
`main:app` devient `tests.banc_journaux:app`. Seule la vérification de la signature du jeton est remplacée (pas de Clerk
ici) : `get_auth_user`, le middleware, uvicorn et `log_config.json` sont ceux de la production.
"""
import logging
import os

from fastapi import Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

import main as appli
from database import SessionLocal, get_db
from models.organization import Organization
from models.project import Project
from models.user import User
from routers import auth

app = appli.app
journal = logging.getLogger("banc.metier")

_db = SessionLocal()
_db.add(Organization(id=os.environ["BANC_ORG"], name="Entreprise du banc", plan="pro"))
_db.flush()
_db.add(User(id=os.environ["BANC_UTILISATEUR"], clerk_id="user_banc", organization_id=os.environ["BANC_ORG"],
             email=os.environ["BANC_EMAIL"], name="Jean Dupont", role="admin"))
_db.add(Project(id=os.environ["BANC_AO"], organization_id=os.environ["BANC_ORG"], name="École Dupont"))
_db.commit()
_db.close()

_verifier_le_jeton = auth._decode_clerk_token
auth._decode_clerk_token = lambda jeton: {"sub": "user_banc"} if jeton == "bon" else _verifier_le_jeton(jeton)


@app.get("/api/banc/journal")
def journal_du_metier(user: User = Depends(auth.get_auth_user)):
    journal.warning("Webhook refusé pour %s, pièce « %s », adresse %s", user.email, os.environ["BANC_FICHIER"],
                    "198.51.100.7")
    return {"ok": True}


@app.get("/api/banc/erreur")
def erreur(user: User = Depends(auth.get_auth_user)):
    raise ValueError(f"valeur refusée pour {user.email}, pièce « {os.environ['BANC_FICHIER']} »")


@app.get("/api/banc/sql")
def erreur_sql(user: User = Depends(auth.get_auth_user), db: Session = Depends(get_db)):
    db.execute(text("INSERT INTO users (id, email, name) VALUES (:id, :email, :nom)"),
               {"id": user.id, "email": user.email, "nom": "Jean Dupont"})


@app.get("/api/banc/postgres")
def erreur_postgres(user: User = Depends(auth.get_auth_user)):
    """Le texte d'une erreur de psycopg2 (la base du banc est SQLite)."""
    raise RuntimeError('duplicate key value violates unique constraint "ix_users_name"\n'
                       "DETAIL:  Key (name)=(Jean Dupont) already exists.\n")


@app.get("/api/banc/flux")
def flux(user: User = Depends(auth.get_auth_user_short)):
    return StreamingResponse(iter([b"data: fini\n\n"]), media_type="text/event-stream")
