# -*- coding: utf-8 -*-
"""Ablauf-Tests für den Quest-Manager: ganze Tage gegen ein nachgestelltes Twitch.

Die Unit-Tests in test_quest.py prüfen einzelne Funktionen. Hier läuft der echte
Manager-Tick über Stunden und Tage (gefälschte Uhr), weil die meisten Fehler erst
im Zusammenspiel auftreten: hängende Sitzungen, Linien, die nie gewählt werden,
Belohnungen, die sich gegenseitig blockieren. Aufbau des Gerüsts: questsim.py.
"""
from datetime import datetime, timedelta, timezone

import pytest

from questsim import JC, Campaign, Channel, Clock, FakeTwitch, Group, Sim

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)
END = datetime(2027, 3, 2, 6, 0, tzinfo=timezone.utc)
END_BALLS = datetime(2027, 1, 31, 6, 0, tzinfo=timezone.utc)
TRACK = "pokemon#track"
POOL = ("munchlax", "slowpoke", "psyduck")


def _lines(**prinplup):
    """Die Linien der Holiday-Kampagne: jede Entwicklung braucht ihre Vorstufe."""
    return Campaign("camp-lines", "Pokémon Holiday Collection", [
        Group("prinplup", "Prinplup", track=TRACK, lane="lane-prinplup", needs="piplup",
              badge="prinplup", **prinplup),
        Group("empoleon", "Empoleon", track=TRACK, lane="lane-prinplup", needs="prinplup",
              badge="empoleon"),
        Group("golduck", "Golduck", track=TRACK, lane="lane-golduck", needs="psyduck",
              badge="golduck"),
        Group("snorlax", "Snorlax", track=TRACK, lane="lane-snorlax", needs="munchlax",
              badge="snorlax"),
        Group("slowbro", "Slowbro", track=TRACK, lane="lane-slowbro", needs="slowpoke",
              badge="slowbro"),
    ], END, started=True)


def _balls():
    """Drei gleiche Great Balls (nach drei Subs freigeschaltet), je eine Truhe."""
    return Campaign("camp-balls", "Pokémon Holiday Collection", [
        Group(f"ball-{i}", "Great Ball", track=TRACK, pool=POOL) for i in (1, 2, 3)],
        END_BALLS, started=True)


def _holiday(monkeypatch, inventory="unlocked"):
    twitch = FakeTwitch(Clock(T0), [_balls(), _lines()], [Channel("jc1")],
                        owned=["piplup"], selection={TRACK: "lane-prinplup"},
                        inventory=inventory)
    return Sim(monkeypatch, twitch), twitch


def test_first_great_ball_and_selected_line_fill_their_day_in_one_session(monkeypatch):
    sim, twitch = _holiday(monkeypatch)

    sim.run(hours=2)

    ball1, prinplup = twitch.group("ball-1"), twitch.group("prinplup")
    assert (ball1.watched, ball1.grants) == (20, 1)
    assert (prinplup.watched, prinplup.grants) == (20, 1)
    # Die anderen beiden Bälle zählt Twitch noch nicht. Das Modul muss sie selbst als
    # wartend erkennen, statt für sie zu schauen oder Stillstand zu melden.
    waiting = sorted(l["group_id"] for l in sim.m.status()["lanes"] if l["queued"])
    assert waiting == ["ball-2", "ball-3"]
    assert sim.messages("kein Fortschritt") == []
    sessions = sim.sessions()
    assert [s["reason"] for s in sessions] == ["Sitzung beendet"], sim.text()
    # 20 Pflichtminuten, dann läuft die Sitzung höchstens 8 Minuten aus.
    assert 20 <= sessions[0]["minutes"] <= 30
    # Die Anzeige „weiter um …" nennt das nächste Fensterende (rund 24 h nach dem
    # Beginn), keinen Platzhalter für die wartenden Bälle.
    decision = sim.m.decision
    assert decision.action == "idle"
    assert timedelta(hours=23, minutes=55) < decision.resume_at - T0 < timedelta(hours=24, minutes=10)
    sim.views()


@pytest.mark.parametrize("inventory", ["unlocked", "selected_only"])
def test_finished_great_ball_unlocks_a_line_and_the_module_selects_it(monkeypatch, inventory):
    sim, twitch = _holiday(monkeypatch, inventory)

    # Tag 3: der erste Ball und Pliprin werden fertig. Die Truhe liefert Mampfaxo,
    # damit ist Relaxo frei. In derselben Sitzung beginnen der zweite Ball und
    # Impoleon (gleiche, schon gewählte Linie), danach wählt das Modul Relaxos Linie.
    sim.run(days=2, hours=2, coarse=True)

    g = twitch.group
    assert g("ball-1").claimed and g("prinplup").claimed, sim.text()
    assert twitch.owned == ["piplup", "munchlax", "prinplup"]
    assert twitch.selections == ["lane-snorlax"], sim.text()
    assert (g("ball-2").grants, g("empoleon").grants, g("snorlax").grants) == (1, 1, 1)
    assert [l["group_id"] for l in sim.m.status()["lanes"] if l["queued"]] == ["ball-3"]
    assert sim.messages("kein Fortschritt") == []


def test_holiday_collection_completes_without_manual_action(monkeypatch):
    # Härtere Variante: das Inventar führt von den Linien nur die gerade gewählte.
    sim, twitch = _holiday(monkeypatch, "selected_only")

    # Rechnerisch: Bälle fertig an Tag 3, 5 und 7; die letzte Linie (ab Tag 7 frei)
    # braucht drei Tage -> Tag 9. Ein Tag Reserve für wandernde Fenster.
    sim.run(until=T0 + timedelta(days=10), coarse=True)

    open_groups = [x.id for c in twitch.campaigns for x in c.groups if not x.claimed]
    assert open_groups == [], sim.text()
    assert sim.messages("kein Fortschritt") == []
    sim.views()


@pytest.mark.parametrize("inventory", ["unlocked", "selected_only"])
def test_module_selects_a_line_once_its_prerequisite_arrives_and_rotates(monkeypatch, inventory):
    day_start = T0 - timedelta(minutes=20)
    lines = _lines(watched=20, grants=1, window=(day_start, day_start + timedelta(days=1)))
    twitch = FakeTwitch(Clock(T0), [lines], [Channel("jc1")], owned=["piplup"],
                        selection={TRACK: "lane-prinplup"}, inventory=inventory)
    sim = Sim(monkeypatch, twitch)
    prinplup, golduck = twitch.group("prinplup"), twitch.group("golduck")

    sim.run(minutes=30)
    assert twitch.selections == [] and sim.sessions() == []   # alles voll oder gesperrt

    twitch.owned.append("psyduck")            # eine Truhe liefert Enton -> Entoron ist frei
    sim.run(hours=1, minutes=30)
    assert twitch.selections == ["lane-golduck"], sim.text()
    assert (golduck.watched, golduck.grants) == (20, 1)
    assert (prinplup.watched, prinplup.grants) == (20, 1)     # Stand bleibt beim Wechsel

    # Am nächsten Tag läuft erst Pliprins Fenster ab, eine knappe Stunde später
    # Entorons: zurück auf Pliprin, dann wieder auf Entoron.
    sim.run(until=T0 + timedelta(hours=27), coarse=True)
    assert twitch.selections == ["lane-golduck", "lane-prinplup", "lane-golduck"], sim.text()
    assert (prinplup.grants, golduck.grants) == (2, 2)


def test_session_moves_on_to_the_next_reward_then_ends_and_rests(monkeypatch):
    poke = Campaign("camp-poke", "Poké Ball", [Group("poke", "Poke Ball", pool=("piplup",))],
                    END, started=True)
    chat = Campaign("camp-chat", "Chat Badge", [
        Group("chat", "Chat Badge", minutes=40, days=1, badge="chat")], END)
    xeno = Campaign("camp-xeno", "Xeno Drops", [
        Group("xeno", "Xeno Emote", minutes=30, days=1, categories=("77",))], END, game="77")
    twitch = FakeTwitch(Clock(T0), [poke, chat, xeno], [Channel("jc1"), Channel("g1", game="77")])
    sim = Sim(monkeypatch, twitch)

    sim.run(hours=3)

    assert (twitch.group("poke").watched, twitch.group("poke").grants) == (20, 1)
    assert twitch.group("chat").claimed and twitch.group("xeno").claimed, sim.text()
    first, second = sim.sessions()
    assert (first["channel"], second["channel"]) == ("jc1", "g1")
    # Poke Ball und Chat Badge zählen in Just Chatting zugleich: 40 Minuten, nicht 60.
    assert 40 <= first["minutes"] <= 50
    assert len(sim.messages("Bleibe auf jc1 für Chat Badge")) == 1
    assert 30 <= second["minutes"] <= 40
    # Zwischen zwei Sitzungen liegt eine kurze Pause (30 bis 240 s).
    # (der Leerlauf-Takt der Simulation ist 30 s)
    assert 30 <= (second["start"] - first["end"]).total_seconds() < 270
    assert sim.m.watch is None


def test_channel_without_the_campaign_is_rejected_before_watching(monkeypatch):
    xeno = Campaign("camp-xeno", "Xeno Drops", [
        Group("xeno", "Xeno Emote", minutes=30, days=1, categories=("77",))], END, game="77")
    other = Campaign("camp-other", "Xeno Sub Badge", [
        Group("other", "Sub Badge", minutes=0, days=1, subs=1, categories=("77",))], END, game="77")
    # g_bad steht vorn im eigenen Pool, hat aber keine Drops aktiviert: sein
    # Kanal-Fortschritt führt nur die Sub-Kampagne, nicht die Schau-Belohnung.
    twitch = FakeTwitch(Clock(T0), [xeno, other], [
        Channel("g_bad", game="77", viewers=5000, drops=False, only=("camp-other",)),
        Channel("g_ok", game="77", viewers=100)])
    sim = Sim(monkeypatch, twitch)

    sim.run(hours=1)

    assert twitch.minutes_on("g_bad") == 0, sim.text()
    assert len(sim.messages("g_bad führt die Kampagne nicht")) == 1
    assert twitch.group("xeno").claimed
    assert [s["channel"] for s in sim.sessions()] == ["g_ok"]


def test_reward_that_never_counts_is_paused_and_stays_paused_after_a_restart(monkeypatch):
    frozen = Campaign("camp-frozen", "Frozen Drops", [
        Group("frozen", "Frozen Emote", minutes=30, days=1, categories=("77",), counts=False)],
        END, game="77")
    twitch = FakeTwitch(Clock(T0), [frozen], [Channel("s1", game="77"), Channel("s2", game="77")])
    sim = Sim(monkeypatch, twitch)

    sim.run(hours=1)

    # Erst der andere Kanal, beim zweiten Fehlschlag Pause: zweimal 8 Minuten.
    assert [s["channel"] for s in sim.sessions()] == ["s1", "s2"], sim.text()
    assert [s["reason"] for s in sim.sessions()] == ["stalled", "stalled"]
    assert 14 <= len(twitch.minute_log) <= 18
    assert len(sim.messages("-> anderer Kanal")) == 1
    assert len(sim.messages("pausiert")) == 1

    sim.restart()
    sim.run(hours=2)

    assert [s["channel"] for s in sim.sessions()] == ["s1", "s2"], sim.text()
    warnings = [a["text"] for a in sim.m.status()["alerts"] if a["level"] == "warn"]
    assert any("Frozen Emote zählte auf zwei Kanälen nicht" in t for t in warnings)


def test_restart_in_the_middle_of_a_session_continues_the_same_day(monkeypatch):
    sim, twitch = _holiday(monkeypatch)
    sim.run(minutes=10)
    assert 8 <= twitch.group("ball-1").watched <= 10

    sim.restart()
    sim.run(hours=2)

    ball1 = twitch.group("ball-1")
    assert (ball1.watched, ball1.grants) == (20, 1)
    # Der Neustart kostet keine Schauzeit: zusammen weiter rund 20 Minuten plus Auslaufen.
    assert 20 <= len(twitch.minute_log) <= 31, sim.text()


FALLOUT = "506246"


def _sub_world(monkeypatch, sub_counts):
    """Zwei Kampagnen mit Sub-Belohnung in derselben Kategorie."""
    pets = Campaign("camp-pets", "Fallout 76: World Pets", [
        Group("pets-sub", "Pet", minutes=0, days=1, subs=1, categories=(FALLOUT,), badge="pet")],
        END, game=FALLOUT)
    dog = Campaign("camp-dog", "Fallout 76 Dog Badge", [
        Group("dog-sub", "Dog Badge", minutes=0, days=1, subs=1, categories=(FALLOUT,),
              badge="dog")], END, game=FALLOUT)
    twitch = FakeTwitch(Clock(T0), [pets, dog], [Channel("fo1", game=FALLOUT)],
                        sub_counts=sub_counts)
    return Sim(monkeypatch, twitch), twitch


def test_sub_that_counts_for_two_campaigns_is_measured(monkeypatch):
    sim, twitch = _sub_world(monkeypatch, "all")
    sim.run(minutes=20)
    assert sim.m.sub_advice()["verified"] is False

    twitch.subscribe(FALLOUT)
    sim.run(minutes=20)

    advice = sim.m.sub_advice()
    assert (advice["verified"], advice["measure"]["state"]) == (True, "multi"), sim.text()
    assert len(sim.messages("Sub erkannt: zählt für 2 Kampagnen zugleich")) == 1


def test_sub_that_counts_for_one_campaign_is_measured_after_two_looks_at_the_other(monkeypatch):
    sim, twitch = _sub_world(monkeypatch, "first")
    sim.run(minutes=20)
    sub_at = twitch.clock.now

    twitch.subscribe(FALLOUT)
    sim.run(minutes=3)
    # Der erste Blick kurz nach dem Sub reicht nicht: Twitch könnte den zweiten
    # Zähler noch nachziehen.
    assert len([t for t, _ in twitch.progress_asked if t >= sub_at]) == 1
    assert sim.m.sub_advice()["measure"]["state"] == "none"
    sim.run(minutes=17)

    measure = sim.m.sub_advice()["measure"]
    assert measure["state"] == "single", sim.text()
    assert [c["name"] for c in measure["events"][-1]["not_counted"]] == ["Fallout 76 Dog Badge"]
    looks = [t for t, _ in twitch.progress_asked if t >= sub_at]
    assert len(looks) == 2 and (looks[1] - looks[0]).total_seconds() >= 300


def test_follow_up_moves_on_to_another_channel_when_the_first_does_not_carry_the_campaign(
        monkeypatch):
    # Der größte Fallout-Kanal führt nur eine der beiden Kampagnen. Ein Kanal, der
    # auch die andere führt, geht erst zehn Minuten nach dem Sub live.
    sim, twitch = _sub_world(monkeypatch, "first")
    twitch.channels["fo1"].only = ("camp-pets",)
    twitch.channels["fo1"].viewers = 5000
    twitch.channels["fo2"] = Channel("fo2", game=FALLOUT, viewers=100, live=False)
    sim.run(minutes=20)
    sub_at = twitch.clock.now

    twitch.subscribe(FALLOUT)
    sim.run(minutes=10)
    twitch.channels["fo2"].live = True
    sim.run(minutes=80, coarse=True)

    assert sim.m.sub_advice()["measure"]["state"] == "single", sim.text()
    # fo1 wird einmal gefragt, nicht dreimal; der Blick auf fo2 liegt schon weit genug
    # hinter dem Sub und zählt deshalb allein.
    assert [ch for t, ch in twitch.progress_asked if t >= sub_at] == ["fo1", "fo2"]


def test_sub_measurement_is_still_shown_after_a_restart(monkeypatch):
    sim, twitch = _sub_world(monkeypatch, "all")
    sim.run(minutes=20)
    twitch.subscribe(FALLOUT)
    sim.run(minutes=20)

    sim.restart()
    sim.run(minutes=10)

    assert sim.m.sub_advice()["measure"]["state"] == "multi"
    assert len(sim.messages("Sub erkannt")) == 1          # nach dem Neustart nicht noch einmal


def test_lines_of_a_started_campaign_are_planned_even_without_auto_release(monkeypatch):
    # Auto-Freigabe aus und nie von Hand freigegeben: die Kampagne läuft nur, weil sie
    # begonnen wurde. Ihre übrigen Linien müssen trotzdem eingeplant werden, auch wenn
    # das Inventar nur die gewählte Linie führt.
    day_start = T0 - timedelta(minutes=20)
    lines = _lines(watched=20, grants=1, window=(day_start, day_start + timedelta(days=1)))
    twitch = FakeTwitch(Clock(T0), [lines], [Channel("jc1")], owned=["piplup"],
                        selection={TRACK: "lane-prinplup"}, inventory="selected_only")
    sim = Sim(monkeypatch, twitch, settings={"QUEST_AUTO_NEW": "0"})
    sim.run(minutes=30)

    twitch.owned.append("psyduck")
    sim.run(hours=1, minutes=30)

    golduck = twitch.group("golduck")
    assert twitch.selections == ["lane-golduck"], sim.text()
    assert (golduck.watched, golduck.grants) == (20, 1)


def test_empty_channel_answer_does_not_mark_the_reward_unavailable(monkeypatch):
    # In der Kategorie ist gerade nur ein Kanal ohne aktivierte Drops live. Sein
    # Kanal-Fortschritt ist leer (so gemessen am 13.12.) und sagt nichts darüber, ob
    # der Account die Belohnung verdienen kann.
    xeno = Campaign("camp-xeno", "Xeno Drops", [
        Group("xeno", "Xeno Emote", minutes=30, days=1, categories=("77",))], END, game="77")
    twitch = FakeTwitch(Clock(T0), [xeno], [
        Channel("g_plain", game="77", viewers=5000, drops=False),
        Channel("g_ok", game="77", viewers=100, live=False)])
    sim = Sim(monkeypatch, twitch, settings={"QUEST_POOL": "g_ok"})

    sim.run(minutes=40)
    lane = next(lane for lane in sim.m.lanes if lane.group_id == "xeno")
    assert not lane.locked, sim.text()
    assert twitch.minute_log == []

    twitch.channels["g_ok"].live = True       # ein Kanal mit Drops geht live
    sim.run(hours=2)

    assert twitch.group("xeno").claimed, sim.text()
    assert twitch.minutes_on("g_plain") == 0


def test_free_line_is_selected_to_count_alongside_a_great_ball_session(monkeypatch):
    # Der Ball ist zuerst dran. Die gewählte Linie (Pliprin) ist für heute voll,
    # Entoron ist frei und braucht Minuten: während der Ball-Sitzung soll das Modul
    # Entorons Linie wählen, damit sie im selben Kanal nebenbei mitzählt.
    day_start = T0 - timedelta(minutes=20)
    lines = _lines(watched=20, grants=1, window=(day_start, day_start + timedelta(days=1)))
    twitch = FakeTwitch(Clock(T0), [_balls(), lines], [Channel("jc1")],
                        owned=["piplup", "psyduck"], selection={TRACK: "lane-prinplup"})
    sim = Sim(monkeypatch, twitch)

    sim.run(minutes=32)

    ball1, golduck = twitch.group("ball-1"), twitch.group("golduck")
    assert (ball1.watched, ball1.grants) == (20, 1)
    assert (golduck.watched, golduck.grants) == (20, 1), sim.text()
    assert twitch.selections == ["lane-golduck"]
    # Beide Tagesziele in einer Sitzung von gut 20 Minuten statt nacheinander in 40.
    assert len(twitch.minute_log) <= 31


def test_selected_line_that_still_counts_is_not_switched_away_during_a_ball_session(monkeypatch):
    # Pliprin (gewählt) braucht heute selbst noch Minuten: dann bleibt die Auswahl, auch
    # wenn eine zweite Linie frei ist. Erst wenn Pliprins Tag voll ist, kommt die nächste.
    twitch = FakeTwitch(Clock(T0), [_balls(), _lines()], [Channel("jc1")],
                        owned=["piplup", "psyduck"], selection={TRACK: "lane-prinplup"})
    sim = Sim(monkeypatch, twitch)

    sim.run(minutes=15)
    assert twitch.selections == []
    assert twitch.group("prinplup").watched >= 12 and twitch.group("golduck").watched == 0

    sim.run(minutes=50)
    assert twitch.selections == ["lane-golduck"]
    assert (twitch.group("prinplup").grants, twitch.group("golduck").grants) == (1, 1)


def test_follow_up_gives_up_quietly_when_no_channel_carries_the_other_campaign(monkeypatch):
    sim, twitch = _sub_world(monkeypatch, "first")
    twitch.channels["fo1"].only = ("camp-pets",)
    twitch.channels["fo2"] = Channel("fo2", game=FALLOUT, viewers=100, only=("camp-pets",))
    sim.run(minutes=20)
    sub_at = twitch.clock.now

    twitch.subscribe(FALLOUT)
    sim.run(hours=30, coarse=True)

    # Jeder Kanal wird einmal gefragt, danach ist Ruhe; ein Urteil gibt es nicht.
    assert sorted(ch for t, ch in twitch.progress_asked if t >= sub_at) == ["fo1", "fo2"]
    assert sim.m.sub_advice()["measure"]["state"] == "none"
    assert len(sim.messages("Sub erkannt")) == 1


def test_follow_up_stops_after_a_handful_of_channels(monkeypatch):
    # Neun Fallout-Kanäle, keiner führt die zweite Kampagne: das Modul fragt nicht
    # endlos weiter, sondern höchstens sechs verschiedene.
    sim, twitch = _sub_world(monkeypatch, "first")
    twitch.channels["fo1"].only = ("camp-pets",)
    for i in range(2, 10):
        twitch.channels[f"fo{i}"] = Channel(f"fo{i}", game=FALLOUT, viewers=1000 - i,
                                            only=("camp-pets",))
    sim.run(minutes=20)
    sub_at = twitch.clock.now

    twitch.subscribe(FALLOUT)
    sim.run(hours=3, coarse=True)

    asked = [ch for t, ch in twitch.progress_asked if t >= sub_at]
    assert len(asked) == 6 and len(set(asked)) == 6



# ------------------------------------------------------------------ „nicht verfügbar"
def _xeno(**kw):
    return Campaign("camp-xeno", "Xeno Drops", [
        Group("xeno", "Xeno Emote", minutes=30, days=1, categories=("77",), **kw)], END, game="77")


def _other_done():
    """Zweite Kampagne derselben Kategorie, schon erledigt: Kanäle, die nur sie
    führen, antworten nicht leer."""
    return Campaign("camp-other", "Xeno Altbestand", [
        Group("other", "Altes Emote", minutes=30, days=1, categories=("77",), claimed=True)],
        END, game="77", started=True)


def _probes(sim, twitch):
    """Kanäle in der Reihenfolge, in der das Modul sie bis zum ersten Schauen nach
    ihrem Fortschritt gefragt hat (jeder einmal genannt)."""
    first = min((t for t, msg, _ in sim.lines if msg.startswith("Schaue ")), default=None)
    asked = [ch for t, ch in twitch.progress_asked if first is None or t <= first]
    return list(dict.fromkeys(asked))


def test_reward_is_not_written_off_because_the_biggest_channel_lacks_its_campaign(monkeypatch):
    twitch = FakeTwitch(Clock(T0), [_xeno(), _other_done()], [
        Channel("g_part", game="77", viewers=5000, only=("camp-other",)),
        Channel("g_ok", game="77", viewers=100)])
    sim = Sim(monkeypatch, twitch)

    sim.run(hours=2)

    assert twitch.group("xeno").claimed, sim.text()
    assert twitch.minutes_on("g_part") == 0
    assert _probes(sim, twitch)[:2] == ["g_part", "g_ok"]


def test_group_missing_on_a_channel_that_carries_its_campaign_is_unavailable_at_once(monkeypatch):
    duo = Campaign("camp-duo", "Duo Drops", [
        Group("duo-a", "Emote A", minutes=30, days=1, categories=("77",)),
        Group("duo-b", "Emote B", minutes=30, days=1, categories=("77",), hidden=True)],
        END, game="77")
    twitch = FakeTwitch(Clock(T0), [duo], [Channel("g1", game="77"), Channel("g2", game="77", viewers=10)])
    sim = Sim(monkeypatch, twitch)

    sim.run(hours=2)

    assert twitch.group("duo-a").claimed and twitch.group("duo-b").watched == 0
    # Ein Kanal reicht als Auskunft: er führt die Kampagne, die Gruppe fehlt trotzdem.
    assert _probes(sim, twitch) == ["g1"]
    view = {g["id"]: g for c in sim.m.campaigns_view() for g in c["groups"]}
    assert (view["duo-b"]["state"], view["duo-b"]["absent"], view["duo-b"]["nochannel"]) == (
        "locked", True, False)


def test_campaign_no_asked_channel_carries_is_looked_for_further_and_found(monkeypatch):
    # Die vier größten Kanäle führen die Kampagne nicht; einer, der sie führt, geht erst
    # nach 25 Minuten live.
    channels = [Channel(f"p{i}", game="77", viewers=5000 - i, only=("camp-other",))
                for i in (1, 2, 3, 4)]
    channels.append(Channel("g_ok", game="77", viewers=100, live=False))
    twitch = FakeTwitch(Clock(T0), [_xeno(), _other_done()], channels)
    sim = Sim(monkeypatch, twitch, settings={"QUEST_POOL": "g_ok"})

    sim.run(minutes=25)
    # Erste Runde: drei verschiedene Kanäle gefragt, nichts geschaut, und die Anzeige
    # sagt „kein Kanal", nicht „für den Account nicht verfügbar".
    assert _probes(sim, twitch) == ["p1", "p2", "p3"]
    assert twitch.minute_log == []
    view = {g["id"]: g for c in sim.m.campaigns_view() for g in c["groups"]}
    assert (view["xeno"]["state"], view["xeno"]["nochannel"]) == ("locked", True)

    twitch.channels["g_ok"].live = True
    sim.run(hours=2, coarse=True)

    assert twitch.group("xeno").claimed, sim.text()
    assert _probes(sim, twitch) == ["p1", "p2", "p3", "p4", "g_ok"]
    assert sum(twitch.minutes_on(f"p{i}") for i in (1, 2, 3, 4)) == 0


def test_search_for_a_carrying_channel_slows_down_when_nothing_turns_up(monkeypatch):
    channels = [Channel(f"p{i}", game="77", viewers=5000 - i, only=("camp-other",))
                for i in (1, 2, 3, 4)]
    twitch = FakeTwitch(Clock(T0), [_xeno(), _other_done()], channels)
    sim = Sim(monkeypatch, twitch)

    sim.run(hours=24, coarse=True)

    # Vier Runden im Halbstunden-Takt (8 Abfragen bei vier Kanälen), danach nur noch
    # alle sechs Stunden eine Runde: in 24 Stunden kommen so höchstens 20 zusammen.
    assert 8 <= len(twitch.progress_asked) <= 20
    assert twitch.minute_log == [] and sim.messages("Schaue ") == []


# ---------------------------------------------------------------- Ruhezeit
# In der Ruhezeit schweigt das Modul: es schaut nicht und fragt von sich aus nichts
# bei Twitch ab. Bis 14.12. liefen Inventar, Abzeichen, Kisten, Streaks und die
# Kampagnenliste nachts weiter (285 Anfragen in einer Ruhezeit von 00:00 bis 09:15).
EVENING = datetime(2026, 12, 13, 22, 50, tzinfo=timezone.utc)       # 23:50 Ortszeit
QUIET_FROM = datetime(2026, 12, 13, 23, 0, tzinfo=timezone.utc)     # 00:00 Ortszeit
QUIET_TO = datetime(2026, 12, 14, 8, 15, tzinfo=timezone.utc)       # 09:15 Ortszeit


def _night(monkeypatch):
    """Abends beginnt eine Sitzung; um Mitternacht fängt die Ruhezeit an."""
    twitch = FakeTwitch(Clock(EVENING), [_balls(), _lines()], [Channel("jc1")],
                        owned=["piplup"], selection={TRACK: "lane-prinplup"})
    return Sim(monkeypatch, twitch, settings={"QUEST_QUIET": "00:00-09:15"}), twitch


def _player(contacts):
    return [what for what in contacts if what.startswith("http")]


def test_quiet_time_ends_the_session_and_nothing_reaches_twitch_until_it_is_over(monkeypatch):
    sim, twitch = _night(monkeypatch)

    sim.run(until=QUIET_FROM + timedelta(minutes=1))

    cut = sim.sessions()[0]
    assert cut["reason"] == "Ruhezeit", sim.text()
    assert QUIET_FROM <= cut["end"] < QUIET_FROM + timedelta(seconds=10)
    # Die Sitzung lief wirklich und war noch nicht fertig.
    assert 5 <= twitch.minutes_between(EVENING, QUIET_FROM) < 20

    # Der Tab bleibt nachts offen und fragt alle paar Sekunden die Ansichten ab, auch
    # die mit den Spielgegenständen: das darf keine Anfrage an Twitch auslösen.
    sim.run(until=QUIET_FROM + timedelta(hours=3))
    sim.views()
    sim.m.campaigns_view(items=True)
    sim.run(until=QUIET_TO - timedelta(seconds=30))

    assert twitch.contacts(QUIET_FROM, QUIET_TO) == []
    status = sim.views()["status"]
    assert (status["pause"]["reason"], status["pause"]["quiet"]) == ("Ruhezeit", True)
    assert status["watch"] is None and status["decision"]["action"] == "idle"
    # Der Tab zeigt weiter den Stand von kurz vor Mitternacht und nennt dessen Zeit.
    assert status["lanes"] != []
    shown = datetime.fromisoformat(status["refreshed_at"])
    assert QUIET_FROM - timedelta(minutes=2) <= shown < QUIET_FROM

    sim.run(until=QUIET_TO + timedelta(hours=1))

    # Mit dem Ende der Ruhezeit kommt zuerst der frische Stand, dann die Sitzung.
    morning = twitch.contacts(QUIET_TO, QUIET_TO + timedelta(hours=1))
    assert QUIET_TO <= [t for t, _ in twitch.wire if t >= QUIET_TO][0] < QUIET_TO + timedelta(seconds=30)
    assert morning.index("ViewerRewardDropInventory") < morning.index(_player(morning)[0])
    assert (twitch.group("ball-1").watched, twitch.group("ball-1").grants) == (20, 1)
    assert sim.m.status()["pause"] is None


def test_a_click_in_the_tab_loads_the_state_once_during_quiet_time(monkeypatch):
    sim, twitch = _night(monkeypatch)
    sim.run(until=QUIET_FROM + timedelta(hours=2))
    assert twitch.contacts(QUIET_FROM, sim.clock.now) == []

    # „Jetzt aktualisieren" und jede gespeicherte Einstellung stoßen den Manager an.
    clicked = sim.clock.now
    sim.m.poke()
    sim.run(minutes=30)

    once = twitch.contacts(clicked, clicked + timedelta(seconds=30))
    assert "ViewerRewardDropInventory" in once and _player(once) == []
    assert twitch.contacts(clicked + timedelta(seconds=30), sim.clock.now) == []
    assert sim.m.watch is None

    # Ein zweiter Klick lädt wieder, auch wenn der Stand erst eine Minute alt ist.
    sim.m.poke()
    sim.run(minutes=1)
    again = sim.clock.now
    sim.m.poke()
    sim.run(minutes=10)
    assert "ViewerRewardDropInventory" in twitch.contacts(again, again + timedelta(seconds=30))
    assert twitch.contacts(again + timedelta(seconds=30), sim.clock.now) == []

    # Auch eine von Hand gewählte Linie wird nachts gesetzt, und der Tab bekommt
    # danach einmal den frischen Stand: der Klick gilt.
    chosen = sim.clock.now
    assert sim.m.select_lane_manual("lane-prinplup")["ok"]
    sim.run(until=QUIET_TO - timedelta(seconds=30))

    assert twitch.selections == ["lane-prinplup"]
    after = twitch.contacts(chosen, chosen + timedelta(seconds=30))
    assert after[0] == "SetProgressionTrackSelection" and "ViewerRewardDropInventory" in after
    assert twitch.contacts(chosen + timedelta(seconds=30), QUIET_TO) == []
    assert twitch.minutes_between(QUIET_FROM, QUIET_TO) == 0


def test_restart_during_quiet_time_stays_silent_and_catches_up_afterwards(monkeypatch):
    sim, twitch = _night(monkeypatch)
    sim.run(until=QUIET_FROM + timedelta(hours=3))

    # Montags hält das Backup den Container an; er startet in der Ruhezeit neu.
    sim.restart()
    sim.run(until=QUIET_TO - timedelta(seconds=30))

    assert twitch.contacts(QUIET_FROM, QUIET_TO) == []
    status = sim.views()["status"]
    assert status["lanes"] == [] and status["refreshed_at"] is None
    assert (status["pause"]["reason"], status["pause"]["quiet"]) == ("Ruhezeit", True)
    # Was am Abend lief, steht nach dem Neustart weiter im Verlauf.
    assert [line for line in status["log"] if "Watch beendet (Ruhezeit)" in line] != []

    sim.run(until=QUIET_TO + timedelta(hours=1))

    assert (twitch.group("ball-1").watched, twitch.group("ball-1").grants) == (20, 1)


def test_daily_limit_stops_watching_but_keeps_the_state_fresh(monkeypatch):
    twitch = FakeTwitch(Clock(T0), [_balls(), _lines()], [Channel("jc1")],
                        owned=["piplup"], selection={TRACK: "lane-prinplup"})
    sim = Sim(monkeypatch, twitch, settings={"QUEST_DAILY_MINUTES": "10"})

    sim.run(hours=2)

    assert len(twitch.minute_log) == 10, sim.text()
    reached = twitch.minute_log[-1][0]
    pause = sim.m.status()["pause"]
    assert (pause["reason"], pause["quiet"]) == ("Tageslimit erreicht", False)
    # Anders als die Ruhezeit ist das Tageslimit keine Funkstille: der Stand im Tab
    # bleibt aktuell, geschaut wird nicht mehr.
    later = twitch.contacts(reached + timedelta(minutes=10), T0 + timedelta(hours=2))
    assert later.count("ViewerRewardDropInventory") >= 10 and _player(later) == []


def test_collection_completes_with_silent_nights(monkeypatch):
    # Dieselbe Sammlung wie oben, aber mit Ruhezeit: jede Nacht endet der Kontakt um
    # Mitternacht und beginnt um 09:15 Uhr wieder, auch wenn Fenster, Proben und die
    # Kampagnenliste (alle 6 h) in der Nacht fällig geworden wären.
    twitch = FakeTwitch(Clock(T0), [_balls(), _lines()], [Channel("jc1")],
                        owned=["piplup"], selection={TRACK: "lane-prinplup"},
                        inventory="selected_only")
    sim = Sim(monkeypatch, twitch, settings={"QUEST_QUIET": "00:00-09:15"})

    # Ohne Ruhezeit ist die Sammlung an Tag 9 fertig; mit ihr auch, weil die Sitzungen
    # hier mittags liegen. Ein Tag Reserve.
    sim.run(until=T0 + timedelta(days=10), coarse=True)

    open_groups = [x.id for c in twitch.campaigns for x in c.groups if not x.claimed]
    assert open_groups == [], sim.text()
    assert sim.messages("kein Fortschritt") == []
    nights = [(QUIET_FROM + timedelta(days=n), QUIET_TO + timedelta(days=n)) for n in range(10)]
    assert [(a, twitch.contacts(a, b)) for a, b in nights if twitch.contacts(a, b)] == []
    # Tagsüber läuft die Pflege weiter: an jedem Tag kommt die Kampagnenliste neu.
    days = {t.date() for t, op in twitch.ops if op == "NewAllCampaignsPage"}
    assert len(days) >= 9
    sim.views()


def test_one_click_after_a_restart_at_night_loads_the_whole_state(monkeypatch):
    sim, twitch = _night(monkeypatch)
    sim.run(until=QUIET_FROM + timedelta(hours=3))
    before = sorted(l["group_id"] for l in sim.m.status()["lanes"])
    assert len(before) > 5

    sim.restart()
    sim.run(minutes=1)
    clicked = sim.clock.now
    sim.m.poke()
    sim.run(minutes=30)

    # Eine Runde genügt: auch die Linien, die nur aus der Kampagnenliste kommen.
    assert sorted(l["group_id"] for l in sim.m.status()["lanes"]) == before
    assert twitch.contacts(clicked + timedelta(seconds=30), sim.clock.now) == []


def test_error_from_the_evening_does_not_stand_as_an_alarm_all_night(monkeypatch):
    sim, twitch = _night(monkeypatch)
    twitch.channels["jc1"].live = False          # abends ist kein Kanal live
    sim.run(until=QUIET_FROM - timedelta(seconds=30))
    assert "kein Live-Kanal" in sim.m.status()["last_error"]

    sim.run(until=QUIET_FROM + timedelta(hours=3))

    # In der Ruhezeit versucht das Modul nichts: der Fehler vom Abend ist erledigt.
    status = sim.m.status()
    assert status["last_error"] == "" and status["alerts"] == []


def test_failed_click_at_night_shows_its_error_but_no_growing_alarm(monkeypatch):
    sim, twitch = _night(monkeypatch)
    sim.run(until=QUIET_FROM + timedelta(hours=2))
    sim.outage(monkeypatch)
    clicked = sim.clock.now
    sim.m.poke()
    sim.run(hours=3, check=False)

    status = sim.m.status()
    # Der Klick ist gescheitert, und das steht da. Wiederholt wird er nicht, also
    # gibt es auch keinen Alarm „Seit 180 min".
    assert "network error" in status["last_error"]
    assert status["alerts"] == []
    assert twitch.contacts(clicked, clicked + timedelta(seconds=30)) != []
    assert twitch.contacts(clicked + timedelta(seconds=30), sim.clock.now) == []
    # Der Stand im Tab ist weiter der vom Abend.
    assert datetime.fromisoformat(status["refreshed_at"]) < QUIET_FROM


def test_failing_first_round_after_quiet_time_is_not_shown_as_quiet_time(monkeypatch):
    sim, twitch = _night(monkeypatch)
    sim.run(until=QUIET_TO - timedelta(seconds=30))
    restore = sim.outage(monkeypatch)
    sim.run(minutes=15, check=False)

    # Die Ruhezeit ist vorbei und das Modul fragt wieder an: der Tab darf nicht weiter
    # „in der Ruhezeit keine Abfragen" behaupten, und der Fehler zählt als Störung.
    status = sim.m.status()
    assert status["pause"] is None and "network error" in status["last_error"]
    assert (status["decision"] or {}).get("reason") != "Ruhezeit"
    assert [a["level"] for a in status["alerts"]] == ["error"]

    restore()
    sim.run(hours=1, check=False)

    assert (twitch.group("ball-1").watched, twitch.group("ball-1").grants) == (20, 1)
    status = sim.m.status()
    assert status["last_error"] == "" and status["alerts"] == []


def test_switching_the_module_off_at_night_ends_the_quiet_note(monkeypatch):
    sim, twitch = _night(monkeypatch)
    sim.run(until=QUIET_FROM + timedelta(hours=2))

    sim.setting("QUEST_ENABLED", "0")
    sim.m.poke()                                 # so stößt die Oberfläche beim Speichern an
    sim.run(minutes=5)

    assert sim.m.status()["pause"] is None
    assert twitch.contacts(QUIET_FROM, sim.clock.now) == []

    # Wieder einschalten ist ein Klick: eine Runde, dann wieder Stille.
    sim.setting("QUEST_ENABLED", "1")
    on = sim.clock.now
    sim.m.poke()
    sim.run(until=QUIET_TO - timedelta(seconds=30))

    assert "ViewerRewardDropInventory" in twitch.contacts(on, on + timedelta(seconds=30))
    assert twitch.contacts(on + timedelta(seconds=30), QUIET_TO) == []
    assert sim.m.status()["pause"]["quiet"] is True
