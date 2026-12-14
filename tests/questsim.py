# -*- coding: utf-8 -*-
"""Ablauf-Simulation für den Quest-Manager: nachgestelltes Twitch + gefälschte Uhr.

Ersetzt wird nur die Außenwelt: die GQL-Antworten (`redeem._gql`), der HTTP-Player
(`requests.Session`: Usher-Manifest, Playlist, Segmente, Player-Events), die Uhr
und der Token-Cookie. Manager, Parser, Planer und Datenbank laufen echt.

Zählregeln des nachgestellten Twitch (gemessen am 04.11. und 12./13.12.2026,
siehe STAND.md):
  - Minuten zählen nur über Player-Minuten auf einem Kanal, dessen Kategorie zur
    Gruppe gehört und der Drops aktiviert hat.
  - Mehrtages-Gruppen: rollierendes 24-h-Fenster je Gruppe; ist der Tag voll, gibt
    es grant+1 und der Zähler bleibt bis zum Fensterende stehen.
  - Linien eines Tracks: nur die gewählte Lane zählt. Twitch nimmt die Auswahl auch
    für eine gesperrte Linie an und behält den Stand der anderen (13.12.).
  - Gleiche Belohnungen einer Kampagne (drei Great Balls): die nächste zählt erst,
    wenn die laufende ganz fertig ist.
  - Gesperrte Gruppen (Vorstufe fehlt) haben im Kanal-Fortschritt `self: null` und
    fehlen im Inventar. Die Kampagnenliste zeigt für alles einen Platzhalter.
"""
import base64
import json
import random
import types
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

JC = "509658"
USER_ID = "100000001"
LOCAL_OFFSET = timedelta(hours=1)      # Berlin im Winter
GAME_NAMES = {JC: "Just Chatting"}


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def _game(game_id):
    return {"id": game_id, "name": GAME_NAMES.get(game_id, f"Spiel {game_id}"),
            "displayName": GAME_NAMES.get(game_id, f"Spiel {game_id}")}


@dataclass
class Group:
    id: str
    name: str
    minutes: int = 20            # Pflichtminuten (bei Sub-Gruppen 0)
    days: int = 3
    categories: tuple = (JC,)
    track: str = ""
    lane: str = ""
    needs: str = ""              # Abzeichen (setID), das schon im Besitz sein muss
    badge: str = ""              # Abzeichen, das die Gruppe bringt
    pool: tuple = ()             # Truhe: das erste noch fehlende Abzeichen wird vergeben
    subs: int = 0                # Sub-Gruppe: so viele Subs verlangt sie
    counts: bool = True          # False: Twitch zählt hier nie (Stillstand nachstellen)
    hidden: bool = False         # Twitch bietet die Gruppe dem Account nicht an (fehlt überall)
    # Stand des Accounts
    watched: int = 0
    grants: int = 0
    cur_subs: int = 0
    window: "tuple | None" = None
    claimed: bool = False


@dataclass
class Campaign:
    id: str
    name: str
    groups: list
    end: datetime
    game: str = ""
    started: bool = False        # steht im Inventar


@dataclass
class Channel:
    login: str
    game: str = JC
    live: bool = True
    viewers: int = 1000
    lang: str = "DE"
    drops: bool = True           # „Drops aktiviert": führt alle Kampagnen seiner Kategorie
    only: tuple = ()             # führt genau diese Kampagnen (auch ohne aktivierte Drops)

    @property
    def id(self):
        return "id-" + self.login


class Clock:
    def __init__(self, start: datetime):
        self.now = start
        self.mono = 5_000_000.0   # wie eine Maschine, die schon lange läuft

    def advance(self, seconds: float):
        self.now += timedelta(seconds=seconds)
        self.mono += seconds

    def local(self) -> datetime:
        return (self.now + LOCAL_OFFSET).replace(tzinfo=None)


class FakeTwitch:
    def __init__(self, clock, campaigns, channels, owned=(), selection=None,
                 inventory="unlocked", sub_counts="all"):
        self.clock = clock
        self.campaigns = list(campaigns)
        self.channels = {c.login: c for c in channels}
        self.owned = list(owned)
        self.selection = dict(selection or {})
        # "unlocked": das Inventar führt jede freigeschaltete Gruppe begonnener
        # Kampagnen; "selected_only": von Linien nur die gerade gewählte.
        self.inventory = inventory
        # "all": ein Sub zählt für jede passende Kampagne; "first": nur für die erste.
        self.sub_counts = sub_counts
        self.selections = []       # vom Modul gesetzte Lanes, in Reihenfolge
        self.minute_log = []       # (Zeit, Kanal) je gemeldeter Player-Minute
        self.ops = []              # (Zeit, GQL-Operation)
        self.progress_asked = []   # (Zeit, Kanal) je Abfrage des Kanal-Fortschritts
        self.wire = []             # (Zeit, GQL-Operation oder URL): alles, was ankam, in Reihenfolge

    # -------------------------------------------------------------- Zugriff
    def group(self, group_id) -> Group:
        return next(g for c in self.campaigns for g in c.groups if g.id == group_id)

    def unlocked(self, g: Group) -> bool:
        return not g.needs or g.needs in self.owned

    def minutes_on(self, login, since=None, until=None) -> int:
        return sum(1 for t, ch in self.minute_log
                   if ch == login and (since is None or t >= since)
                   and (until is None or t < until))

    def minutes_between(self, since, until) -> int:
        return sum(1 for t, _ in self.minute_log if since <= t < until)

    def contacts(self, since, until) -> list:
        """Jede Anfrage, die in dem Zeitraum bei Twitch ankam (GQL und Player)."""
        return [what for t, what in self.wire if since <= t < until]

    # -------------------------------------------------------------- JSON-Formen
    def _self(self, g: Group, real: bool):
        if not real:        # Kampagnenliste: Platzhalter, sagt nichts über den Stand
            return {"status": "IN_PROGRESS", "currentMinutesWatched": None, "currentSubs": None,
                    "grantCount": 0, "nextEligibleAt": None, "currentWindow": None,
                    "hasPreconditionsMet": True, "earnedReward": None}
        if not self.unlocked(g):
            return None
        win = ({"startedAt": _iso(g.window[0]), "expiresAt": _iso(g.window[1])}
               if g.window else None)
        # Fertige Sub-Stufen stehen bei Twitch als CLAIMABLE, offene Zähler als null.
        done = "CLAIMABLE" if g.subs else "CLAIMED"
        return {"status": done if g.claimed else "IN_PROGRESS",
                "currentMinutesWatched": g.watched, "currentSubs": g.cur_subs or None,
                "grantCount": g.grants, "nextEligibleAt": None, "currentWindow": win,
                "hasPreconditionsMet": True,
                "earnedReward": ({"id": "rew-" + g.id, "name": g.name, "thumbnailURL": ""}
                                 if g.claimed else None)}

    def _rewards(self, g: Group):
        def badge(s):
            return {"badge": {"id": "b-" + s, "setID": s}}
        if g.pool:
            return [{"id": "rew-" + g.id, "name": g.name, "thumbnailURL": "",
                     "distributionType": "POOL", "dropDetail": None,
                     "pool": {"id": "pool-" + g.id, "rewards": [
                         {"id": "pr-" + s, "name": s.capitalize(), "thumbnailURL": "",
                          "dropDetail": badge(s)} for s in g.pool]}}]
        return [{"id": "rew-" + g.id, "name": g.name, "thumbnailURL": "",
                 "distributionType": "BADGE" if g.badge else "EMOTE",
                 "dropDetail": badge(g.badge) if g.badge else None, "pool": None}]

    def _group(self, g: Group, real: bool):
        return {
            "id": g.id, "name": g.name, "track": g.track or None, "lane": g.lane or None,
            "progressCriteria": {
                "requirementType": "SUB" if g.subs else "WATCH",
                "requirements": {"minutesWatched": g.minutes or None, "subs": g.subs or None},
                "isRepeatable": g.days > 1, "isAutoProgressable": not g.track,
                "repeatableConfig": ({"repeatableTimes": g.days, "resetIntervalSeconds": 86400,
                                      "shouldCompleteAllRepeatsToEarn": True}
                                     if g.days > 1 else None),
                "categories": [{"id": c, "displayName": _game(c)["displayName"]}
                               for c in g.categories],
                "channels": None},
            "self": self._self(g, real), "rewards": self._rewards(g),
        }

    def _campaign(self, c: Campaign, groups, real=True, with_game=False):
        d = {"id": c.id, "status": "ACTIVE", "name": c.name, "brandName": "",
             "description": "", "detailsURL": "", "imageURL": "",
             "startAt": "2026-12-01T00:00:00Z", "endAt": _iso(c.end),
             "rewardGroups": [self._group(g, real) for g in groups]}
        if with_game:
            d["game"] = _game(c.game) if c.game else None
        return d

    def _inventory(self):
        out = []
        for c in self.campaigns:
            if not c.started:
                continue
            groups = [g for g in c.groups if self.unlocked(g) and not g.hidden]
            if self.inventory == "selected_only":
                groups = [g for g in groups
                          if not g.lane or self.selection.get(g.track) == g.lane]
            if groups:
                out.append(self._campaign(c, groups))
        return {"currentUser": {"id": USER_ID, "inventory": {
            "viewerRewardDropCampaignsInProgress": out}}}

    def _channel_progress(self, channel_id):
        ch = next((c for c in self.channels.values() if c.id == channel_id), None)
        self.progress_asked.append((self.clock.now, ch.login if ch else channel_id))
        if ch is None:
            return {"channelDropCampaignsProgress": []}
        out = []
        for c in self._carried(ch):
            groups = [g for g in c.groups if ch.game in g.categories and not g.hidden]
            if groups:
                out.append(self._campaign(c, groups))
        return {"channelDropCampaignsProgress": out}

    def _carried(self, ch: Channel) -> list:
        if not ch.live:
            return []
        if ch.only:
            return [c for c in self.campaigns if c.id in ch.only]
        return list(self.campaigns) if ch.drops else []

    def _stream_info(self, login):
        ch = self.channels.get(login)
        if ch is None:
            return {"user": None}
        game = _game(ch.game)
        return {"user": {
            "id": ch.id, "broadcastSettings": {"id": ch.id, "title": "", "game": game},
            "stream": ({"id": "b-" + ch.login, "viewersCount": ch.viewers, "game": game}
                       if ch.live else None)}}

    def _directory(self, v):
        cat, langs, filters = v["id"], v.get("langs"), v.get("filters") or []
        chans = [c for c in self.channels.values()
                 if c.live and c.game == cat and (not langs or c.lang in langs)
                 and ("DROPS_ENABLED" not in filters or c.drops)]
        chans.sort(key=lambda c: -c.viewers)
        return {"game": {"id": cat, "displayName": _game(cat)["displayName"], "streams": {
            "edges": [{"node": {"id": "b-" + c.login, "viewersCount": c.viewers,
                                "language": c.lang,
                                "broadcaster": {"id": c.id, "login": c.login,
                                                "displayName": c.login},
                                "game": _game(cat)}} for c in chans]}}}

    def _set_track(self, inp):
        lanes = {g.lane for c in self.campaigns for g in c.groups if g.track == inp["track"]}
        if inp["lane"] not in lanes:
            return {"setTrackSelection": {"error": "INVALID_SELECTION"}}
        self.selection[inp["track"]] = inp["lane"]
        self.selections.append(inp["lane"])
        return {"setTrackSelection": {"error": None}}

    # -------------------------------------------------------------- GQL
    def gql(self, op, query, variables):
        assert op in query, f"Operation {op} passt nicht zum Query-Text"
        self.ops.append((self.clock.now, op))
        self.wire.append((self.clock.now, op))
        v = variables or {}
        if op == "ViewerRewardDropInventory":
            return self._inventory()
        if op == "DropChannelCampaignsProgress":
            return self._channel_progress(v["channelID"])
        if op == "NewAllCampaignsPage":
            return {"dropsCampaigns": [self._campaign(c, c.groups, real=False, with_game=True)
                                       for c in self.campaigns]}
        if op == "ProgressionTrackSelections":
            return {"trackSelections": [{"id": "sel-" + t, "track": t, "lane": self.selection[t]}
                                        for t in v["tracks"] if t in self.selection]}
        if op == "SetProgressionTrackSelection":
            return self._set_track(v["input"])
        if op == "PokemonOwnedBadges":
            return {"currentUser": {"id": USER_ID, "selectedBadge": None, "availableBadges": [
                {"id": "b-" + s, "setID": s, "version": "1", "title": s.capitalize(),
                 "imageURL": ""} for s in self.owned]}}
        if op == "VideoPlayerStreamInfoOverlayChannel":
            return self._stream_info(v["channel"])
        if op == "QuestDirectory":
            return self._directory(v)
        if op == "PlaybackAccessToken":
            return {"streamPlaybackAccessToken": {"value": "v", "signature": "s"}}
        if op == "LegendaryEmoteSeason":
            return {"legendaryEmoteSeason": None}
        if op == "CheckoutWatchStreaks":
            return {"batchGetWatchStreaks": []}
        raise AssertionError(f"GQL-Operation {op} kennt das nachgestellte Twitch nicht")

    # -------------------------------------------------------------- Zählen
    def _counting(self, c: Campaign, game: str) -> list:
        """Gruppen der Kampagne, die auf einem Kanal dieser Kategorie gerade zählen."""
        out, same = [], {}
        for g in c.groups:
            if (g.subs or g.claimed or g.hidden or not g.counts
                    or game not in g.categories or not self.unlocked(g)):
                continue
            if g.lane:
                if self.selection.get(g.track) == g.lane:
                    out.append(g)
                continue
            same.setdefault((g.name, g.minutes), []).append(g)
        for twins in same.values():
            started = [g for g in twins if g.watched or g.grants]
            out.append((started or twins)[0])
        return out

    def _claim(self, g: Group):
        g.claimed = True
        new = g.badge or next((s for s in g.pool if s not in self.owned), "")
        if new and new not in self.owned:
            self.owned.append(new)

    def minute(self, login):
        ch = self.channels[login]
        now = self.clock.now
        self.minute_log.append((now, login))
        for c in self._carried(ch):
            for g in self._counting(c, ch.game):
                if g.window and now >= g.window[1]:
                    g.window, g.watched = None, 0          # neues Tagesfenster
                if g.days > 1:
                    if g.watched >= g.minutes:
                        continue                           # Tag schon voll
                    if g.window is None:
                        g.window = (now, now + timedelta(days=1))
                g.watched += 1
                c.started = True
                if g.watched >= g.minutes:
                    if g.days > 1:
                        g.grants += 1
                    if g.days <= 1 or g.grants >= g.days:
                        self._claim(g)

    def subscribe(self, game: str):
        """Der Nutzer schließt einen Sub in einem Kanal dieser Kategorie ab."""
        hit = False
        for c in self.campaigns:
            groups = [g for g in c.groups if g.subs and game in g.categories and not g.claimed]
            if not groups or (hit and self.sub_counts == "first"):
                continue
            hit = True
            c.started = True
            for g in groups:
                g.cur_subs += 1
                if g.cur_subs >= g.subs:
                    self._claim(g)

    def player_event(self, payload: dict):
        props = payload["properties"]
        if (payload["event"] == "minute-watched" and props.get("user_id") == USER_ID
                and props.get("video_session_id")):
            self.minute(props["channel"])


class _Resp:
    def __init__(self, status, text="", content=b""):
        self.status_code, self.text, self.content = status, text, content


class FakeHttp:
    """requests.Session-Ersatz für die Player-Sitzung."""

    def __init__(self, twitch: FakeTwitch):
        self.twitch = twitch
        self.n = 0

    def get(self, url, params=None, headers=None, proxies=None, timeout=None):
        self.twitch.wire.append((self.twitch.clock.now, url))
        if "usher.ttvnw.net" in url:
            login = url.rsplit("/", 1)[1][:-len(".m3u8")]
            ch = self.twitch.channels.get(login)
            if ch is None or not ch.live:
                return _Resp(404)
            track = base64.b64encode(f"https://track.fake/{login}".encode()).decode()
            return _Resp(200, text="\n".join([
                "#EXTM3U",
                f'#EXT-X-TWITCH-INFO:NODE="n1",MANIFEST-NODE-TYPE="weaver",MANIFEST-NODE="m1",'
                f'CLUSTER="fra05",MANIFEST-CLUSTER="fra05",SERVING-ID="serve-{login}",'
                f'VIDEO-SESSION-ID="vs-{login}",BROADCAST-ID="b-{login}",ORIGIN="fra",'
                f'TRANSCODEMODE="cbr_v1",TRANSCODESTACK="2023",C="{track}"',
                '#EXT-X-MEDIA:TYPE=VIDEO,GROUP-ID="chunked",NAME="1080p60"',
                "#EXT-X-STREAM-INF:BANDWIDTH=6000000",
                f"https://video.fake/{login}/chunked.m3u8",
                '#EXT-X-MEDIA:TYPE=VIDEO,GROUP-ID="160p30",NAME="160p"',
                "#EXT-X-STREAM-INF:BANDWIDTH=230000",
                f"https://video.fake/{login}/160p30.m3u8"]))
        if "/seg/" in url:
            return _Resp(200, content=b"\0" * 2048)
        self.n += 1
        return _Resp(200, text=f"#EXTM3U\nhttps://video.fake/seg/{self.n}.ts\n")

    def post(self, url, data=None, headers=None, proxies=None, timeout=None):
        self.twitch.wire.append((self.twitch.clock.now, url))
        self.twitch.player_event(json.loads(base64.b64decode(data["data"])))
        return _Resp(204)


class Sim:
    """Spielt den echten Manager Tick für Tick gegen das nachgestellte Twitch."""

    MAX_FREE_SECONDS = 480 + 60      # Auslaufen einer fertigen Sitzung: höchstens 8 min

    def __init__(self, monkeypatch, twitch: FakeTwitch, settings=None):
        from sqlmodel import Session, SQLModel
        from backend import quest, quest_manager as qm, redeem
        from backend.db import engine
        from backend.models import Account

        self.twitch, self.clock, self.qm, self.quest = twitch, twitch.clock, qm, quest
        self.lines = []            # (Zeit, Text, ist Ereignis)
        self._free_since = None
        SQLModel.metadata.drop_all(engine)
        SQLModel.metadata.create_all(engine)
        base = {quest.ENABLED_KEY: "1", quest.QUIET_KEY: "", quest.DAILY_LIMIT_KEY: "0",
                quest.POOL_KEY: ",".join(twitch.channels)}
        with Session(engine) as s:
            s.add(Account(username=quest.DEFAULT_ACCOUNT))
            for k, v in {**base, **(settings or {})}.items():
                quest.set_setting(s, k, v)
            s.commit()
        clock = self.clock
        monkeypatch.setattr(qm, "_now", lambda: clock.now)
        monkeypatch.setattr(qm, "_local_now", clock.local)
        monkeypatch.setattr(qm, "time", types.SimpleNamespace(
            monotonic=lambda: clock.mono, sleep=lambda s: None))
        monkeypatch.setattr(qm.requests, "Session", lambda: FakeHttp(twitch))
        monkeypatch.setattr(redeem, "account_auth_token", lambda username: "token")
        monkeypatch.setattr(
            redeem, "_gql",
            lambda token, proxies, op, query, variables, timeout=15, extra_headers=None:
            twitch.gql(op, query, variables))
        random.seed(20261213)
        self.m = self._manager()

    def _manager(self):
        m = self.qm.QuestManager()
        real_log = m._log

        def log(msg, event=False):
            self.lines.append((self.clock.now, msg, event))
            real_log(msg, event)
        m._log = log
        return m

    def setting(self, key: str, value: str):
        """Eine Einstellung in der Datenbank ändern (ohne den Manager anzustoßen)."""
        from sqlmodel import Session
        from backend.db import engine
        with Session(engine) as s:
            self.quest.set_setting(s, key, value)
            s.commit()

    def outage(self, monkeypatch):
        """Twitch fällt aus: jede GQL-Anfrage kommt an und scheitert. Gibt eine
        Funktion zurück, die den Ausfall beendet."""
        twitch, real = self.twitch, self.twitch.gql

        def down(op, query, variables):
            twitch.wire.append((twitch.clock.now, op))
            raise RuntimeError("network error")
        monkeypatch.setattr(twitch, "gql", down)
        return lambda: monkeypatch.setattr(twitch, "gql", real)

    def restart(self):
        """Neuer Manager auf derselben Datenbank (Container-Neustart oder Neuladen)."""
        self.m = self._manager()
        self._free_since = None

    def run(self, minutes=0, hours=0, days=0, until=None, coarse=False, check=True):
        """Ticks wie die echte Schleife: alle 5 s beim Schauen, alle 30 s im Leerlauf.
        coarse=True (für Läufe über Tage) springt in Wartezeiten des Planers in
        5-Minuten-Schritten bis genau zu dem Zeitpunkt, an dem er weitermachen will.
        check=False für Läufe, in denen Twitch absichtlich ausfällt (sonst gilt jeder
        abgestürzte Tick als Fehler des Tests)."""
        end = until or self.clock.now + timedelta(minutes=minutes, hours=hours, days=days)
        while self.clock.now < end:
            self.m._cycle()
            if check:
                self._check()
            self.clock.advance(self._step(coarse))

    def _step(self, coarse: bool) -> float:
        if self.m.watch:
            return 5
        d = self.m.decision
        if not coarse or d is None or d.action == "watch":
            return 30
        wait = (d.resume_at - self.clock.now).total_seconds() if d.resume_at else 300
        return max(30, min(300, wait))

    def _check(self):
        broken = [msg for _, msg, _ in self.lines if msg.startswith("Fehler:")]
        assert not broken, f"Tick ist abgestürzt: {broken[-1]}\n{self.text()}"
        w = self.m.watch
        if w and w.get("free"):
            self._free_since = self._free_since or self.clock.now
            hung = (self.clock.now - self._free_since).total_seconds()
            assert hung <= self.MAX_FREE_SECONDS, (
                f"fertige Sitzung auf {w['channel']} hängt seit {int(hung)} s\n{self.text()}")
        else:
            self._free_since = None

    # -------------------------------------------------------------- Auswertung
    def events(self) -> list:
        return [msg for _, msg, event in self.lines if event]

    def messages(self, needle: str) -> list:
        return [msg for _, msg, _ in self.lines if needle in msg]

    def text(self) -> str:
        return "\n".join(f"{(t + LOCAL_OFFSET).strftime('%d. %H:%M:%S')} {msg}"
                         for t, msg, _ in self.lines)

    def sessions(self) -> list:
        """[{channel, start, end, minutes, reason}] aus dem Protokoll des Moduls."""
        out, cur = [], None
        for t, msg, _ in self.lines:
            if msg.startswith("Schaue "):
                cur = {"channel": msg.split()[1], "start": t, "end": None, "minutes": None,
                       "reason": None}
                out.append(cur)
            elif msg.startswith("Watch beendet (") and cur is not None:
                cur["end"] = t
                cur["reason"] = msg[len("Watch beendet ("):msg.index(")")]
                cur["minutes"] = int(msg.rsplit(",", 1)[1].split()[0])
                cur = None
        return out

    def views(self) -> dict:
        """Die Antworten der Oberfläche; müssen in jedem Zustand serialisierbar sein."""
        out = {"status": self.m.status(), "campaigns": self.m.campaigns_view(),
               "collection": self.m.collection_view(), "subs": self.m.sub_advice()}
        json.dumps(out)
        return out
