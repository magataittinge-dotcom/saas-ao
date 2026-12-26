"""Le statut d'un appel d'offres : ce que Synorix écrit, et ce que le client a déclaré.

« Déposé », « Gagné », « Perdu » et « Sans suite » sont des décisions du client : lui seul les défait (`PATCH /projects/{id}`,
`_STATUS_TRANSITIONS`). Une analyse ou une rédaction relancée remettait un dossier déposé « En cours » sans le dire : il quittait les
appels d'offres en attente de résultat et ses rappels de remise repartaient. Elles se refusent, avec le geste qui rouvre.
"""
from fastapi import HTTPException

_MSG_TERMINE = "Cet appel d’offres est terminé : son résultat est enregistré. S’il est faux, corrigez-le d’abord (« Corriger le résultat »)."
_DECLARES = {
    "soumis": "Cet appel d’offres est déclaré « Déposé ». Pour y retravailler, indiquez d’abord que vous ne l’avez finalement pas déposé "
              "(« Indiquer le résultat »).",
    "sans_suite": "Cet appel d’offres est classé sans suite. Pour y retravailler, rouvrez-le à l’étape « Décider ».",
    "gagné": _MSG_TERMINE,
    "perdu": _MSG_TERMINE,
}


def ensure_relaunchable(project) -> None:
    """409 si le client a déclaré cet appel d'offres clos : aucun travail de l'IA ne le rouvre."""
    if message := _DECLARES.get(project.status or ""):
        raise HTTPException(status_code=409, detail=message)
