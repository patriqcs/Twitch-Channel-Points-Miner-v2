# -*- coding: utf-8 -*-
"""Sub-Messung: zählt ein Sub für mehrere Kampagnen zugleich?

Das Modul kauft nie Subs. Es merkt sich nur die Sub-Zähler, die Twitch ohnehin
mitliefert, und wertet aus, was sich nach einem Sub des Nutzers bewegt hat.
"""
from datetime import datetime, timedelta, timezone

from backend import quest

NOW = datetime(2026, 12, 14, 19, 0, tzinfo=timezone.utc)
FALLOUT = {"506246": "Fallout 76"}
SOT = {"490377": "Sea of Thieves"}
META = {
    "pets": {"name": "Fallout 76: World Pets", "categories": FALLOUT, "need": 1},
    "dog": {"name": "Fallout 76 Dog Badge", "categories": FALLOUT, "need": 1},
    "sot": {"name": "SoT: Festival of Giving", "categories": SOT, "need": 3},
}
WIDE = {**META, "wide": {"name": "Holiday Collection", "categories": {**FALLOUT, **SOT},
                         "need": 3}}


def _sub_group(need, subs, group_id="g"):
    return {"id": group_id, "name": "Badge",
            "progressCriteria": {"requirementType": "SUB", "requirements": {"subs": need}},
            "self": None if subs == "locked" else {"status": "IN_PROGRESS", "currentSubs": subs}}


def _state(minutes_ago=3, **seen):
    """Messzustand, dessen Zähler vor wenigen Minuten zuletzt gesehen wurden."""
    t = (NOW - timedelta(minutes=minutes_ago)).isoformat()
    return {"seen": dict(seen), "at": {k: t for k in seen}, "complete_at": t, "events": []}


def _later(minutes):
    return NOW + timedelta(minutes=minutes)


def test_sub_counts_take_the_shared_counter_of_a_campaign_and_skip_everything_else():
    campaigns = [
        {"id": "holiday", "rewardGroups": [_sub_group(1, 3), _sub_group(2, 3), _sub_group(3, 3)]},
        {"id": "fresh", "rewardGroups": [_sub_group(1, None)]},      # Twitch liefert null statt 0
        {"id": "locked", "rewardGroups": [_sub_group(1, "locked")]},
        {"id": "watch", "rewardGroups": [{"id": "w", "progressCriteria": {
            "requirementType": "WATCH"}, "self": {"currentSubs": None}}]},
    ]

    assert quest.sub_counts(campaigns) == {"holiday": 3, "fresh": 0}


def test_sub_campaigns_lists_open_sub_rewards_with_their_categories():
    def group(kind, subs=0, bound=False, types=("badge",), connected=None):
        return {"kind": kind, "subs": subs, "channel_bound": bound,
                "category_map": dict(FALLOUT), "types": list(types),
                "rewards": [{"type": t, "connected": connected} for t in types]}
    discovered = [
        {"id": "pets", "name": "World Pets", "upcoming": False,
         "groups": [group("sub", 1), group("sub", 3), group("watch")]},
        {"id": "soon", "name": "Bald", "upcoming": True, "groups": [group("sub", 1)]},
        {"id": "streamer", "name": "Nur ein Kanal", "upcoming": False,
         "groups": [group("sub", 1, bound=True)]},
        {"id": "watchonly", "name": "Schauen", "upcoming": False, "groups": [group("watch")]},
        # Spielgegenstände kommen nur mit verknüpftem Spielkonto an; ohne Verknüpfung
        # ist unklar, ob Twitch den Sub dort überhaupt zählt -> kein Vergleich.
        {"id": "items", "name": "Spielgegenstand", "upcoming": False,
         "groups": [group("sub", 1, types=("item",))]},
        {"id": "linked", "name": "Verknüpftes Spiel", "upcoming": False,
         "groups": [group("sub", 2, types=("item",), connected=True)]},
    ]

    assert quest.sub_campaigns(discovered) == {
        "pets": {"name": "World Pets", "categories": FALLOUT, "need": 3},
        "linked": {"name": "Verknüpftes Spiel", "categories": FALLOUT, "need": 2}}


def test_first_observation_only_sets_the_baseline():
    state = {}

    notes = quest.sub_observe(state, {"pets": 1}, META, NOW, complete=True)

    assert notes == [] and state["events"] == []
    assert state["seen"] == {"pets": 1}


def test_two_campaigns_of_one_category_rising_together_means_a_sub_counts_twice():
    state = _state(pets=0)

    # Das Inventar führt beide Kampagnen; „dog" taucht dort zum ersten Mal auf.
    notes = quest.sub_observe(state, {"pets": 1, "dog": 1}, META, NOW, complete=True)

    event = state["events"][-1]
    assert event["state"] == "multi"
    assert [(c["id"], c["from"], c["to"]) for c in event["counted"]] == [
        ("dog", 0, 1), ("pets", 0, 1)]
    assert len(notes) == 1 and "Fallout 76 Dog Badge" in notes[0]
    view = quest.sub_measure_view(state, NOW)
    assert view["state"] == "multi" and view["verified"] is True
    assert "2 Kampagnen" in view["text"]


def test_counters_that_rose_across_a_long_blind_spot_give_no_verdict():
    # Das Modul war zwei Tage aus. Beide Zähler sind gestiegen, aber das können auch
    # zwei einzelne Subs gewesen sein.
    state = _state(minutes_ago=2 * 24 * 60, pets=0, dog=0)

    quest.sub_observe(state, {"pets": 1, "dog": 1}, META, NOW, complete=True)

    assert state["events"][-1]["state"] == "unclear"
    view = quest.sub_measure_view(state, NOW)
    assert (view["state"], view["verified"]) == ("none", False)
    assert "nicht eindeutig" in view["text"]


def test_comparable_campaign_that_rose_during_a_blind_spot_gives_no_verdict():
    # Kurz vor der Ruhezeit zählt der Sub für eine Kampagne. Bis zum nächsten Blick
    # vergehen neun Stunden ohne Abfragen; dann ist auch die zweite gestiegen. Ob
    # Twitch sie nachgezogen hat oder ein zweiter Sub dazukam, ist nicht zu sagen.
    state = _state(pets=0, dog=0)
    quest.sub_observe(state, {"pets": 1, "dog": 0}, META, NOW, complete=True)

    notes = quest.sub_observe(state, {"pets": 1, "dog": 1}, META, _later(9 * 60), complete=True)

    # Weder „nicht gezählt" noch ein zweites, eigenes Urteil für den späten Anstieg.
    assert len(state["events"]) == 1
    event = state["events"][-1]
    assert event["state"] == "unclear" and event["not_counted"] == []
    assert [c["id"] for c in event["unknown"]] == ["dog"]
    assert [n for n in notes if "nicht eindeutig" in n] != []
    view = quest.sub_measure_view(state, _later(9 * 60))
    assert (view["state"], view["verified"]) == ("none", False)
    # Auch ein weiterer Blick macht daraus kein „zählt für Dog, nicht für Pets".
    quest.sub_observe(state, {"pets": 1, "dog": 1}, META, _later(9 * 60 + 6), complete=True)
    assert len(state["events"]) == 1 and state["events"][-1]["state"] == "unclear"


def test_unchanged_comparable_campaign_means_counted_once_only_after_a_second_look():
    state = _state(pets=0, dog=0)

    # Kanal-Fortschritt eines Fallout-Kanals: nur eine der beiden hat gezählt. Twitch
    # könnte den zweiten Zähler einen Moment später nachziehen -> noch kein Urteil.
    quest.sub_observe(state, {"pets": 1, "dog": 0}, META, NOW, complete=False)
    event = state["events"][-1]
    assert event["state"] == "open"
    assert quest.sub_pending(state, _later(1)) == ["dog"]

    quest.sub_observe(state, {"pets": 1, "dog": 0}, META, _later(6), complete=False)

    assert event["state"] == "single" and len(state["events"]) == 1
    assert [c["id"] for c in event["not_counted"]] == ["dog"]
    view = quest.sub_measure_view(state, _later(6))
    assert view["state"] == "single" and view["verified"] is True
    assert "Fallout 76 Dog Badge" in view["text"]


def test_comparable_campaign_that_follows_a_moment_later_makes_it_multi():
    state = _state(pets=0, dog=0)
    quest.sub_observe(state, {"pets": 1, "dog": 0}, META, NOW, complete=False)

    quest.sub_observe(state, {"pets": 1, "dog": 1}, META, _later(2), complete=False)

    event = state["events"][-1]
    assert event["state"] == "multi" and len(state["events"]) == 1
    assert sorted(c["id"] for c in event["counted"]) == ["dog", "pets"]


def test_comparable_campaign_missing_from_the_answer_stays_pending_until_it_is_checked():
    state = _state(pets=0, dog=0)

    # Das Inventar führt „dog" nicht (nie begonnen): ob sie mitgezählt hat, ist offen.
    quest.sub_observe(state, {"pets": 1}, META, NOW, complete=True)
    event = state["events"][-1]
    assert (event["state"], event["pending"]) == ("open", ["dog"])
    assert quest.sub_pending(state, NOW) == ["dog"]
    assert quest.sub_measure_view(state, NOW)["verified"] is False

    # Zwei Nachprüfungen über einen Kanal der Kategorie: „dog" steht weiter bei 0.
    quest.sub_observe(state, {"pets": 1, "dog": 0}, META, _later(1), complete=False)
    assert event["state"] == "open"
    quest.sub_observe(state, {"pets": 1, "dog": 0}, META, _later(7), complete=False)
    assert (event["state"], event["pending"]) == ("single", [])
    assert len(state["events"]) == 1 and quest.sub_pending(state, _later(7)) == []


def test_pending_campaign_that_did_count_turns_the_measurement_into_multi():
    state = _state(pets=0, dog=0)
    quest.sub_observe(state, {"pets": 1}, META, NOW, complete=True)

    quest.sub_observe(state, {"pets": 1, "dog": 1}, META, _later(2), complete=False)

    event = state["events"][-1]
    assert event["state"] == "multi" and len(state["events"]) == 1
    assert sorted(c["id"] for c in event["counted"]) == ["dog", "pets"]


def test_later_sub_does_not_rewrite_an_old_measurement():
    # Sub 1 zählte nur für „pets"; „dog" konnte nie nachgesehen werden. Drei Tage
    # später zählt ein zweiter Sub für „dog": das ist eine neue Messung.
    state = _state(pets=0)
    quest.sub_observe(state, {"pets": 1}, META, NOW, complete=True)
    for hours in range(1, 72):                 # das Inventar wird laufend weiter gelesen
        quest.sub_observe(state, {"pets": 1}, META, NOW + timedelta(hours=hours), complete=True)

    quest.sub_observe(state, {"pets": 1, "dog": 1}, META, NOW + timedelta(days=3), complete=True)

    first, second = state["events"]
    assert first["state"] != "multi" and [c["id"] for c in first["counted"]] == ["pets"]
    assert [c["id"] for c in second["counted"]] == ["dog"]
    assert quest.sub_measure_view(state, NOW + timedelta(days=3))["state"] != "multi"


def test_pending_campaign_with_an_unknown_old_counter_gives_no_verdict():
    # „sot" wurde vor der ersten Beobachtung schon teilweise erfüllt und steht nicht
    # im Inventar. Der Zähler in der Nachprüfung kann von damals stammen.
    meta = {"wide": WIDE["wide"], "sot": META["sot"]}
    wide_sot = {"wide": {**WIDE["wide"], "categories": SOT}, "sot": META["sot"]}
    state = _state(wide=0)
    quest.sub_observe(state, {"wide": 1}, wide_sot, NOW, complete=True)
    assert state["events"][-1]["pending"] == ["sot"]

    quest.sub_observe(state, {"wide": 1, "sot": 2}, wide_sot, _later(1), complete=False)

    event = state["events"][-1]
    assert event["state"] == "unclear" and event["pending"] == []
    assert quest.sub_measure_view(state, _later(1))["verified"] is False
    assert meta    # (nur zur Dokumentation der beiden Kampagnen)


def test_campaign_already_finished_before_the_measurement_is_no_comparison():
    # „dog" war schon vor der ersten Beobachtung fertig (1 von 1) und steht nicht mehr
    # im Inventar: die Nachprüfung zeigt den alten Zähler, das ist kein Mitzählen.
    state = _state(pets=0)
    quest.sub_observe(state, {"pets": 1}, META, NOW, complete=True)

    quest.sub_observe(state, {"pets": 1, "dog": 1}, META, _later(1), complete=False)

    event = state["events"][-1]
    assert event["state"] == "alone" and event["counted"] == [
        {"id": "pets", "name": "Fallout 76: World Pets", "from": 0, "to": 1}]


def test_campaign_alone_in_its_category_gives_no_verdict():
    state = _state(sot=0)

    quest.sub_observe(state, {"sot": 1}, META, NOW, complete=True)

    assert state["events"][-1]["state"] == "alone"
    assert quest.sub_measure_view(state, NOW)["verified"] is False


def test_campaign_whose_categories_do_not_cover_the_sub_is_not_compared():
    # Der Sub zählte für die breite Kampagne (Fallout ODER Sea of Thieves). In welcher
    # Kategorie er war, ist unbekannt -> „dog" (nur Fallout) taugt nicht als Vergleich.
    state = _state(wide=0, dog=0)

    quest.sub_observe(state, {"wide": 1, "dog": 0}, WIDE, NOW, complete=False)

    assert state["events"][-1]["state"] == "alone"


def test_finished_campaign_is_no_comparison():
    # „dog" hat seine einzige Stufe schon: ein weiterer Sub kann dort nichts mehr zählen.
    state = _state(pets=0, dog=1)

    quest.sub_observe(state, {"pets": 1, "dog": 1}, META, NOW, complete=False)

    assert state["events"][-1]["state"] == "alone"


def test_unknown_campaign_in_a_channel_answer_only_sets_its_baseline():
    state = _state(pets=0)

    # Erste Sichtung über einen Kanal: der Zähler kann von früher stammen.
    notes = quest.sub_observe(state, {"dog": 2}, META, NOW, complete=False)

    assert notes == [] and state["events"] == []
    assert state["seen"]["dog"] == 2


def test_lower_reading_from_a_channel_does_not_start_a_new_measurement():
    state = _state(pets=3)

    quest.sub_observe(state, {"pets": 2}, META, NOW, complete=False)      # hinkt hinterher
    notes = quest.sub_observe(state, {"pets": 3}, META, _later(1), complete=True)

    assert notes == [] and state["events"] == [] and state["seen"]["pets"] == 3


def test_pending_checks_are_given_up_after_a_day():
    state = _state(pets=0)
    quest.sub_observe(state, {"pets": 1}, META, NOW, complete=True)

    assert quest.sub_pending(state, NOW + timedelta(hours=25)) == []


def test_view_without_measurement_says_so():
    view = quest.sub_measure_view({}, NOW)

    assert (view["state"], view["verified"], view["at"]) == ("none", False, None)
    assert "noch nicht gemessen" in view["text"]
