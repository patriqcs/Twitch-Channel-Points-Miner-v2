# -*- coding: utf-8 -*-
"""Der Verlauf im Tab Badges übersteht Neustarts.

Bis zum 14.12.2026 lag er nur im Arbeitsspeicher: Nach dem montäglichen Backup
(hält den Container kurz an), nach jedem Auto-Update und nach jedem Ausrollen war
die Nacht im Tab nicht mehr nachzulesen. Jetzt steht er in der Datenbank. Weil er
damit über mehrere Tage reicht, tragen ältere Zeilen ihr Datum.
"""
import re
from datetime import datetime, timezone

import pytest

from questsim import Campaign, Channel, Clock, FakeTwitch, Group, Sim

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)      # 11:00 Uhr Ortszeit
END = datetime(2027, 3, 2, 6, 0, tzinfo=timezone.utc)


def _one_day(monkeypatch):
    """Eine eintägige Belohnung (30 Minuten) auf einem Kanal."""
    camp = Campaign("camp-xeno", "Xeno Drops", [
        Group("xeno", "Xeno Emote", minutes=30, days=1, categories=("77",))], END, game="77")
    twitch = FakeTwitch(Clock(T0), [camp], [Channel("g1", game="77")])
    return Sim(monkeypatch, twitch), twitch


def _shown(sim) -> list:
    return sim.m.status()["log"]


def test_history_is_still_there_after_a_restart(monkeypatch):
    sim, _ = _one_day(monkeypatch)
    sim.run(hours=1)
    before = _shown(sim)
    assert any("Schaue g1" in line for line in before), sim.text()

    sim.restart()
    sim.run(minutes=1)

    assert _shown(sim)[:len(before)] == before


def test_lines_from_earlier_days_carry_their_date(monkeypatch):
    sim, _ = _one_day(monkeypatch)
    sim.run(hours=1)                           # 13.12., 11 bis 12 Uhr Ortszeit
    today = _shown(sim)
    assert today and all(re.match(r"\d\d:\d\d:\d\d ", line) for line in today), today

    sim.clock.advance(24 * 3600)               # derselbe Verlauf, einen Tag später gelesen

    assert _shown(sim) == ["13.12. " + line for line in today]


def test_line_written_while_stopping_is_kept(monkeypatch):
    sim, _ = _one_day(monkeypatch)
    sim.run(minutes=10)
    assert sim.m.watch, sim.text()

    sim.m.stop()
    sim.m.run()                                # die Schleife endet sofort, die Sitzung wird beendet
    sim.restart()
    sim.run(minutes=1)

    assert any("Manager gestoppt" in line for line in _shown(sim)), _shown(sim)


def test_history_handed_over_by_a_reload_is_not_doubled(monkeypatch):
    sim, _ = _one_day(monkeypatch)
    sim.run(hours=1)
    old = sim.m
    before = _shown(sim)

    sim.restart()
    sim.m.log.extend(old.log)                  # so reicht quest_reload den Verlauf weiter
    sim.run(minutes=1)

    after = _shown(sim)
    assert after[:len(before)] == before
    assert len(set(after)) == len(after), after


def test_restored_history_keeps_the_newest_sixty_lines(monkeypatch):
    sim, _ = _one_day(monkeypatch)
    sim.run(minutes=1)
    for i in range(100):
        sim.m._log(f"Zeile {i:03d}")
    sim.m._cycle()

    sim.restart()
    sim.run(minutes=1)

    lines = list(sim.m.log)
    assert len(lines) <= 60
    assert any("Zeile 099" in line for line in lines), lines[-3:]
    assert not any("Zeile 000" in line for line in lines)


@pytest.mark.parametrize("stored", ['{"kaputt": ', '"nur Text"', '[1, null, {"a": 2}]'])
def test_unreadable_stored_history_is_ignored(monkeypatch, stored):
    from sqlmodel import Session
    from backend import quest
    from backend.db import engine

    sim, _ = _one_day(monkeypatch)
    with Session(engine) as s:
        quest.set_setting(s, quest.LOG_KEY, stored)
        s.commit()

    sim.run(hours=1)                           # Sim._check lässt keinen abgestürzten Tick durch

    shown = _shown(sim)
    assert any("Schaue g1" in line for line in shown), shown
    assert all(isinstance(line, str) for line in shown)


def test_history_is_not_overwritten_while_it_could_not_be_read(monkeypatch):
    """Fällt das Lesen beim Start aus, darf der (leere) Verlauf im Speicher den
    gespeicherten nicht ersetzen: gelesen wird in der nächsten Runde noch einmal."""
    from backend import quest

    sim, _ = _one_day(monkeypatch)
    sim.run(hours=1)
    before = _shown(sim)
    sim.restart()
    real_get, failing = quest._get, {"left": 3}

    def flaky(session, key, default=None):
        if key == quest.LOG_KEY and failing["left"] > 0:
            failing["left"] -= 1
            raise RuntimeError("Datenbank gerade nicht lesbar")
        return real_get(session, key, default)
    monkeypatch.setattr(quest, "_get", flaky)

    sim.run(minutes=5)

    assert failing["left"] == 0
    assert _shown(sim)[:len(before)] == before, _shown(sim)


def test_single_day_reward_reports_day_one_of_one(monkeypatch):
    sim, twitch = _one_day(monkeypatch)

    sim.run(hours=2)

    assert twitch.group("xeno").claimed, sim.text()
    full = sim.messages("voll (")
    assert full and all("Tag 1/1 voll" in msg for msg in full), full


def test_multi_day_reward_still_reports_the_day_that_just_filled(monkeypatch):
    camp = Campaign("camp-balls", "Holiday", [Group("ball", "Great Ball")], END, started=True)
    twitch = FakeTwitch(Clock(T0), [camp], [Channel("jc1")])
    sim = Sim(monkeypatch, twitch)

    sim.run(hours=26)

    assert [msg.split(" voll")[0] for msg in sim.messages("voll (")] == [
        "Great Ball: Tag 1/3", "Great Ball: Tag 2/3"], sim.text()


# ------------------------------------------------------------------ reine Funktionen
def test_log_view_shows_the_time_for_today_and_the_date_for_older_lines():
    from backend import quest

    lines = ["2026-12-13 23:59:58 gestern", "2026-12-14 00:18:10 heute",
             "00:20:00 Zeile aus der Zeit vor dem Speichern"]

    assert quest.log_view(lines, datetime(2026, 12, 14, 9, 0)) == [
        "13.12. 23:59:58 gestern", "00:18:10 heute",
        "00:20:00 Zeile aus der Zeit vor dem Speichern"]


def test_merge_log_puts_stored_lines_first_and_skips_what_is_already_there():
    from backend import quest

    stored = ["2026-12-13 10:00:00 a", "2026-12-13 10:05:00 b"]
    current = ["2026-12-13 10:05:00 b", "2026-12-13 10:09:00 c"]

    assert quest.merge_log(stored, current) == [
        "2026-12-13 10:00:00 a", "2026-12-13 10:05:00 b", "2026-12-13 10:09:00 c"]
