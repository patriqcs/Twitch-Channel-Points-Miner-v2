# -*- coding: utf-8 -*-
"""Einstellungen des Quest-Moduls: Standardwerte und gespeicherte Werte."""
import json

from backend import quest


def test_config_defaults_when_nothing_is_stored(db):
    cfg = quest.get_config(db)

    assert cfg["enabled"] is False
    assert cfg["account"] == "patriQcs"
    assert (cfg["max_minutes"], cfg["stall_minutes"]) == (35, 8)
    assert (cfg["daily_minutes"], cfg["quiet"]) == (300, "02:00-08:00")
    assert cfg["auto_new"] is True
    assert cfg["auto_types"] == ["badge", "emote", "chest"]
    assert cfg["auto_max_minutes"] == 240
    assert [cfg[k] for k in ("auto_open", "streak_rescue", "humanize", "precheck", "bundle",
                             "fresh_first", "streak_channels")] == [True] * 7
    assert (cfg["priority"], cfg["pool"], cfg["order"]) == ([], [], [])
    assert (cfg["campaigns_on"], cfg["campaigns_off"], cfg["auto_keys"]) == ([], [], [])


def test_config_reads_stored_values_and_clamps_numbers(db):
    for key, value in {
        quest.ENABLED_KEY: "true", quest.ACCOUNT_KEY: " other ",
        quest.PRIORITY_KEY: "Glurak, pikachu\nGlurak", quest.POOL_KEY: "A, b",
        quest.MAX_MINUTES_KEY: "999", quest.STALL_MINUTES_KEY: "kaputt",
        quest.DAILY_LIMIT_KEY: "0", quest.QUIET_KEY: "",
        quest.AUTO_NEW_KEY: "0", quest.AUTO_TYPES_KEY: json.dumps(["emote", "unsinn"]),
        quest.HUMANIZE_KEY: "0", quest.BUNDLE_KEY: "on",
        quest.ORDER_KEY: json.dumps(["c2", "c1"]),
        quest.CAMPAIGNS_OFF_KEY: json.dumps(["x"]),
    }.items():
        quest.set_setting(db, key, value)
    db.commit()

    cfg = quest.get_config(db)

    assert (cfg["enabled"], cfg["account"]) == (True, "other")
    assert (cfg["priority"], cfg["priority_raw"]) == (["glurak", "pikachu"], "Glurak, pikachu\nGlurak")
    assert cfg["pool"] == ["a", "b"]
    assert (cfg["max_minutes"], cfg["stall_minutes"]) == (180, 8)   # Deckel 180, Unsinn -> Standard
    # Leere Ruhezeit ist eine Entscheidung (keine Ruhezeit), nicht „nichts gespeichert".
    assert (cfg["daily_minutes"], cfg["quiet"]) == (0, "")
    assert (cfg["auto_new"], cfg["auto_types"]) == (False, ["emote"])
    assert (cfg["humanize"], cfg["bundle"], cfg["precheck"]) == (False, True, True)
    assert cfg["order"] == ["c2", "c1"]                              # Reihenfolge bleibt erhalten
    assert cfg["campaigns_off"] == ["x"]


def test_config_sees_changes_made_in_the_same_session_before_commit(db):
    quest.set_setting(db, quest.ENABLED_KEY, "1")

    assert quest.get_config(db)["enabled"] is True
