"""TÉMOIN, NE PAS FUSIONNER : un test rouge exprès, pour voir le contrôle « Serveur » s'arrêter."""


def test_temoin_de_la_ci_ce_test_echoue_expres():
    assert 1 + 1 == 3
