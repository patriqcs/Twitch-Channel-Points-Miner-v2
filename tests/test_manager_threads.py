# -*- coding: utf-8 -*-
"""Jeder Hintergrund-Manager, der ein Thread ist, muss sich anhalten und abwarten lassen.

Ein Attribut namens `_stop` verdeckt eine interne Methode von threading.Thread;
join() und is_alive() werfen dann TypeError, sobald der Thread geendet hat.
"""
import pytest

from backend.chat_redeem_manager import ChatRedeemManager
from backend.heist_manager import HeistManager
from backend.quest_manager import QuestManager
from backend.web_redeem_manager import WebRedeemManager


@pytest.mark.parametrize("manager", [HeistManager, ChatRedeemManager, WebRedeemManager,
                                     QuestManager])
def test_manager_thread_can_be_stopped_and_joined(manager, db):
    thread = manager()
    thread.start()

    thread.stop()          # sofort: die Schleife kommt gar nicht erst zu einer Runde
    thread.join(10)

    assert not thread.is_alive()
