# -*- coding: utf-8 -*-
"""Quest-Modul im laufenden Prozess neu laden (ohne die Miner neu zu starten)."""
import threading

import pytest

from backend import quest, quest_manager as qm, quest_reload
from backend.routers import quest as quest_router


@pytest.fixture
def idle_manager(db, monkeypatch):
    """Frischer, laufender Manager auf leerer Datenbank (Modul aus -> kein Netz).
    Räumt nach dem Test alle Manager wieder ab."""
    started = []
    real_start = qm.QuestManager.start

    def start(self):
        started.append(self)
        real_start(self)
    monkeypatch.setattr(qm.QuestManager, "start", start)
    m = qm.QuestManager(tick=0.01)
    monkeypatch.setattr(qm, "quest_manager", m)
    m.start()
    yield m
    for t in started + [qm.quest_manager]:
        t.stop()
        if t.ident is not None:
            t.join(5)


def test_stopped_manager_thread_can_be_joined(idle_manager):
    idle_manager.stop()
    idle_manager.join(5)

    assert not idle_manager.is_alive()


def test_reload_runs_the_code_from_disk_in_a_fresh_manager(idle_manager, monkeypatch):
    # Im Speicher verbogene Werte stehen für „alter Code": nach dem Neuladen gilt
    # wieder, was in den Dateien steht.
    monkeypatch.setattr(quest, "DEFAULT_MAX_MINUTES", 999)
    monkeypatch.setattr(qm, "REFRESH_IDLE", 1.0)

    result = quest_reload.reload()

    assert result["ok"] is True, result
    assert (quest.DEFAULT_MAX_MINUTES, qm.REFRESH_IDLE) == (35, 300.0)
    new = qm.quest_manager
    assert new is not idle_manager and type(new) is qm.QuestManager
    assert new.is_alive() and not idle_manager.is_alive()


def test_requests_reach_the_manager_that_is_current_after_a_reload(idle_manager):
    quest_reload.reload()
    qm.quest_manager.user_id = "nach-dem-neuladen"

    assert quest_router.get_status()["user_id"] == "nach-dem-neuladen"


def test_reload_keeps_the_old_code_running_when_the_new_code_does_not_load(
        idle_manager, monkeypatch):
    def broken(module):
        if module is qm:
            module.REFRESH_IDLE = -1.0          # halb ausgeführter neuer Code
            raise SyntaxError("kaputte Datei")
        return module
    monkeypatch.setattr(quest_reload.importlib, "reload", broken)

    result = quest_reload.reload()

    assert result["ok"] is False and "kaputte Datei" in result["error"]
    assert qm.REFRESH_IDLE == 300.0
    # Der alte Stand läuft wieder: genau ein Manager, und nicht der gestoppte.
    assert qm.quest_manager is not idle_manager and qm.quest_manager.is_alive()
    assert not idle_manager.is_alive()


def test_reload_does_not_start_a_second_manager_while_the_old_one_is_stuck(db, monkeypatch):
    release, entered = threading.Event(), threading.Event()

    class Stuck(qm.QuestManager):
        def _cycle(self):                        # hängt in einer Netzabfrage
            entered.set()
            release.wait(10)
    old = Stuck(tick=0.01)
    monkeypatch.setattr(qm, "quest_manager", old)
    old.start()
    try:
        assert entered.wait(5)

        result = quest_reload.reload(timeout=0.2)

        assert result["ok"] is False and result["retry"] is True
        assert qm.quest_manager is old           # kein zweiter Manager neben dem alten
        release.set()
        old.join(5)
        assert quest_reload.reload()["ok"] is True
        assert qm.quest_manager is not old and qm.quest_manager.is_alive()
    finally:
        release.set()
        qm.quest_manager.stop()
        if qm.quest_manager.ident is not None:
            qm.quest_manager.join(5)


def test_runtime_reports_image_revision_and_hot_revision(idle_manager, monkeypatch, tmp_path):
    hot = tmp_path / "HOT_REV"
    monkeypatch.setenv("IMAGE_REV", "aaaaaaa1111")
    monkeypatch.setenv("QUEST_HOT_REV_FILE", str(hot))

    assert quest_reload.runtime()["image_rev"] == "aaaaaaa1111"
    assert quest_reload.runtime()["hot_rev"] == ""

    hot.write_text("bbbbbbb2222\n")
    quest_reload.reload()

    info = quest_reload.runtime()
    assert (info["image_rev"], info["hot_rev"], info["reloads"] >= 1) == (
        "aaaaaaa1111", "bbbbbbb2222", True)
    assert info["loaded_at"] is not None


def test_reload_records_the_given_revision_only_after_it_succeeded(idle_manager, monkeypatch,
                                                                   tmp_path):
    hot = tmp_path / "HOT_REV"
    monkeypatch.setenv("QUEST_HOT_REV_FILE", str(hot))
    monkeypatch.setitem(quest_reload._state, "loaded_rev", "")

    def broken(module):
        raise SyntaxError("kaputte Datei")
    with monkeypatch.context() as m:
        m.setattr(quest_reload.importlib, "reload", broken)
        assert quest_reload.reload(rev="aaaaaaa")["ok"] is False
    assert not hot.exists() and quest_reload.runtime()["loaded_rev"] == ""

    assert quest_reload.reload(rev="bbbbbbb")["ok"] is True
    assert hot.read_text().strip() == "bbbbbbb"
    assert quest_reload.runtime()["loaded_rev"] == "bbbbbbb"


def test_reload_succeeds_even_if_carrying_over_the_log_fails(idle_manager, monkeypatch):
    # Verlauf übernehmen und die Meldung „neu geladen" sind Komfort. Scheitern sie
    # (künftiger Code benennt `log`/`_log` um), läuft der neue Manager trotzdem schon:
    # das Neuladen darf dann nicht als Fehlschlag gemeldet werden.
    class NoExtend(list):
        def extend(self, other):
            raise AttributeError("kein log")

    def renamed(module):
        if module is qm:
            m = qm.QuestManager(tick=0.01)
            m.log = NoExtend()
            real_log = m._log

            def _log(msg, event=False):
                if msg.startswith("Quest-Modul neu geladen"):
                    raise AttributeError("kein _log")
                real_log(msg, event)
            m._log = _log
            module.quest_manager = m
        return module
    monkeypatch.setattr(quest_reload.importlib, "reload", renamed)

    result = quest_reload.reload()

    assert result["ok"] is True, result
    assert qm.quest_manager.is_alive() and not idle_manager.is_alive()


def test_reload_endpoint_rejects_a_revision_that_is_no_commit_id(idle_manager):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as err:
        quest_router.reload_module(rev="../../etc/passwd")
    assert err.value.status_code == 400
    assert qm.quest_manager is idle_manager        # nichts wurde angefasst
