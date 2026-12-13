# -*- coding: utf-8 -*-
"""Tests für backend/quest.py — Planung der Pokémon-Badge-Quests (Reward-Drops).

Reine Logik: Kampagnen-JSON parsen, Lane-Zustand bewerten, nächste Aktion planen,
Quest-Kanal wählen, Spade-Payload bauen. Kein Netz, keine DB.
"""
import base64
import json
from datetime import datetime, timedelta, timezone

import pytest

from backend import quest

NOW = datetime(2026, 11, 4, 20, 0, 0, tzinfo=timezone.utc)
CATS = [{"id": "509658", "displayName": "Just Chatting"},
        {"id": "26936", "displayName": "Musik"}]


def _group(name, lane, minutes=0, grants=0, window=None, status="IN_PROGRESS",
           pre=True, earned=None, next_eligible=None, repeat=3, required=20):
    return {
        "id": f"grp-{name.lower()}", "name": name,
        "track": "pokemon#track-1", "lane": lane,
        "progressCriteria": {
            "requirementType": "WATCH",
            "requirements": {"minutesWatched": required, "subs": None},
            "isRepeatable": True, "isAutoProgressable": False,
            "repeatableConfig": {"repeatableTimes": repeat,
                                 "resetIntervalSeconds": 86400,
                                 "shouldCompleteAllRepeatsToEarn": True},
            "categories": CATS, "channels": None,
        },
        "self": {
            "status": status, "currentMinutesWatched": minutes, "currentSubs": 0,
            "grantCount": grants, "nextEligibleAt": next_eligible,
            "currentWindow": window, "hasPreconditionsMet": pre,
            "earnedReward": earned,
        },
        "rewards": [{"id": f"rew-{name.lower()}", "name": name,
                     "distributionType": "BADGE",
                     "dropDetail": {"badge": {"id": "x", "setID": name.lower()}},
                     "pool": None}],
    }


def _inventory(groups, campaign_id="camp-1", end="2027-01-30T22:59:59.999Z"):
    return {"currentUser": {"id": "73632915", "inventory": {
        "viewerRewardDropCampaignsInProgress": [{
            "id": campaign_id, "status": "ACTIVE", "name": "Pokemon Evolutions",
            "startAt": "2026-10-16T17:00:00Z", "endAt": end,
            "rewardGroups": groups,
        }]}}}


def _window(started: datetime):
    return {"startedAt": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expiresAt": (started + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")}


# ---------------------------------------------------------------- parsing

def test_parse_campaigns_builds_one_lane_per_watch_group():
    inv = _inventory([_group("Charmeleon", "lane-char", minutes=8, grants=2,
                             window=_window(NOW - timedelta(minutes=36))),
                      _group("Pikachu", "lane-pichu")])
    lanes = quest.parse_campaigns(inv)
    assert [l.name for l in lanes] == ["Charmeleon", "Pikachu"]
    c = lanes[0]
    assert c.lane == "lane-char" and c.track == "pokemon#track-1"
    assert c.campaign_id == "camp-1"
    assert c.minutes == 8 and c.grants == 2 and c.repeat_times == 3
    assert c.required_minutes == 20 and c.reset_seconds == 86400
    assert c.window_end == NOW - timedelta(minutes=36) + timedelta(hours=24)
    assert c.categories == {"509658", "26936"}
    assert c.campaign_end.year == 2027


def test_parse_campaigns_skips_non_watch_and_sub_groups():
    g = _group("Gastly", "lane-gastly")
    g["progressCriteria"]["requirementType"] = "SUBSCRIBE"
    g["progressCriteria"]["requirements"] = {"minutesWatched": None, "subs": 1}
    lanes = quest.parse_campaigns(_inventory([g, _group("Pikachu", "lane-pichu")]))
    assert [l.name for l in lanes] == ["Pikachu"]


def test_parse_campaigns_skips_channel_bound_groups_without_progression_track():
    """Kanalgebundene Streamer-Badges (z. B. „WoW Grinder": kein track, keine
    lane, keine Kategorien) dürfen nicht als Lane auftauchen — für sie gibt es
    keine Kanalwahl."""
    foreign = _group("WoW Grinder", "", required=480)
    foreign["track"] = None
    foreign["lane"] = None
    foreign["name"] = None
    foreign["progressCriteria"]["categories"] = []
    foreign["progressCriteria"]["channels"] = [{"id": "123"}]
    lanes = quest.parse_campaigns(_inventory([foreign, _group("Pikachu", "lane-p")]), now=NOW)
    assert [l.name for l in lanes] == ["Pikachu"]


def test_parse_campaigns_tolerates_missing_self():
    g = _group("Charizard", "lane-char")
    g["self"] = None
    lanes = quest.parse_campaigns(_inventory([g]))
    assert lanes[0].minutes == 0 and lanes[0].grants == 0
    assert lanes[0].preconditions_met is False  # unbekannt -> nicht spielbar


# ---------------------------------------------------------------- lane state

def test_lane_done_when_all_grants_collected_or_reward_earned():
    done = quest.parse_campaigns(_inventory([_group("A", "l", grants=3)]))[0]
    earned = quest.parse_campaigns(_inventory([_group("B", "m", grants=1,
                                                      earned={"id": "r", "name": "B"})]))[0]
    open_ = quest.parse_campaigns(_inventory([_group("C", "n", grants=2)]))[0]
    assert quest.lane_done(done) and quest.lane_done(earned)
    assert not quest.lane_done(open_)


def test_day_complete_when_window_open_and_minutes_reached():
    lane = quest.parse_campaigns(_inventory([
        _group("A", "l", minutes=20, grants=1, window=_window(NOW - timedelta(hours=1)))]))[0]
    assert quest.day_complete(lane, NOW) is True
    # abgelaufenes Fenster -> neuer Tag möglich
    assert quest.day_complete(lane, NOW + timedelta(hours=24)) is False


def test_ready_at_is_now_without_window_and_window_end_when_day_done():
    fresh = quest.parse_campaigns(_inventory([_group("A", "l")]))[0]
    assert quest.ready_at(fresh, NOW) == NOW
    started = NOW - timedelta(hours=2)
    done_today = quest.parse_campaigns(_inventory([
        _group("B", "m", minutes=20, grants=1, window=_window(started))]))[0]
    assert quest.ready_at(done_today, NOW) == started + timedelta(hours=24)
    # nextEligibleAt gewinnt, wenn später als das Fensterende
    later = (NOW + timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    gated = quest.parse_campaigns(_inventory([
        _group("C", "n", minutes=20, grants=1, window=_window(started),
               next_eligible=later)]))[0]
    assert quest.ready_at(gated, NOW) == NOW + timedelta(hours=30)


def test_ready_at_none_when_lane_done_or_preconditions_missing():
    done = quest.parse_campaigns(_inventory([_group("A", "l", grants=3)]))[0]
    locked = quest.parse_campaigns(_inventory([_group("B", "m", pre=False)]))[0]
    assert quest.ready_at(done, NOW) is None
    assert quest.ready_at(locked, NOW) is None


# ---------------------------------------------------------------- planning

def _lanes(*groups):
    return quest.parse_campaigns(_inventory(list(groups)))


def test_plan_keeps_selected_lane_while_it_still_needs_minutes_today():
    lanes = _lanes(_group("Charmeleon", "lane-char", minutes=8, grants=2,
                          window=_window(NOW - timedelta(minutes=30))),
                   _group("Pikachu", "lane-pichu"))
    d = quest.plan(lanes, selected_lane="lane-char", now=NOW, priority=["Pikachu"])
    assert d.action == "watch"
    assert d.lane.lane == "lane-char" and d.switch is False


def test_plan_switches_to_next_lane_when_selected_lane_done_for_today():
    lanes = _lanes(_group("Charmeleon", "lane-char", minutes=20, grants=2,
                          window=_window(NOW - timedelta(minutes=30))),
                   _group("Pikachu", "lane-pichu"),
                   _group("Wartortle", "lane-squirt"))
    d = quest.plan(lanes, selected_lane="lane-char", now=NOW,
                   priority=["Wartortle", "Pikachu"])
    assert d.action == "watch" and d.switch is True
    assert d.lane.lane == "lane-squirt"  # Priorität entscheidet


def test_plan_prefers_lane_closest_to_completion_when_no_priority_matches():
    lanes = _lanes(_group("Pikachu", "lane-pichu", grants=1),
                   _group("Wartortle", "lane-squirt", grants=2),
                   _group("Ivysaur", "lane-bulb", grants=0))
    d = quest.plan(lanes, selected_lane=None, now=NOW, priority=[])
    assert d.lane.lane == "lane-squirt"


def test_plan_idles_until_earliest_window_when_every_lane_done_for_today():
    s1 = NOW - timedelta(hours=3)
    s2 = NOW - timedelta(hours=1)
    lanes = _lanes(_group("A", "la", minutes=20, grants=1, window=_window(s1)),
                   _group("B", "lb", minutes=20, grants=1, window=_window(s2)))
    d = quest.plan(lanes, selected_lane="la", now=NOW, priority=[])
    assert d.action == "idle" and d.lane is None
    assert d.resume_at == s1 + timedelta(hours=24)


def test_plan_reports_done_when_nothing_is_left():
    lanes = _lanes(_group("A", "la", grants=3), _group("B", "lb", grants=3))
    d = quest.plan(lanes, selected_lane="la", now=NOW, priority=[])
    assert d.action == "done" and d.resume_at is None


def test_plan_skips_blocked_lanes_and_resumes_when_block_expires():
    lanes = _lanes(_group("A", "la"), _group("B", "lb"))
    until = NOW + timedelta(minutes=50)
    d = quest.plan(lanes, selected_lane="la", now=NOW, priority=["A"],
                   blocked={"la": until, "lb": until})
    assert d.action == "idle" and d.resume_at == until
    d2 = quest.plan(lanes, selected_lane="la", now=NOW, priority=["A"],
                    blocked={"la": until})
    assert d2.action == "watch" and d2.lane.lane == "lb" and d2.switch is True


def test_plan_ignores_expired_campaigns():
    lanes = quest.parse_campaigns(_inventory([_group("A", "la")],
                                             end="2026-11-01T00:00:00Z"))
    d = quest.plan(lanes, selected_lane=None, now=NOW, priority=[])
    assert d.action == "done"


# ---------------------------------------------------------------- channel pick

def test_pick_channel_prefers_current_channel_while_still_qualifying():
    live = {"a": ("509658", True), "b": ("26936", True), "c": ("32399", True)}
    assert quest.pick_channel(["a", "b", "c"], live, {"509658", "26936"},
                              current="b") == "b"
    # aktueller Kanal fällt aus der Kategorie -> nächster passender nach Pool-Reihenfolge
    live["b"] = ("32399", True)
    assert quest.pick_channel(["a", "b", "c"], live, {"509658", "26936"},
                              current="b") == "a"


def test_pick_channel_returns_none_when_nothing_qualifies():
    live = {"a": ("32399", True), "b": ("509658", False)}
    assert quest.pick_channel(["a", "b"], live, {"509658"}, current=None) is None


# ---------------------------------------------------------------- spade payload

def test_minute_watched_payload_matches_miner_format():
    raw = quest.minute_watched_payload(
        channel_id="78874179", broadcast_id="3192", user_id="73632915",
        login="krokoboss", game="Just Chatting", game_id="509658")
    decoded = json.loads(base64.b64decode(raw))
    assert decoded == [{"event": "minute-watched", "properties": {
        "channel_id": "78874179", "broadcast_id": "3192", "player": "site",
        "user_id": "73632915", "live": True, "channel": "krokoboss",
        "game": "Just Chatting", "game_id": "509658"}}]


# ---------------------------------------------------------------- config

def test_parse_priority_normalises_names():
    assert quest.parse_priority("Glurak, charizard\n Pikachu ,,") == [
        "glurak", "charizard", "pikachu"]


@pytest.mark.parametrize("name,expected", [
    ("Charmeleon", "Glutexo"), ("Charizard", "Glurak"), ("Ivysaur", "Bisaknosp"),
    ("Venusaur", "Bisaflor"), ("Wartortle", "Schillok"), ("Blastoise", "Turtok"),
    ("Pikachu", "Pikachu"), ("Haunter", "Alpollo"), ("Gengar", "Gengar"),
    ("Unknown Mon", "Unknown Mon"),
])
def test_german_name(name, expected):
    assert quest.german_name(name) == expected


# ---------------------------------------------------------------- watch outcome (Manager-Helfer)

def test_watch_outcome_continues_while_progress_arrives():
    lane = _lanes(_group("A", "la", minutes=12, grants=0, window=_window(NOW - timedelta(minutes=13))))[0]
    out = quest.watch_outcome(lane, start_minutes=0, started_at=NOW - timedelta(minutes=13),
                              last_progress_at=NOW - timedelta(minutes=1), now=NOW,
                              max_minutes=35, stall_minutes=8)
    assert out == "continue"


def test_watch_outcome_day_done_when_required_minutes_reached():
    lane = _lanes(_group("A", "la", minutes=20, grants=1, window=_window(NOW - timedelta(minutes=21))))[0]
    out = quest.watch_outcome(lane, start_minutes=0, started_at=NOW - timedelta(minutes=21),
                              last_progress_at=NOW, now=NOW, max_minutes=35, stall_minutes=8)
    assert out == "day_done"


def test_watch_outcome_stalled_when_no_progress_for_stall_window():
    lane = _lanes(_group("A", "la", minutes=5, grants=0, window=_window(NOW - timedelta(minutes=20))))[0]
    out = quest.watch_outcome(lane, start_minutes=5, started_at=NOW - timedelta(minutes=20),
                              last_progress_at=NOW - timedelta(minutes=9), now=NOW,
                              max_minutes=35, stall_minutes=8)
    assert out == "stalled"


def test_watch_outcome_capped_after_max_minutes():
    lane = _lanes(_group("A", "la", minutes=15, grants=0, window=_window(NOW - timedelta(minutes=40))))[0]
    out = quest.watch_outcome(lane, start_minutes=0, started_at=NOW - timedelta(minutes=40),
                              last_progress_at=NOW - timedelta(minutes=2), now=NOW,
                              max_minutes=35, stall_minutes=8)
    assert out == "capped"


# ---------------------------------------------------------------- expired campaigns / directory fallback

def test_parse_campaigns_drops_expired_campaigns():
    inv = _inventory([_group("HoB", "lane-hob")], campaign_id="old", end="2026-10-31T22:30:00Z")
    inv["currentUser"]["inventory"]["viewerRewardDropCampaignsInProgress"][0]["status"] = "EXPIRED"
    assert quest.parse_campaigns(inv, now=NOW) == []


def test_pick_from_directory_takes_biggest_stream_in_category():
    edges = [
        {"node": {"viewersCount": 900, "language": "DE", "broadcaster": {"id": "1", "login": "small"},
                  "game": {"id": "509658", "displayName": "Just Chatting"}}},
        {"node": {"viewersCount": 5000, "language": "DE", "broadcaster": {"id": "2", "login": "big"},
                  "game": {"id": "509658", "displayName": "Just Chatting"}}},
        {"node": {"viewersCount": 9000, "language": "DE", "broadcaster": {"id": "3", "login": "wrongcat"},
                  "game": {"id": "32399", "displayName": "Counter-Strike"}}},
    ]
    assert quest.pick_from_directory(edges, {"509658"}) == "big"
    assert quest.pick_from_directory([], {"509658"}) is None


# ---------------------------------------------------------------- player session (Edge-Tracking)

MASTER = """#EXTM3U
#EXT-X-TWITCH-INFO:NODE="dacaf1fd2c05.j.cloudfront.hls.ttvnw.net",MANIFEST-NODE-TYPE="weaver_cluster",MANIFEST-NODE="elastic-weaver.euc12",SUPPRESS="true",SERVER-TIME="1793825615.05",TRANSCODESTACK="transmux",TRANSCODEMODE="cbr_v1",USER-IP="1.2.3.4",SERVING-ID="2e36c4996c3f4bac94991abccb7cbf79",CLUSTER="cloudfront_prod_euc12_twitch_ispc",ABS="true",VIDEO-SESSION-ID="1903256118941097813",BROADCAST-ID="319264074342",STREAM-TIME="15756.0",FUTURE="true",B="false",USER-COUNTRY="DE",MANIFEST-CLUSTER="euc12",ORIGIN="euc12",C="aHR0cHM6Ly8zYjkwMzgucnVmaW8uaGxzLmxpdmUtdmlkZW8ubmV0L3YxL3NlZ21lbnQvQUJD"
#EXT-X-MEDIA:TYPE=VIDEO,GROUP-ID="chunked",NAME="1080p60 (source)",AUTOSELECT=YES,DEFAULT=YES
#EXT-X-STREAM-INF:BANDWIDTH=6000000,RESOLUTION=1920x1080,CODECS="avc1.64002A,mp4a.40.2",VIDEO="chunked",FRAME-RATE=60.000
https://edge.example/chunked.m3u8
#EXT-X-MEDIA:TYPE=VIDEO,GROUP-ID="160p30",NAME="160p",AUTOSELECT=YES,DEFAULT=YES
#EXT-X-STREAM-INF:BANDWIDTH=230000,RESOLUTION=284x160,CODECS="avc1.4D400C,mp4a.40.2",VIDEO="160p30",FRAME-RATE=30.000
https://edge.example/160p30.m3u8
"""


def test_parse_master_manifest_extracts_tracking_url_session_and_lowest_variant():
    m = quest.parse_master_manifest(MASTER)
    assert m["track_url"] == "https://3b9038.rufio.hls.live-video.net/v1/segment/ABC"
    assert m["serving_id"] == "2e36c4996c3f4bac94991abccb7cbf79"
    assert m["video_session_id"] == "1903256118941097813"
    assert m["broadcast_id"] == "319264074342"
    assert m["node"] == "dacaf1fd2c05.j.cloudfront.hls.ttvnw.net"
    assert m["lowest_url"] == "https://edge.example/160p30.m3u8"
    assert m["lowest_format"] == "160p30"


def test_parse_master_manifest_without_tracking_url_returns_none_track():
    text = MASTER.replace(',C="aHR0cHM6Ly8zYjkwMzgucnVmaW8uaGxzLmxpdmUtdmlkZW8ubmV0L3YxL3NlZ21lbnQvQUJD"', "")
    m = quest.parse_master_manifest(text)
    assert m["track_url"] is None and m["lowest_url"].endswith("160p30.m3u8")


def test_player_event_payload_carries_identity_session_and_minutes():
    m = quest.parse_master_manifest(MASTER)
    raw = quest.player_event_payload(
        "minute-watched", manifest=m, login="krokoboss", channel_id="78874179",
        user_id="73632915", user_login="patriqcs", device_id="dev-1", user_agent="UA/1",
        play_session_id="psid", game="Just Chatting", game_id="509658",
        minutes_logged=3, position=180.0)
    body = json.loads(base64.b64decode(raw))
    p = body["properties"]
    assert body["event"] == "minute-watched"
    assert p["minutes_logged"] == 3 and p["user_id"] == "73632915" and p["login"] == "patriqcs"
    assert p["serving_id"] == m["serving_id"] and p["video_session_id"] == m["video_session_id"]
    assert p["play_session_id"] == "psid" and p["device_id"] == "dev-1"
    assert p["platform"] == "web" and p["player"] == "site" and p["live"] is True
    assert p["channel"] == "krokoboss" and p["channel_id"] == "78874179"
    assert p["broadcast_id"] == "319264074342"
    assert p["game_id"] == "509658" and p["stream_format"] == "160p30"


def test_new_segments_returns_unseen_segment_urls_in_order():
    playlist = "#EXTM3U\n#EXTINF:2.0,\nhttps://e/s1.ts\n#EXTINF:2.0,\nhttps://e/s2.ts\n#EXTINF:2.0,\nhttps://e/s3.ts\n"
    assert quest.new_segments(playlist, seen={"https://e/s1.ts"}, limit=2) == ["https://e/s2.ts", "https://e/s3.ts"]
    assert quest.new_segments(playlist, seen={"https://e/s1.ts", "https://e/s2.ts", "https://e/s3.ts"}, limit=2) == []


def test_pick_channel_skips_excluded_channels():
    live = {"a": ("509658", True), "b": ("509658", True)}
    assert quest.pick_channel(["a", "b"], live, {"509658"}, current="a", exclude={"a"}) == "b"
    assert quest.pick_from_directory([
        {"node": {"viewersCount": 5, "language": "DE", "broadcaster": {"id": "1", "login": "a"},
                  "game": {"id": "509658", "displayName": "Just Chatting"}}}], {"509658"}, exclude={"a"}) is None


def test_plan_continues_on_same_lane_with_next_stage_after_first_stage_done():
    # Glutexo (fertig) und Glurak (offen) teilen sich dieselbe Lane-ID
    lanes = _lanes(_group("Charmeleon", "lane-char", minutes=20, grants=3,
                          window=_window(NOW - timedelta(minutes=5))),
                   _group("Charizard", "lane-char", minutes=0, grants=0),
                   _group("Pikachu", "lane-pichu"))
    d = quest.plan(lanes, selected_lane="lane-char", now=NOW, priority=[])
    assert d.action == "watch" and d.lane.name == "Charizard" and d.switch is False


# ---------------------------------------------------------------- tracklose Kampagnen (GTA VI)
GTA_CATS = [{"id": "1867279146", "displayName": "Grand Theft Auto VI"}]


def _gta_group(minutes=0, grants=0, window=None, pre=True):
    """„GTA DVD Drops" wie live am 2026-11-22: kein track/lane, 60 min, 6 Tage, Truhe."""
    g = _group("GTA DVD Drops", "", minutes=minutes, grants=grants, window=window,
               pre=pre, repeat=6, required=60)
    g["id"] = "grp-gta"
    g["track"] = None
    g["lane"] = None
    g["progressCriteria"]["isAutoProgressable"] = True
    g["progressCriteria"]["repeatableConfig"]["shouldCompleteAllRepeatsToEarn"] = False
    g["progressCriteria"]["categories"] = GTA_CATS
    g["rewards"] = [{"id": "chest", "name": "GTA DVD Chest", "distributionType": "POOL",
                     "thumbnailURL": "https://x/default.png", "dropDetail": None,
                     "pool": {"id": "chest", "rewards": [
                         {"id": "r1", "name": "Purple Chain", "thumbnailURL": "https://x/p.png",
                          "dropDetail": {"badge": {"id": "a", "setID": "purple-chain"}}},
                         {"id": "r2", "name": "Bronze Chain", "thumbnailURL": "https://x/b.png",
                          "dropDetail": {"badge": {"id": "b", "setID": "bronze-chain"}}}]}}]
    return g


def _gta_campaign(groups, end="2026-12-01T07:59:59.999Z"):
    return {"id": "camp-gta", "status": "ACTIVE", "name": "GTAVI Launch Celebration",
            "startAt": "2026-11-18T11:00:00Z", "endAt": end, "rewardGroups": groups}


def _with_gta(inv, groups):
    inv["currentUser"]["inventory"]["viewerRewardDropCampaignsInProgress"].append(
        _gta_campaign(groups))
    return inv


def test_parse_campaigns_accepts_category_campaign_without_track():
    lanes = quest.parse_campaigns(_with_gta(_inventory([]), [_gta_group(minutes=12, grants=2)]),
                                  now=NOW)
    assert len(lanes) == 1
    g = lanes[0]
    assert g.trackless and g.key == "grp-gta" and g.lane == ""
    assert g.required_minutes == 60 and g.repeat_times == 6 and g.grants == 2
    assert g.categories == {"1867279146"}
    assert [p["badge_set"] for p in g.pool] == ["purple-chain", "bronze-chain"]
    assert g.to_dict()["trackless"] is True


def test_plan_watches_trackless_lane_without_switching():
    lanes = quest.parse_campaigns(_with_gta(_inventory([]), [_gta_group(minutes=12, grants=2)]),
                                  now=NOW)
    d = quest.plan(lanes, selected_lane=None, now=NOW, priority=[])
    assert d.action == "watch" and d.lane.group_id == "grp-gta" and d.switch is False


def test_plan_prefers_campaign_with_earlier_deadline_over_selected_lane():
    inv = _with_gta(_inventory([_group("Pikachu", "lane-pichu", minutes=5)]), [_gta_group()])
    lanes = quest.parse_campaigns(inv, now=NOW)
    d = quest.plan(lanes, selected_lane="lane-pichu", now=NOW, priority=["Pikachu"])
    assert d.lane.group_id == "grp-gta" and d.switch is False


def test_plan_falls_back_to_other_campaign_while_trackless_day_is_full():
    inv = _with_gta(_inventory([_group("Pikachu", "lane-pichu")]),
                    [_gta_group(minutes=60, grants=2, window=_window(NOW - timedelta(hours=2)))])
    lanes = quest.parse_campaigns(inv, now=NOW)
    d = quest.plan(lanes, selected_lane=None, now=NOW, priority=[])
    assert d.action == "watch" and d.lane.lane == "lane-pichu" and d.switch is True


def test_plan_idles_until_trackless_window_expires_and_respects_block_by_group():
    start = NOW - timedelta(hours=2)
    full = quest.parse_campaigns(_with_gta(_inventory([]), [
        _gta_group(minutes=60, grants=2, window=_window(start))]), now=NOW)
    d = quest.plan(full, selected_lane=None, now=NOW, priority=[])
    assert d.action == "idle" and d.resume_at == start + timedelta(hours=24)
    open_ = quest.parse_campaigns(_with_gta(_inventory([]), [_gta_group()]), now=NOW)
    until = NOW + timedelta(minutes=30)
    d2 = quest.plan(open_, selected_lane=None, now=NOW, priority=[], blocked={"grp-gta": until})
    assert d2.action == "idle" and d2.resume_at == until


def test_parse_campaigns_merges_extra_groups_of_known_campaigns_only():
    """Golden Iguana („Ultimate Reward") steht nur im Kanal-Fortschritt."""
    ultimate = _gta_group()
    ultimate["id"] = "grp-ultimate"
    ultimate["name"] = "Ultimate Reward"
    ultimate["self"] = None
    extra = [_gta_campaign([_gta_group(minutes=3), ultimate]),
             {"id": "camp-foreign", "status": "ACTIVE", "name": "Fremd",
              "endAt": "2026-12-01T07:59:59Z", "rewardGroups": [_gta_group()]}]
    extra[1]["rewardGroups"][0]["id"] = "grp-foreign"
    lanes = quest.parse_campaigns(_with_gta(_inventory([]), [_gta_group(minutes=12)]),
                                  now=NOW, extra=extra)
    assert [l.group_id for l in lanes] == ["grp-gta", "grp-ultimate"]
    assert lanes[0].minutes == 12              # Inventar gewinnt bei Dubletten
    assert lanes[1].preconditions_met is False  # gesperrt, bis Twitch sie freigibt
    assert quest.plan(lanes[1:], None, NOW, []).action == "done"


def test_watch_outcome_cap_scales_with_required_minutes():
    lane = quest.parse_campaigns(_with_gta(_inventory([]), [_gta_group(minutes=40)]), now=NOW)[0]
    started = NOW - timedelta(minutes=50)
    assert quest.watch_outcome(lane, 0, started, NOW - timedelta(minutes=1), NOW, 35, 10) == "continue"
    assert quest.watch_outcome(lane, 0, NOW - timedelta(minutes=76), NOW - timedelta(minutes=1),
                               NOW, 35, 10) == "capped"


# ---------------------------------------------------------------- Kampagnenliste

def _listed(campaign_id, name, groups, game=None, brand="", start="2026-11-01T00:00:00Z",
            end="2026-12-01T07:59:59.999Z", status="ACTIVE"):
    return {"id": campaign_id, "status": status, "name": name, "brandName": brand,
            "startAt": start, "endAt": end, "game": game, "rewardGroups": groups}


def _item_group():
    g = _gta_group()
    g["id"] = "grp-item"
    g["rewards"] = [{"id": "r", "name": "500 Coins", "distributionType": "DIRECT_ENTITLEMENT",
                     "dropDetail": None, "pool": None}]
    return g


def test_parse_discovery_lists_everything_but_marks_only_twitch_watch_rewards_startable():
    sub = _gta_group()
    sub["id"] = "grp-sub"
    sub["progressCriteria"]["requirementType"] = "SUB"
    sub["progressCriteria"]["requirements"] = {"minutesWatched": None, "subs": 2}
    data = {"dropsCampaigns": [
        _listed("camp-gta", "GTAVI Launch Celebration", [_gta_group(), sub]),
        _listed("camp-items", "November Drops", [_item_group()]),
        _listed("camp-sub", "Sub Badge", [sub]),
        _listed("camp-old", "Vorbei", [_gta_group()], end="2026-11-01T00:00:00Z"),
    ]}
    found = {c["id"]: c for c in quest.parse_discovery(data, now=NOW)}
    assert set(found) == {"camp-gta", "camp-items", "camp-sub"}
    assert found["camp-gta"]["startable"] is True and found["camp-gta"]["upcoming"] is False
    assert [(g["kind"], g["startable"]) for g in found["camp-gta"]["groups"]] == [
        ("watch", True), ("sub", False)]
    assert found["camp-gta"]["groups"][1]["requirement"] == "2 Subs (neu oder verschenkt)"
    assert found["camp-items"]["startable"] is False and found["camp-items"]["types"] == ["item"]
    assert found["camp-sub"]["startable"] is False


def test_campaign_auto_key_prefers_game_then_single_category_then_brand():
    game = {"id": "42", "displayName": "PAYDAY 3"}
    assert quest.campaign_auto_key(_listed("a", "x", [_gta_group()], game=game)) == ("g:42", "PAYDAY 3")
    key, label = quest.campaign_auto_key(_listed("a", "x", [_gta_group()]))
    assert key.startswith("g:") and label
    many = _listed("a", "x", [_group("Pikachu", "lane-pichu")], brand="Pokemon")
    assert quest.campaign_auto_key(many) == ("b:pokemon", "Pokemon")
    assert quest.campaign_auto_key(_listed("a", "x", [_group("Pikachu", "lane-pichu")])) == ("", "")


def test_campaign_state_manual_off_beats_everything_and_unstarted_is_new():
    cfg = {"campaigns_on": ["c-on"], "campaigns_off": ["c-off"], "auto_keys": ["g:42"]}
    assert quest.campaign_state("c-new", "g:1", False, cfg) == "new"
    assert quest.campaign_state("c-new", "g:1", True, cfg) == "on"      # schon begonnen
    assert quest.campaign_state("c-on", "", False, cfg) == "on"
    assert quest.campaign_state("c-auto", "g:42", False, cfg) == "on"
    assert quest.campaign_state("c-off", "g:42", True, cfg) == "off"


def test_parse_campaigns_seeds_only_campaigns_missing_from_inventory():
    inv = _with_gta(_inventory([]), [_gta_group(minutes=12, grants=2)])
    listed_gta = _listed("camp-gta", "GTAVI Launch Celebration", [_gta_group()])
    listed_gta["id"] = inv["currentUser"]["inventory"]["viewerRewardDropCampaignsInProgress"][-1]["id"]
    other = _gta_group()
    other["id"] = "grp-bones"
    other["name"] = "RuneScape Bones"
    lanes = quest.parse_campaigns(inv, now=NOW, seeds=[
        listed_gta, _listed("camp-osrs", "OSRS Hardcore Worlds", [other])])
    by = {l.group_id: l for l in lanes}
    gta = [l for l in lanes if l.name == "GTA DVD Drops"]
    assert len(gta) == 1 and gta[0].seed is False and gta[0].minutes == 12   # echter Stand bleibt
    assert by["grp-bones"].seed is True and by["grp-bones"].minutes == 0


def test_parse_campaigns_does_not_seed_upcoming_items_or_locked_final_rewards():
    final = _gta_group()
    final["id"] = "grp-final"
    final["progressCriteria"]["isAutoProgressable"] = False
    empty = {"currentUser": {"inventory": {"viewerRewardDropCampaignsInProgress": []}}}
    lanes = quest.parse_campaigns(empty, now=NOW, seeds=[
        _listed("camp-later", "Später", [_gta_group()], start="2026-11-20T00:00:00Z"),
        _listed("camp-items", "Items", [_item_group()]),
        _listed("camp-final", "Final", [final]),
    ])
    assert lanes == []


def test_parse_discovery_lists_unstartable_badge_campaigns_as_manual():
    final = _gta_group()
    final["progressCriteria"]["isAutoProgressable"] = False
    found = quest.parse_discovery({"dropsCampaigns": [
        _listed("camp-odd", "Unbekannte Form", [final]),
        _listed("camp-gta", "GTAVI Launch Celebration", [_gta_group()])]}, now=NOW)
    by = {c["id"]: c for c in found}
    assert by["camp-odd"]["startable"] is False and len(by["camp-odd"]["groups"]) == 1
    assert by["camp-gta"]["startable"] is True


# ---------------------------------------------------------------- echter Stand / Auto-Freigabe

def test_reward_type_maps_twitch_distribution_types():
    kinds = [quest.reward_type({"distributionType": t})
             for t in ("BADGE", "EMOTE", "POOL", "CODE", "DIRECT_ENTITLEMENT", "NEU")]
    assert kinds == ["badge", "emote", "chest", "code", "item", "other"]


def test_availability_locks_groups_without_self_and_reads_real_progress():
    haunter = _group("Haunter", "lane-gastly")
    haunter["self"] = None
    claimed = _group("Charmeleon", "lane-char", minutes=20, grants=3, status="CLAIMED",
                     earned={"id": "r"})
    avail = quest.parse_availability([{"id": "c", "rewardGroups": [haunter, claimed]}])
    assert avail["grp-haunter"]["locked"] is True
    assert avail["grp-charmeleon"]["locked"] is False

    empty = {"currentUser": {"inventory": {"viewerRewardDropCampaignsInProgress": []}}}
    seeds = [_listed("camp-evo", "Pokemon Evolutions", [
        _group("Haunter", "lane-gastly"), _group("Charmeleon", "lane-char"),
        _group("Snorlax", "lane-munchlax")])]
    lanes = quest.parse_campaigns(empty, now=NOW, seeds=seeds)
    quest.apply_availability(lanes, avail)
    by = {l.name: l for l in lanes}
    assert by["Haunter"].locked and quest.ready_at(by["Haunter"], NOW) is None
    assert quest.lane_done(by["Charmeleon"]) and by["Charmeleon"].checked
    assert by["Snorlax"].checked is False          # noch nicht geprüft -> erst prüfen, dann schauen


def test_auto_new_respects_switch_types_and_minute_cap():
    emote = _gta_group()
    emote["rewards"][0]["distributionType"] = "EMOTE"
    camp = quest.parse_discovery({"dropsCampaigns": [_listed("c", "Emote", [emote])]}, now=NOW)[0]
    need = camp["max_group_minutes"]
    cfg = {"auto_new": True, "auto_types": ["emote"], "auto_max_minutes": need}
    assert quest.campaign_decision("c", "", False, cfg, camp) == ("on", "auto")
    assert quest.campaign_state("c", "", False, {**cfg, "auto_new": False}, camp) == "new"
    assert quest.campaign_state("c", "", False, {**cfg, "auto_types": ["badge"]}, camp) == "new"
    assert quest.campaign_state("c", "", False, {**cfg, "auto_max_minutes": need - 1}, camp) == "new"
    assert quest.campaign_state("c", "", False, {**cfg, "campaigns_off": ["c"]}, camp) == "off"
    items = quest.parse_discovery({"dropsCampaigns": [_listed("i", "Items", [_item_group()])]}, now=NOW)[0]
    assert quest.campaign_state("i", "", False, {**cfg, "auto_types": ["item"]}, items) == "new"


def test_group_view_and_bucket():
    camp = quest.parse_discovery({"dropsCampaigns": [_listed("c", "Evo", [
        _group("Haunter", "lane-gastly"), _group("Pikachu", "lane-pichu")])]}, now=NOW)[0]
    haunter, pikachu = camp["groups"]
    assert quest.prerequisite_set(haunter) == "gastly"
    v = quest.group_view(haunter, None, {"locked": True, "self": None}, set(), False)
    assert v["state"] == "locked"
    assert quest.group_view(pikachu, None, None, {"pikachu"}, False)["state"] == "done"
    assert quest.group_view(pikachu, None, None, set(), True)["state"] == "running"
    assert quest.group_view(pikachu, None, None, set(), False)["state"] == "ready"

    def bucket(states, state="on", upcoming=False):
        return quest.campaign_bucket({"upcoming": upcoming, "groups": [{"state": s} for s in states]}, state)
    assert bucket(["done", "done"]) == "done"
    assert bucket(["done", "locked"]) == "blocked"
    assert bucket(["ready", "locked"]) == "active"
    assert bucket(["waiting"], state="new") == "available"
    assert bucket(["item", "done"]) == "items"
    assert quest.campaign_bucket({"groups": [{"state": "sub", "types": ["item"]}]}, "new") == "items"
    assert quest.campaign_bucket({"groups": [{"state": "sub", "types": ["badge"]}]}, "new") == "subs"
    assert bucket(["sub", "locked"]) == "blocked"
    assert bucket(["running", "ready"]) == "running"
    assert bucket(["ready"], upcoming=True) == "upcoming"


def test_reward_sources_names_where_a_badge_comes_from():
    ball = _gta_group()
    ball["name"] = "Poké Ball"
    ball["rewards"] = [{"id": "p", "name": "Poké Ball", "distributionType": "POOL", "dropDetail": None,
                        "pool": {"id": "x", "rewards": [{"id": "y", "name": "Piplup", "thumbnailURL": "",
                                 "dropDetail": {"badge": {"id": "b", "setID": "piplup"}}}]}}]
    camps = quest.parse_discovery({"dropsCampaigns": [_listed("c", "Holiday", [ball])]}, now=NOW)
    src = quest.reward_sources(camps)["piplup"]
    assert src[0]["group"] == "Poké Ball" and "zuschauen" in src[0]["requirement"]


def test_reward_sources_keep_cheapest_variant_per_group_and_kind():
    def ball(gid, subs):
        g = _gta_group()
        g["id"] = gid
        g["name"] = "Great Ball"
        g["progressCriteria"]["requirementType"] = "SUB"
        g["progressCriteria"]["requirements"] = {"minutesWatched": None, "subs": subs}
        g["rewards"] = [{"id": "p", "name": "Great Ball", "distributionType": "POOL", "dropDetail": None,
                         "pool": {"id": "x", "rewards": [{"id": "y", "name": "Psyduck", "thumbnailURL": "",
                                  "dropDetail": {"badge": {"id": "b", "setID": "psyduck"}}}]}}]
        return g
    camps = quest.parse_discovery({"dropsCampaigns": [
        _listed("c", "Holiday", [ball("a", 2), ball("b", 1), ball("c", 3)])]}, now=NOW)
    src = quest.reward_sources(camps)["psyduck"]
    assert [s["requirement"] for s in src] == ["1 Sub (neu oder verschenkt)"]


def test_parse_legendary_counts_chests_and_sorts_pool_by_rarity():
    data = {"legendaryEmoteSeason": {"id": "s", "campaign": {"id": "s", "name": "Legendary Emotes"},
            "emotePool": [{"tier": "DIVINE", "isOwned": False, "emote": {"id": "e2", "token": "KappaDivine"}},
                          {"tier": "RARE", "isOwned": True, "emote": {"id": "e1", "token": "LULRare"}}],
            "userProgress": {"chestInventory": [{"chestType": "PAID", "unopenedCount": 7},
                                                {"chestType": "FREE", "unopenedCount": 1}]}}}
    out = quest.parse_legendary(data)
    assert [e["token"] for e in out["pool"]] == ["LULRare", "KappaDivine"]
    assert out["pool"][0]["owned"] and "e1" in out["pool"][0]["image"]
    assert out["chests"] == {"free": 1, "paid": 7, "ftue": 0}
    assert quest.parse_legendary({"legendaryEmoteSeason": None}) is None


def test_seed_lane_takes_live_minutes_from_channel_progress():
    # Kampagne zählt, taucht aber nie im Inventar auf -> Stand kommt aus dem Kanal-Fortschritt.
    empty = {"currentUser": {"inventory": {"viewerRewardDropCampaignsInProgress": []}}}
    seeds = [_listed("camp-rs", "Return to RuneScape", [_gta_group()])]
    live = _gta_group(minutes=9)
    lanes = quest.parse_campaigns(empty, now=NOW, seeds=seeds)
    quest.apply_availability(lanes, quest.parse_availability([{"id": "camp-rs", "rewardGroups": [live]}]))
    assert lanes[0].seed and lanes[0].checked and lanes[0].minutes == 9


# ---------------------------------------------------------------- Reihenfolge, Ruhezeit, Zeitplan

def test_plan_manual_order_beats_deadline():
    inv = _with_gta(_inventory([_group("Pikachu", "lane-pichu")]), [_gta_group()])
    lanes = quest.parse_campaigns(inv, now=NOW)
    gta = next(l for l in lanes if l.trackless)
    poke = next(l for l in lanes if not l.trackless)
    assert quest.plan(lanes, None, NOW, []).lane is gta            # frühere Frist
    d = quest.plan(lanes, None, NOW, [], order=[poke.campaign_id])
    assert d.lane is poke and d.switch is True


def test_quiet_hours_and_daily_limit():
    q = quest.parse_quiet("02:00-08:00")
    assert q == (120, 480) and quest.parse_quiet("") is None and quest.parse_quiet("x") is None
    day = datetime(2026, 12, 12, 0, 0)
    assert quest.quiet_until(day.replace(hour=3), q) == day.replace(hour=8)
    assert quest.quiet_until(day.replace(hour=9), q) is None
    night = quest.parse_quiet("23:00-07:00")
    assert quest.quiet_until(day.replace(hour=23, minute=30), night) == day + timedelta(days=1, hours=7)
    assert quest.quiet_until(day.replace(hour=6), night) == day.replace(hour=7)
    assert quest.quiet_until(day.replace(hour=12), night) is None
    until, why = quest.pause_until(day.replace(hour=15), q, 300, 300)
    assert why == "Tageslimit erreicht" and until == day + timedelta(days=1)   # ab Mitternacht wieder
    assert quest.pause_until(day.replace(hour=15), night, 300, 300)[0] == day + timedelta(days=1, hours=7)
    assert quest.pause_until(day.replace(hour=15), q, 300, 299) == (None, "")
    assert quest.pause_until(day.replace(hour=15), q, 0, 9999) == (None, "")


def test_forecast_spreads_repeat_days_and_flags_missed_deadline():
    lanes = quest.parse_campaigns(_inventory([_group("Pikachu", "lane-pichu")]), now=NOW)
    local = datetime(2026, 11, 4, 21, 0)
    f = quest.forecast(lanes, NOW, local, [], [], 0, None, 0)["grp-pikachu"]
    eta = datetime.fromisoformat(f["eta"])
    # 3 Tage zu je 20 min, rollierende 24-h-Fenster: fertig nach gut 2 Tagen
    assert timedelta(days=2) < eta - NOW < timedelta(days=2, hours=1)
    assert f["late"] is False and f["minutes_left"] == 60
    tight = quest.parse_campaigns(_inventory([_group("Pikachu", "lane-pichu")],
                                             end="2026-11-05T20:00:00Z"), now=NOW)
    assert quest.forecast(tight, NOW, local, [], [], 0, None, 0)["grp-pikachu"]["late"] is True


def test_forecast_reports_unreachable_goal_under_daily_limit():
    # 60 min je 24-h-Fenster, aber nur 30 min pro Tag erlaubt -> wird nie fertig.
    lanes = quest.parse_campaigns(_with_gta(_inventory([]), [_gta_group()]), now=NOW)
    gid = lanes[0].group_id
    local = datetime(2026, 11, 4, 12, 0)
    assert quest.forecast(lanes, NOW, local, [], [], 0, None, 0)[gid]["late"] is False
    capped = quest.forecast(lanes, NOW, local, [], [], 30, None, 0)[gid]
    assert capped["eta"] is None and capped["late"] is True


def test_item_groups_become_startable_once_the_game_account_is_linked():
    camp = _listed("camp-items", "November Drops", [_item_group()])
    assert quest.describe_campaign(camp, NOW)["startable"] is False
    rid = camp["rewardGroups"][0]["rewards"][0]["id"]
    quest.set_connected(camp, {rid: {"connected": True, "url": "https://x/link"}})
    c = quest.describe_campaign(camp, NOW)
    assert c["startable"] is True and c["auto_types"] == ["item"]
    assert c["groups"][0]["rewards"][0]["connected"] is True
    assert quest.group_view(c["groups"][0], None, None, set(), False)["state"] == "ready"
    empty = {"currentUser": {"inventory": {"viewerRewardDropCampaignsInProgress": []}}}
    assert len(quest.parse_campaigns(empty, now=NOW, seeds=[camp])) == 1


def test_claimable_lane_counts_as_done_for_planning():
    lanes = quest.parse_campaigns(_with_gta(_inventory([]), [_gta_group()]), now=NOW)
    lanes[0].status = "CLAIMABLE"
    assert quest.lane_done(lanes[0]) and quest.plan(lanes, None, NOW, []).action == "done"


def test_streaks_sorted_and_rescue_candidate():
    data = {"batchGetWatchStreaks": [
        {"channel": {"id": "1", "displayName": "A", "name": "a", "stream": {"id": "s"}},
         "value": 100, "isSuspended": False, "state": "ACTIVE", "expiresAt": None},
        {"channel": {"id": "2", "displayName": "B", "name": "b", "stream": None},
         "value": 80, "isSuspended": True, "state": "SUSPENDED", "expiresAt": "2026-12-12T22:21:35Z"},
        {"channel": {"id": "3", "displayName": "C", "name": "c", "stream": {"id": "t"}},
         "value": 40, "isSuspended": True, "state": "SUSPENDED", "expiresAt": "2026-12-13T10:00:00Z"},
    ]}
    st = quest.parse_streaks(data)
    assert [s["name"] for s in st] == ["B", "C", "A"]
    assert quest.streak_to_rescue(st)["login"] == "c"          # B ist nicht live
    assert quest.streak_to_rescue(st, tried={"3"}) is None


def _balls():
    """Drei gleiche Bälle einer Kampagne ohne Lane-Auswahl (nach drei Subs)."""
    lanes = quest.parse_campaigns(_inventory([_group("A", "x"), _group("B", "y"),
                                              _group("C", "z")]), now=NOW)
    for l in lanes:
        l.name, l.lane = "Great Ball", ""
    assert all(l.trackless for l in lanes)
    return lanes


def test_counting_twin_finds_the_copy_twitch_is_counting():
    a, b, c = _balls()
    seen = {l.group_id: 0 for l in (a, b, c)}
    assert quest.counting_twin(a, [a, b, c], seen) is None
    c.minutes = 3
    assert quest.counting_twin(a, [a, b, c], seen) is c
    other = _balls()[1]
    other.campaign_id, other.minutes = "andere", 5
    assert quest.counting_twin(a, [a, other], {other.group_id: 0}) is None


def test_forecast_counts_identical_rewards_one_after_another():
    lanes = _balls()
    f = quest.forecast(lanes, NOW, datetime(2026, 11, 4, 21, 0), [], [], 0, None, 0)
    etas = sorted(datetime.fromisoformat(v["eta"]) for v in f.values())
    # der zweite Ball beginnt erst, wenn der erste ganz fertig ist: je gut 2 Tage
    assert timedelta(days=2) < etas[0] - NOW < timedelta(days=2, hours=1)
    assert timedelta(days=2) < etas[1] - etas[0] < timedelta(days=2, hours=2)
    assert timedelta(days=6) < etas[2] - NOW < timedelta(days=6, hours=6)


def test_plan_skips_untouched_twins_while_one_is_running():
    a, b, c = _balls()
    a.minutes, a.grants = 20, 1
    a.window_end = NOW + timedelta(hours=20)
    assert quest.twin_queued(b, [a, b, c]) and not quest.twin_queued(a, [a, b, c])
    d = quest.plan([a, b, c], None, NOW, [])
    assert d.action == "idle"
    a.grants, a.status = 3, "CLAIMED"
    assert quest.plan([a, b, c], None, NOW, []).lane in (b, c)


def test_waiting_twins_do_not_invent_a_resume_time():
    # Der laufende Ball ist für heute voll (sein Fenster endet in 9 Stunden), die beiden
    # anderen warten auf ihn: weiter geht es mit dem Fensterende, nicht „in einer Stunde".
    a, b, c = _balls()
    a.minutes, a.grants = 20, 1
    a.window_end = NOW + timedelta(hours=9)

    d = quest.plan([a, b, c], None, NOW, [])

    assert (d.action, d.resume_at) == ("idle", NOW + timedelta(hours=9))


def test_waiting_twins_stay_planned_when_the_running_copy_cannot_continue():
    # Kann der laufende Ball gerade selbst nicht weiter (Vorbedingung fehlt), sind die
    # wartenden nicht „fertig": später noch einmal nachsehen.
    a, b, c = _balls()
    a.minutes, a.grants = 5, 1
    a.preconditions_met = False

    d = quest.plan([a, b, c], None, NOW, [])

    assert (d.action, d.resume_at) == ("idle", NOW + timedelta(hours=1))


# ---------------------------------------------------------------- Ausbaustufe 3
def _single(name, cats, end=None, campaign="c-" , minutes=30):
    """Einmalige Belohnung ohne Lane-Auswahl (30 min, 1 Tag)."""
    l = quest.parse_campaigns(_inventory([_group(name, "", repeat=1, required=minutes)]),
                              now=NOW)[0]
    l.lane, l.track, l.categories = "", "", set(cats)
    l.campaign_id = campaign + name
    if end is not None:
        l.campaign_end = end
    return l


def test_fresh_first_prefers_multi_day_rewards_unless_a_deadline_is_near():
    multi = _balls()[0]
    multi.campaign_end = NOW + timedelta(days=40)
    once = _single("Xeno", {"1"}, end=NOW + timedelta(days=10))
    # ohne die Regel gewinnt die frühere Frist
    assert quest.plan([multi, once], None, NOW, []).lane is once
    assert quest.plan([multi, once], None, NOW, [], fresh_first=True).lane is multi
    once.campaign_end = NOW + timedelta(hours=20)
    assert quest.plan([multi, once], None, NOW, [], fresh_first=True).lane is once
    # Reihenfolge von Hand schlägt beides
    once.campaign_end = NOW + timedelta(days=10)
    assert quest.plan([multi, once], None, NOW, [], order=[once.campaign_id],
                      fresh_first=True).lane is once


def test_bundle_score_counts_other_campaigns_once_and_ignores_twins():
    a, b, c = _balls()
    for l in (a, b, c):
        l.categories = {"509658", "7"}
    poke = _single("Poke", {"509658"})
    game = _single("Rune", {"7", "8"})
    lanes = [a, b, c, poke, game]
    assert quest.bundle_score("509658", a, lanes) == 1      # nur der Poké Ball
    assert quest.bundle_score("7", a, lanes) == 1
    assert quest.bundle_score("509658", poke, lanes) == 1   # drei Zwillinge zählen einfach
    assert quest.rank_categories(game, lanes)[0] == "7"


def test_pick_channel_takes_the_best_scoring_live_channel():
    live = {"a": ("1", True), "b": ("1", True), "c": ("2", True)}
    assert quest.pick_channel(["a", "b", "c"], live, {"1"}, None) == "a"
    assert quest.pick_channel(["a", "b", "c"], live, {"1"}, None,
                              score=lambda l: 1 if l == "b" else 0) == "b"
    assert quest.pick_channel(["a", "b"], live, {"1"}, None, exclude={"b"},
                              score=lambda l: 1 if l == "b" else 0) == "a"


def test_track_lines_orders_started_then_shorter_and_respects_manual_priority():
    lanes = _lanes(_group("Prinplup", "l-pip", grants=1), _group("Empoleon", "l-pip"),
                   _group("Golduck", "l-duck"), _group("Slowbro", "l-slow"))
    lines = quest.track_lines(lanes, [])
    assert [e["lane"] for e in lines] == ["l-pip", "l-duck", "l-slow"]
    assert lines[0]["days_left"] == 5 and lines[1]["days_left"] == 3
    assert lines[0]["names"] == ["Prinplup", "Empoleon"] and not lines[0]["manual"]
    lines = quest.track_lines(lanes, ["slowbro"])
    assert lines[0]["lane"] == "l-slow" and lines[0]["manual"]


def test_sub_advice_groups_categories_serving_the_same_rewards():
    def g(name, subs, cmap, state="sub"):
        return {"kind": "sub", "state": state, "name": name, "name_de": name, "subs": subs,
                "category_map": cmap, "thumbnail": "", "channel_bound": False}
    views = [
        {"name": "Fallout Pets", "end": None, "groups": [g("Pets", 1, {"5": "Fallout 76"})]},
        {"name": "Fallout Dog", "end": None, "groups": [g("Dog", 1, {"5": "Fallout 76"})]},
        {"name": "SoT", "end": None, "groups": [g("Gift", 2, {"9": "Sea of Thieves"}),
                                                g("Gift", 3, {"9": "Sea of Thieves"})]},
        {"name": "Fertig", "end": None, "groups": [g("X", 1, {"5": "Fallout 76"}, "done")]},
    ]
    adv = quest.sub_advice(views)
    assert adv[0]["categories"] == ["Fallout 76"] and adv[0]["count"] == 2
    assert adv[1]["count"] == 1 and adv[1]["subs"] == 2   # günstigste Variante


def test_parse_campaigns_seeds_unlisted_lines_of_a_started_campaign():
    # Inventar führt nur die gewählte Linie (Pliprin); Entoron derselben Kampagne
    # muss aus der Liste kommen, sonst wählt das Modul die Linie nie.
    inv = _inventory([_group("Prinplup", "l-pip", grants=1)])
    listed = _listed("camp-1", "Pokemon Evolutions",
                     [_group("Prinplup", "l-pip"), _group("Golduck", "l-duck")])
    lanes = quest.parse_campaigns(inv, now=NOW, seeds=[listed])
    by = {l.name: l for l in lanes}
    assert by["Prinplup"].seed is False and by["Prinplup"].grants == 1
    assert by["Golduck"].seed is True and by["Golduck"].lane == "l-duck"


# ---------------------------------------------------------------- Linie nebenbei mitzählen
def _ride_lanes(now=NOW):
    """Pliprin (gewählt) ist für heute voll, Entoron und Relaxo sind frei."""
    lanes = _lanes(_group("Prinplup", "lane-p", minutes=20, grants=1, window=_window(now - timedelta(hours=1))),
                   _group("Golduck", "lane-g"), _group("Snorlax", "lane-s", minutes=5, grants=1,
                                                       window=_window(now - timedelta(minutes=30))))
    return lanes, {"pokemon#track-1": "lane-p"}


def test_ride_along_picks_the_most_advanced_free_line_when_the_selected_one_is_full():
    lanes, selected = _ride_lanes()

    line = quest.line_to_ride_along(lanes, selected, "509658", NOW, [])

    assert line.name == "Snorlax"          # schon begonnen (Tag 2, 5 min) vor der neuen Linie


def test_ride_along_keeps_the_selection_while_the_selected_line_still_counts():
    lanes, _ = _ride_lanes()

    assert quest.line_to_ride_along(lanes, {"pokemon#track-1": "lane-s"}, "509658", NOW, []) is None


def test_ride_along_ignores_lines_that_cannot_count_in_this_channel_right_now():
    lanes, selected = _ride_lanes()
    golduck, snorlax = lanes[1], lanes[2]
    snorlax.locked = True                              # Vorstufe fehlt
    assert quest.line_to_ride_along(lanes, selected, "999", NOW, []) is None          # andere Kategorie
    golduck.checked = False                            # echter Stand noch unbekannt
    assert quest.line_to_ride_along(lanes, selected, "509658", NOW, []) is None
    golduck.checked = True
    blocked = {"lane-g": NOW + timedelta(minutes=30)}  # Wechsel wurde gerade abgelehnt
    assert quest.line_to_ride_along(lanes, selected, "509658", NOW, [], blocked) is None
    assert quest.line_to_ride_along(lanes, selected, "509658", NOW, []).name == "Golduck"


def test_ride_along_respects_the_manual_line_order():
    lanes, selected = _ride_lanes()

    assert quest.line_to_ride_along(lanes, selected, "509658", NOW, ["entoron"]).name == "Golduck"
