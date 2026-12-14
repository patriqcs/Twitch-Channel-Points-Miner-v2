# -*- coding: utf-8 -*-
"""Badge-Quest-Manager: farmt Twitch Reward-Drops (Pokémon-Badges, GTA-VI-Ketten)
für EINEN Account (Default: der Hauptaccount), ohne dessen laufenden Miner anzufassen.
Kampagnen ohne Lane (GTA VI) laufen denselben Weg, nur ohne Lane-Wechsel.

Ablauf (Thread, Tick alle paar Sekunden, Aktionen zeitgesteuert):
  1. Fortschritt holen (`ViewerRewardDropInventory`) + gewählte Lane je Track.
  2. `quest.plan` entscheidet: weiterschauen / Lane wechseln / warten / fertig.
  3. Lane wechseln = `SetProgressionTrackSelection` (wie der Web-Client).
  4. Schauen = eigene Watch-Beacons für einen Live-Kanal aus dem Pool, dessen
     Kategorie zählt: PlaybackAccessToken -> usher m3u8 -> Segment-HEAD ->
     Spade `minute-watched`, ca. jede Minute (mit Jitter). Exakt der Pfad, den
     der Miner für seine Streams nimmt — Twitch sieht einen zweiten Player-Tab.
  5. Tagesziel voll -> nächste Lane (Rotation); kein Fortschritt -> Lane heute
     sperren (Fallback, falls Twitch nur die zuerst gewählte Lane zählt);
     alle Lanes voll -> Pause bis zum frühesten Fensterablauf.

Zustand ist in-memory (Fortschritt kommt bei jedem Refresh frisch von Twitch).
"""
import logging
import random
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import requests
from sqlmodel import Session, select

from backend import cover, quest, redeem
from backend.db import engine
from backend.models import Account, Event

logger = logging.getLogger("backend.quest")

GQL_URL = "https://gql.twitch.tv/gql"
REFRESH_WATCHING = 60.0      # s zwischen Fortschritts-Abfragen während des Schauens
REFRESH_IDLE = 300.0         # s im Leerlauf
BADGES_REFRESH = 1800.0      # s für die Badge-Sammlung
LIVE_CACHE = 120.0           # s Live-/Kategorie-Cache je Kanal
PLAYLIST_INTERVAL = 4.0      # s zwischen Playlist-/Segment-Abrufen (wie ein Player)
MINUTE_INTERVAL = 60.0       # s zwischen zwei minute-watched
BLOCK_FALLBACK_HOURS = 6.0   # Sperre, wenn kein Fensterende bekannt ist
DISCOVERY_INTERVAL = 6 * 3600.0  # s zwischen zwei Abfragen der Kampagnenliste
DISCOVERY_RETRY = 1800.0     # s bis zum nächsten Versuch nach einem Fehler
PROBE_INTERVAL = 6 * 3600.0  # s, bis der echte Stand einer Kategorie-Gruppe neu geprüft wird
PROBE_RETRY = 1800.0         # s nach einem Fehlversuch (kein Live-Kanal, GQL-Fehler)
PROBE_GAP = 20.0             # s Abstand zwischen zwei Routine-Prüfungen
PROBE_CHANNELS = 3           # so viele Kanäle je Runde fragen, bevor „kein Kanal führt sie" gilt
PROBE_PATIENCE = 4           # so viele erfolglose Runden im 30-min-Takt, danach alle 6 h
SUB_CHECK_GAP = 300.0        # s zwischen zwei Blicken auf dieselbe Kampagne nach einem Sub
SUB_CHECK_TRIES = 6          # Kanal-Antworten je Kampagne und Messung
SUB_CHECK_MISSES = 12        # so oft darf die Suche nach einem Kanal leer ausgehen
JUST_CHATTING = "509658"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _local_now() -> datetime:
    """Ortszeit des Containers (Ruhezeit, Tageslimit, Tageswechsel)."""
    return datetime.now()


class QuestManager(threading.Thread):
    def __init__(self, tick: float = 5.0):
        super().__init__(name="quest-manager", daemon=True)
        self.tick = tick
        # Nicht `_stop` nennen: so heißt eine interne Methode von threading.Thread,
        # und join()/is_alive() scheitern, wenn ein Event sie verdeckt.
        self._halt = threading.Event()
        self._lock = threading.RLock()
        self._wake = threading.Event()   # UI-Aktion -> sofort neu planen

        # Twitch-Zustand
        self.lanes: list = []
        self.selected: dict = {}        # track -> lane
        self.badges: list = []          # [{setID,title,imageURL}]
        self.user_id: str = ""
        self.last_refresh = 0.0
        self.last_badges = 0.0
        self.last_error: str = ""
        # Planung
        self.decision: "quest.Decision | None" = None
        self.blocked: dict = {}         # lane -> datetime (bis wann gesperrt)
        self.resume_at: "datetime | None" = None
        # Watch-Sitzung
        self.watch: "dict | None" = None  # {lane, channel, channel_id, ..., started_at, ...}
        self._player: "dict | None" = None  # laufende Player-Session (Manifest, Session, Zähler)
        self._live_cache: dict = {}     # login -> (ts, info)
        self._device_id: str = ""
        self._bad_channels: dict = {}   # login -> datetime: hat zuletzt nicht gezählt
        self._lane_stalls: dict = {}    # lane -> Anzahl Stalls heute
        self._ref_channel_id: str = ""  # zuletzt geschauter Kanal (für Kanal-Fortschritt)
        # Kampagnenliste (alle laufenden, auch nicht begonnene)
        self.discovered: list = []      # quest.parse_discovery()
        self.next_discovery = 0.0       # monotonic
        self._inventory_ids: set = set()
        # Echter Stand je Reward-Gruppe aus dem Kanal-Fortschritt (die Liste lügt
        # bei Vorbedingungen): group_id -> {"locked", "self"}.
        self._avail: dict = {}
        self._probe_due: dict = {}      # frozenset(Kategorie-IDs) -> monotonic
        self._probe_round: dict = {}    # frozenset(Kategorie-IDs) -> {"asked", "n", "rounds"}
        self._probe_first = None        # diese Kategorie-Gruppe als Nächstes prüfen
        self._last_probe = 0.0
        self._owned_sets: "set | None" = None
        self.emotes: "dict | None" = None   # quest.parse_legendary()
        self._next_open = 0.0           # monotonic: frühestens dann wieder Kisten öffnen
        self.selected_badge: str = ""   # setID des im Chat getragenen Abzeichens
        self.streaks: list = []         # quest.parse_streaks()
        self._rescue_tried: dict = {}   # channel_id -> monotonic (Rettungsversuch)
        self._usage: "dict | None" = None   # {"date", "minutes"}: Schauminuten heute
        self.pause: "dict | None" = None    # {"until", "reason", "quiet"}: Ruhezeit/Tageslimit
        self._poked = False             # Klick im Tab: die nächste Runde fragt auch in der Ruhezeit ab
        self._refreshed_at: "datetime | None" = None    # letzter gelesener Stand (Inventar)
        self._links: dict = {}          # Spiel-Schlüssel -> {"connected", "ts"}
        self._want_links_until = 0.0    # monotonic: solange Verknüpfungen nachladen
        self._claim_tried: dict = {}    # group_id -> monotonic
        self._forecast: tuple = (0.0, {})
        self._cfg: dict = {}
        self.log: deque = deque(maxlen=60)
        self._last_nochannel_log = 0.0
        self._last_dir_lookup = 0.0
        self._account_id: "int | None" = None
        self._username: str = ""
        self._rest_until = 0.0          # monotonic: kurze Pause zwischen zwei Sitzungen
        self._ref_groups: set = set()   # Reward-Gruppen, die der geschaute Kanal führt
        self._precheck_miss: dict = {}  # lane.key -> abgelehnte Kanäle in Folge
        self._stall_blocks: dict = {}   # lane.key -> {"until", "name"}: wegen Stillstand pausiert
        self._state_loaded = False
        self._state_saved = ""
        self._log_loaded = False        # erst nach dem Lesen wird der Verlauf gesichert
        self._log_saved = ""
        self._error_since: "datetime | None" = None
        self._history: "dict | None" = None   # {"badges": {set: {...}}, "emotes": {...}}
        self._subs: "dict | None" = None      # Sub-Messung {"seen", "events"} (quest.sub_observe)
        self._subs_saved = ""
        self._sub_checks: dict = {}           # Kampagnen-ID -> Versuche der Nachprüfung

    # ------------------------------------------------------------ lifecycle
    def stop(self):
        self._halt.set()
        self._wake.set()

    def poke(self):
        """Nach Konfig-/UI-Änderung: die nächste Runde lädt den Stand neu, auch wenn
        er frisch ist. In der Ruhezeit ist das die einzige Runde, die bei Twitch
        anfragt: ein Klick im Tab gilt."""
        with self._lock:
            self._poked = True
        self._wake.set()

    def run(self):
        logger.info("Quest manager started.")
        while not self._halt.is_set():
            self._cycle()
            self._wake.wait(self.tick)
            self._wake.clear()
        self._stop_watch("Manager gestoppt")
        self._save_log()
        logger.info("Quest manager stopped.")

    def _cycle(self):
        """Eine Runde der Schleife: Tick, Fehler festhalten, Zustand sichern."""
        try:
            self._tick()
        except Exception as e:  # noqa: BLE001
            self.last_error = str(e)
            self._log(f"Fehler: {e}")
            logger.exception("quest tick failed")
        # In der Ruhezeit wird nichts wiederholt: ein Fehler (etwa aus einer Runde nach
        # einem Klick) bleibt lesbar, wächst aber nicht zum Alarm „Seit 180 min".
        if self.last_error and not (self.pause or {}).get("quiet"):
            self._error_since = self._error_since or _now()
        else:
            self._error_since = None
        self._save_state()
        self._save_log()

    # ------------------------------------------------------------ helpers
    def _log(self, msg: str, event: bool = False):
        # Mit Datum: der gespeicherte Verlauf reicht über mehrere Tage
        # (quest.log_view kürzt heutige Zeilen für die Anzeige auf die Uhrzeit).
        line = f"{_local_now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
        with self._lock:
            self.log.append(line)
        logger.info("[quest] %s", msg)
        if event and self._account_id is not None:
            try:
                with Session(engine) as s:
                    s.add(Event(account_id=self._account_id, type="quest",
                                message=msg[:500]))
                    s.commit()
            except Exception:  # noqa: BLE001
                logger.exception("quest event not recorded")

    # Der Verlauf im Tab übersteht Neustarts (montägliches Backup, Auto-Update,
    # Ausrollen): sonst ist morgens nicht mehr nachzulesen, was nachts lief.
    def _load_log(self):
        import json as _json
        try:
            with Session(engine) as s:
                raw = quest._get(s, quest.LOG_KEY, "") or "[]"
        except Exception:  # noqa: BLE001
            # Nicht gelesen heißt nicht leer: nichts überschreiben, nächste Runde wieder.
            logger.exception("quest log not loaded")
            return
        try:
            stored = _json.loads(raw)
        except ValueError:
            stored = []
        with self._lock:
            merged = quest.merge_log(stored, list(self.log))
            self.log.clear()
            self.log.extend(merged)
        self._log_saved = raw
        self._log_loaded = True

    def _save_log(self):
        if not self._log_loaded:
            return
        import json as _json
        try:
            with self._lock:
                dump = _json.dumps(list(self.log), ensure_ascii=False)
            if dump == self._log_saved:
                return
            with Session(engine) as s:
                quest.set_setting(s, quest.LOG_KEY, dump)
                s.commit()
            self._log_saved = dump
        except Exception:  # noqa: BLE001
            logger.exception("quest log not saved")

    # Sperren und Stillstände überstehen Neustarts (sonst probiert das Modul nach
    # jedem Deploy dieselben nicht zählenden Kanäle noch einmal durch).
    def _load_state(self):
        import json as _json
        self._state_loaded = True
        try:
            with Session(engine) as s:
                raw = _json.loads(quest._get(s, quest.STATE_KEY, "") or "{}")
        except Exception:  # noqa: BLE001
            logger.exception("quest state not loaded")
            return
        now = _now()

        def dts(d):
            out = {}
            for k, v in (d or {}).items():
                t = quest.from_iso(v)
                if t is not None and t > now:
                    out[k] = t
            return out
        self.blocked.update(dts(raw.get("blocked")))
        self._bad_channels.update(dts(raw.get("bad_channels")))
        for k, v in (raw.get("stall_blocks") or {}).items():
            t = quest.from_iso((v or {}).get("until"))
            if t is not None and t > now:
                self._stall_blocks[k] = {"until": t, "name": v.get("name") or ""}
        if raw.get("stalls_day") == _local_now().strftime("%Y-%m-%d"):
            self._lane_stalls.update({k: int(v) for k, v in (raw.get("stalls") or {}).items()})
        self._state_saved = self._state_dump()

    def _state_dump(self) -> str:
        import json as _json
        return _json.dumps({
            "blocked": {k: v.isoformat() for k, v in self.blocked.items()},
            "bad_channels": {k: v.isoformat() for k, v in self._bad_channels.items()},
            "stall_blocks": {k: {"until": v["until"].isoformat(), "name": v["name"]}
                             for k, v in self._stall_blocks.items()},
            "stalls": dict(self._lane_stalls),
            "stalls_day": _local_now().strftime("%Y-%m-%d"),
        }, sort_keys=True)

    def _save_state(self):
        if not self._state_loaded:
            return
        try:
            dump = self._state_dump()
            if dump == self._state_saved:
                return
            with Session(engine) as s:
                quest.set_setting(s, quest.STATE_KEY, dump)
                s.commit()
            self._state_saved = dump
        except Exception:  # noqa: BLE001
            logger.exception("quest state not saved")

    def _creds(self, username: str):
        with Session(engine) as s:
            acc = s.exec(select(Account).where(
                Account.username == username)).first()
            if acc is None:
                raise RuntimeError(f"Account {username} nicht gefunden")
            token, proxies = redeem.account_creds(s, acc)
            fp = redeem.account_fp(acc)
            ua_web = acc.ua_web or ""
            self._account_id = acc.id
            self._device_id = acc.device_id or ""
        return token, proxies, fp, ua_web

    def _gql(self, token, proxies, fp, op, query, variables=None):
        return redeem._gql(token, proxies, op, query, variables or {},
                           extra_headers=fp)

    # ------------------------------------------------------------ tick
    def _tick(self):
        with Session(engine) as s:
            cfg = quest.get_config(s)
        self._cfg = cfg
        if not self._state_loaded:
            self._load_state()
        if not self._log_loaded:
            self._load_log()
        with self._lock:
            poked, self._poked = self._poked, False
        if not cfg["enabled"]:
            if self.watch:
                self._stop_watch("Modul deaktiviert")
            self.decision = None
            self.pause = None
            return
        username = cfg["account"]
        self._username = username

        # --- Ruhezeit: nichts schauen und von selbst nichts bei Twitch abfragen. Der
        # Stand im Tab bleibt stehen, bis sie endet; nur ein Klick im Tab lädt ihn
        # einmal neu (geschaut wird auch dann nicht).
        until, why, quiet = self._pause_now(cfg)
        if quiet and not poked:
            self._hold(until, why, quiet)
            return
        if not quiet and (self.pause or {}).get("quiet"):
            # Die Ruhezeit ist vorbei: ihre Anzeige fällt weg, bevor die erste Runde
            # scheitern kann (sonst stünde „keine Abfragen" neben laufenden Versuchen).
            self.pause = None
            self.decision = None
        token, proxies, fp, ua_web = self._creds(username)
        now = _now()
        mono = time.monotonic()

        # --- Fortschritt auffrischen (Badges zuerst: _refresh braucht den Besitz)
        if mono - self.last_badges >= BADGES_REFRESH:
            self._refresh_badges(token, proxies, fp)
            self.last_badges = time.monotonic()
        interval = REFRESH_WATCHING if self.watch else REFRESH_IDLE
        if poked or mono - self.last_refresh >= interval:
            self._refresh(token, proxies, fp)
            self.last_refresh = time.monotonic()
        # Nach dem Inventar, damit begonnene Kampagnen nicht als neu gemeldet werden;
        # findet die Liste Neues, wird das Inventar gleich noch einmal geladen (in
        # derselben Runde: in der Ruhezeit gibt es nach einem Klick keine zweite).
        if mono >= self.next_discovery:
            self._discover(token, proxies, fp)
            if not self.last_refresh:
                self._refresh(token, proxies, fp)
                self.last_refresh = time.monotonic()
        self._probe(token, proxies, fp)
        self._probe_links(token, proxies, fp)
        self._sub_check(token, proxies, fp)

        # --- Tageslimit: nichts schauen, der Stand wird weiter gepflegt. (In der
        # Ruhezeit kommt die Runde nur nach einem Klick im Tab bis hierher.)
        until, why, quiet = self._pause_now(cfg)
        if until is not None:
            self._hold(until, why, quiet)
            return
        self.pause = None

        # --- ausgesetzten Watch-Streak retten (kurz reinschauen, solange der Kanal live ist)
        if self.watch and self.watch.get("kind") == "rescue":
            self._rescue_tick(token, proxies, fp, ua_web)
            return
        if cfg["streak_rescue"]:
            fresh = {k for k, v in self._rescue_tried.items() if mono - v < 6 * 3600}
            cand = quest.streak_to_rescue(self.streaks, fresh)
            if cand and self._start_rescue(token, proxies, fp, cand):
                return

        # --- laufende Sitzung bewerten
        if self.watch and not self.watch.get("free"):
            lane = self._lane_by_group(self.watch["group_id"])
            if lane is None:
                self._stop_watch("Reward-Gruppe verschwunden")
            else:
                seen = self.watch.setdefault("seen", {})
                twin = (None if lane.minutes > self.watch["last_minutes"]
                        else quest.counting_twin(lane, self.lanes, seen))
                for o in self.lanes:
                    if quest.twins(lane, o):
                        seen[o.group_id] = o.minutes
                if twin is not None and twin.enabled:
                    # Twitch zählt von mehreren gleichen Belohnungen nur eine zurzeit und
                    # sucht sie selbst aus -> der Sitzung die zählende zuordnen, statt
                    # Stillstand zu melden.
                    self._log(f"{quest.german_name(twin.name)}: Twitch zählt gerade ein anderes "
                              f"Exemplar ({twin.minutes}/{twin.required_minutes} min) – Sitzung umgehängt")
                    self.watch.update(lane=twin.lane, key=twin.key, group_id=twin.group_id,
                                      start_minutes=max(0, twin.minutes - 1),
                                      start_grants=twin.grants, last_minutes=twin.minutes,
                                      last_progress_at=now)
                    lane = twin
                if lane.minutes > self.watch["last_minutes"]:
                    self.watch["last_minutes"] = lane.minutes
                    self.watch["last_progress_at"] = now
                elif lane.minutes < self.watch["last_minutes"]:
                    # Neues Tagesfenster: Twitch hat den Zähler zurückgesetzt. Ohne das
                    # sähe eine Sitzung, die mit dem alten Stand (z. B. 60/60) gestartet
                    # ist, wie Stillstand aus.
                    self.watch["last_minutes"] = lane.minutes
                    self.watch["start_minutes"] = min(self.watch["start_minutes"], lane.minutes)
                    self.watch["last_progress_at"] = now
                outcome = quest.watch_outcome(
                    lane, self.watch["start_minutes"], self.watch["started_at"],
                    self.watch["last_progress_at"], now,
                    cfg["max_minutes"], cfg["stall_minutes"])
                # Twitch kann nach dem 20. Minuten-Tick sofort den Tag gutschreiben
                # (grantCount+1) und den Minutenzähler zurücksetzen -> ebenfalls fertig.
                if lane.grants > self.watch["start_grants"] or quest.lane_done(lane):
                    outcome = "day_done"
                if outcome == "day_done":
                    self._lane_stalls.pop(lane.key, None)
                    # Der Tag, der gerade voll wurde. Eintägige Belohnungen führen bei
                    # Twitch keinen Tageszähler (grantCount bleibt 0): dort Tag 1 von 1.
                    day = min(max(lane.grants, self.watch["start_grants"] + 1),
                              max(lane.repeat_times, 1))
                    self._log(f"{quest.german_name(lane.name)}: Tag {day}/{lane.repeat_times} voll "
                              f"({lane.minutes}/{lane.required_minutes} min)", event=True)
                    # Nicht auf die Minute abschalten: die Sitzung bleibt offen, bis der
                    # Planer sie einer anderen Belohnung zuordnet oder sie ausläuft.
                    self.watch["free"] = True
                    self._precheck_miss.pop(lane.key, None)
                    self.last_refresh = 0.0
                elif outcome in ("stalled", "capped"):
                    ch = self.watch["channel"]
                    n = self._lane_stalls.get(lane.key, 0) + 1
                    self._lane_stalls[lane.key] = n
                    # Erst den Kanal wechseln (vielleicht zählt nur dieser nicht),
                    # erst beim zweiten Fehlschlag die Lane für heute pausieren.
                    self._bad_channels[ch] = now + timedelta(hours=BLOCK_FALLBACK_HOURS)
                    if n < 2:
                        self._log(f"{quest.german_name(lane.name)}: kein Fortschritt auf {ch} ({outcome}, "
                                  f"{lane.minutes} min) -> anderer Kanal", event=True)
                        self._stop_watch(outcome)
                    else:
                        until = lane.window_end or (now + timedelta(hours=BLOCK_FALLBACK_HOURS))
                        self.blocked[lane.key] = until
                        self._stall_blocks[lane.key] = {"until": until,
                                                        "name": quest.german_name(lane.name)}
                        self._log(f"{quest.german_name(lane.name)}: kein Fortschritt auch auf {ch} ({outcome}, "
                                  f"{lane.minutes} min) -> Lane bis {until.astimezone().strftime('%d.%m. %H:%M')} pausiert",
                                  event=True)
                        self._stop_watch(outcome)

        # --- planen
        selected = self._selected_for(self.lanes)
        self._stall_blocks = {k: v for k, v in self._stall_blocks.items()
                              if v["until"] > now and k in self.blocked}
        d = quest.plan([l for l in self.lanes if l.enabled], selected, now,
                       cfg["priority"], self.blocked, cfg["order"], cfg["fresh_first"])
        self.decision = d
        self.resume_at = d.resume_at
        if d.action != "watch":
            self._wind_down(cfg, now, token, proxies, fp, ua_web, d.reason)
            return

        lane = d.lane
        if lane.seed and not lane.checked:
            # Noch nie begonnen und der echte Stand ist unbekannt: erst prüfen, ob
            # Twitch die Gruppe für den Account überhaupt führt (sonst 10 Minuten
            # umsonst geschaut und die Lane gewechselt).
            key = frozenset(lane.categories)
            if key not in self._probe_targets():
                self._avail[lane.group_id] = {"locked": False, "self": None}
                quest.apply_availability(self.lanes, self._avail)
            elif self._probe_due.get(key, 0.0) > time.monotonic():
                self.blocked[lane.key] = now + timedelta(minutes=10)
            else:
                self._probe_first = key
            self._wind_down(cfg, now, token, proxies, fp, ua_web, "Wechsel der Reward-Gruppe")
            return
        if d.switch:
            if not self._select_lane(token, proxies, fp, lane):
                return
        if self.watch and (self.watch["group_id"] != lane.group_id or self.watch.get("free")):
            if self._can_retarget(lane, cfg):
                # Dieselbe Sitzung zählt auch für die nächste Belohnung -> weiterschauen.
                self._retarget(lane, now)
            elif self._keep_free(cfg, now):
                self._player_tick(token, proxies, fp, ua_web)
                return
            else:
                self._stop_watch("Sitzung beendet" if self.watch.get("free")
                                 else "Wechsel der Reward-Gruppe")
        if not self.watch:
            if time.monotonic() < self._rest_until:
                return      # kurze Pause zwischen zwei Sitzungen
            self._start_watch(token, proxies, fp, lane, cfg)
        if self.watch:
            if lane.trackless and cfg.get("bundle"):
                self._ride_along(token, proxies, fp, now, cfg)
            self._player_tick(token, proxies, fp, ua_web)

    def _pause_now(self, cfg) -> tuple:
        """(bis wann, Grund, ist Ruhezeit), falls gerade nicht geschaut wird; sonst
        (None, "", False)."""
        local = _local_now()
        quiet = quest.parse_quiet(cfg["quiet"])
        until, why = quest.pause_until(local, quiet, cfg["daily_minutes"], self._used_today())
        return until, why, quest.quiet_until(local, quiet) is not None

    def _hold(self, until, why: str, quiet: bool):
        """Ruhezeit oder Tageslimit: laufende Sitzung beenden und die Pause anzeigen."""
        if self.watch:
            self._stop_watch(why)
        if quiet and not (self.pause or {}).get("quiet"):
            # Beginn der Ruhezeit: was vorher schiefging (kein Live-Kanal, Netzfehler),
            # wird jetzt nicht mehr versucht und soll nicht die Nacht über dastehen.
            self.last_error = ""
        resume = until.astimezone(timezone.utc)
        self.pause = {"until": resume.isoformat(), "reason": why, "quiet": quiet}
        self.decision = quest.Decision("idle", resume_at=resume, reason=why)
        self.resume_at = resume

    def _ride_along(self, token, proxies, fp, now, cfg):
        """Die Sitzung läuft für eine Belohnung ohne Lane-Auswahl (Great Ball). Twitch
        zählt daneben die gerade gewählte Linie mit. Ist die für heute voll, eine freie
        Linie wählen: so füllt sie ihren Tag im selben Kanal, statt danach eigene
        20 Minuten zu brauchen."""
        w = self.watch
        if not w or w.get("kind") == "rescue" or w.get("free"):
            return
        line = quest.line_to_ride_along(self.lanes, self.selected, w.get("game_id"), now,
                                        cfg["priority"], self.blocked)
        if line is not None and self._counts_here(line):
            self._select_lane(token, proxies, fp, line)

    # ------------------------------------------------------------ Sitzung weiterführen
    def _keep_free(self, cfg, now) -> bool:
        """Eine Sitzung, deren Tagesziel erreicht ist, läuft noch ein paar Minuten
        weiter (ein Mensch schaltet nicht nach exakt 20 Minuten ab)."""
        w = self.watch
        if not w or not w.get("free") or not cfg.get("humanize"):
            return False
        if "linger_until" not in w:
            w["linger_until"] = now + timedelta(seconds=random.randint(90, 480))
        return now < w["linger_until"]

    def _wind_down(self, cfg, now, token, proxies, fp, ua_web, reason: str):
        """Sitzung ohne neues Ziel: auslaufen lassen, solange sie darf, sonst beenden."""
        if not self.watch:
            return
        if self._keep_free(cfg, now):
            self._player_tick(token, proxies, fp, ua_web)
        else:
            self._stop_watch("Sitzung beendet" if self.watch.get("free") else reason)

    def _counts_here(self, lane) -> bool:
        """Führt der geschaute Kanal die Reward-Gruppe (oder einen Zwilling)?"""
        if not self._ref_groups:
            return quest.JUST_CHATTING in lane.categories
        if lane.group_id in self._ref_groups:
            return True
        return any(quest.twins(lane, o) and o.group_id in self._ref_groups for o in self.lanes)

    def _can_retarget(self, lane, cfg) -> bool:
        w = self.watch
        if not w or not cfg.get("bundle") or w.get("kind") == "rescue":
            return False
        if w["channel"] in self._bad_channels or str(w.get("game_id")) not in lane.categories:
            return False
        return self._counts_here(lane)

    def _retarget(self, lane, now):
        w = self.watch
        window_open = lane.window_end is not None and now < lane.window_end
        # Einmalige Belohnungen haben kein Tagesfenster: ihr Stand gilt immer.
        minutes0 = lane.minutes if (window_open or lane.repeat_times <= 1) else 0
        if w["group_id"] != lane.group_id:
            self._log(f"Bleibe auf {w['channel']} für {quest.german_name(lane.name)} "
                      f"— Tag {lane.grants + 1}/{lane.repeat_times}, "
                      f"{minutes0}/{lane.required_minutes} min", event=True)
        w.update(lane=lane.lane, key=lane.key, group_id=lane.group_id, lane_name=lane.name,
                 started_at=now, start_minutes=minutes0, start_grants=lane.grants,
                 last_minutes=minutes0, last_progress_at=now, seen={})
        w.pop("free", None)
        w.pop("linger_until", None)

    # ------------------------------------------------------------ Twitch state
    def _refresh(self, token, proxies, fp):
        data = self._gql(token, proxies, fp, "ViewerRewardDropInventory",
                         quest.GQL_INVENTORY)
        # Abschluss-Belohnungen (Golden Iguana) stehen nur im Kanal-Fortschritt,
        # nicht im Inventar -> vom zuletzt geschauten Kanal dazuholen.
        extra = None
        if self._ref_channel_id:
            try:
                cp = self._gql(token, proxies, fp, "DropChannelCampaignsProgress",
                               quest.GQL_CHANNEL_PROGRESS,
                               {"channelID": self._ref_channel_id})
                extra = cp.get("channelDropCampaignsProgress") or None
            except Exception as e:  # noqa: BLE001
                logger.debug("channel progress failed: %s", e)
        if extra:
            # Nicht jede begonnene Kampagne erscheint im Inventar (RuneScape zählte
            # am 12.12. Minuten, stand aber nie drin). Der Kanal-Fortschritt des
            # geschauten Kanals ist dann die einzige Quelle für den laufenden Stand.
            groups = quest.parse_availability(extra)
            self._avail.update(groups)
            self._ref_groups = set(groups)
        cfg = self._cfg
        inv = ((data.get("currentUser") or {}).get("inventory") or {})
        inventory_ids = {c.get("id") for c in
                         inv.get("viewerRewardDropCampaignsInProgress") or []}
        self._sub_observe(inv.get("viewerRewardDropCampaignsInProgress"), complete=True)
        self._sub_observe(extra, complete=False)
        # Freigegebene, aber noch nicht begonnene Kampagnen anstoßen. Begonnene zählen
        # mit: ihre nicht gewählten Linien führt das Inventar nicht, und ohne Auto-
        # Freigabe wären sie sonst nie in der Planung.
        seeds = [c["raw"] for c in self.discovered
                 if quest.campaign_state(c["id"], c["auto_key"], c["id"] in inventory_ids,
                                         cfg, c) == "on"]
        lanes = quest.parse_campaigns(data, now=_now(), extra=extra, seeds=seeds)
        owned = {b.get("set_id") for b in self.badges}
        off = set(cfg.get("campaigns_off") or [])
        kept = []
        for l in lanes:
            # Fällt eine fertige Kampagne aus dem Inventar, sähe sie in der Liste
            # wieder wie neu aus -> nicht noch einmal anfangen, wenn alle Abzeichen da sind.
            sets = {p.get("badge_set") for p in l.pool} | {l.badge_set}
            sets.discard("")
            if l.seed and sets and sets <= owned:
                continue
            l.enabled = l.campaign_id not in off
            kept.append(l)
        lanes = kept
        quest.apply_availability(lanes, self._avail)
        self.user_id = str(((data.get("currentUser") or {}).get("id")) or self.user_id)
        self._claim(token, proxies, fp, lanes)
        self.user_id = str(((data.get("currentUser") or {}).get("id")) or self.user_id)
        tracks = sorted({l.track for l in lanes if l.track})
        selected = {}
        if tracks:
            sel = self._gql(token, proxies, fp, "ProgressionTrackSelections",
                            quest.GQL_TRACK_SELECTIONS, {"tracks": tracks})
            for t in sel.get("trackSelections") or []:
                selected[t.get("track")] = t.get("lane")
        with self._lock:
            # Fertige Stufen melden
            old = {l.group_id: l for l in self.lanes}
            for l in lanes:
                o = old.get(l.group_id)
                if o is not None and quest.lane_done(l) and not quest.lane_done(o):
                    self._log(f"🎉 {quest.german_name(l.name)} freigeschaltet!", event=True)
            self.lanes = lanes
            self.selected = selected
            self._inventory_ids = inventory_ids
            self._refreshed_at = _now()
            self.last_error = ""
            # abgelaufene Sperren vergessen
            now = _now()
            self.blocked = {k: v for k, v in self.blocked.items() if v > now}

    def _discover(self, token, proxies, fp):
        """Kampagnenliste holen und neue Kampagnen einmalig melden."""
        try:
            data = self._gql(token, proxies, fp, "NewAllCampaignsPage", quest.GQL_DISCOVERY)
            found = quest.parse_discovery(data, now=_now())
        except Exception as e:  # noqa: BLE001
            self._log(f"Kampagnenliste nicht geladen: {e}")
            self.next_discovery = time.monotonic() + DISCOVERY_RETRY
            return
        self.next_discovery = time.monotonic() + DISCOVERY_INTERVAL
        with Session(engine) as s:
            seen = set(quest.get_list(s, quest.SEEN_KEY))
            fresh = [c for c in found if c["id"] not in seen]
            if fresh or seen - {c["id"] for c in found}:
                quest.set_list(s, quest.SEEN_KEY, [c["id"] for c in found])
                s.commit()
        # Nur melden, was das Modul farmen kann (die Liste führt auch hunderte
        # Spielgegenstand-Kampagnen).
        for c in [c for c in fresh if c["startable"] and not c["upcoming"]]:
            state = quest.campaign_state(c["id"], c["auto_key"],
                                         c["id"] in self._inventory_ids, self._cfg, c)
            hint = {"on": "wird gefarmt", "off": "abgeschaltet",
                    "new": "wartet auf Freigabe im Tab Badges"}[state]
            self._log(f"Neue Kampagne: {c['name']} ({c['game'] or c['brand'] or 'Twitch'}) — {hint}",
                      event=True)
        # Bekannte Kontoverknüpfungen in die frische Liste übernehmen.
        now = _now()
        for i, x in enumerate(found):
            info = self._links.get(x["auto_key"] or x["id"])
            if info and info.get("connected") is not None and "item" in x["types"]:
                quest.set_connected(x["raw"], {
                    r.get("id"): {"connected": info["connected"], "url": info.get("url", "")}
                    for g in x["raw"].get("rewardGroups") or [] for r in g.get("rewards") or []
                    if (r.get("distributionType") or "").upper() == "DIRECT_ENTITLEMENT"})
                found[i] = quest.describe_campaign(x["raw"], now) or x
        with self._lock:
            first = not self.discovered
            self.discovered = found
        # Echten Stand neu prüfen. Wie oft schon erfolglos nach einem Kanal gesucht
        # wurde (_probe_round), bleibt stehen: sonst würde die Suche nie seltener.
        self._probe_due = {}
        if fresh or first:
            # Auch nach einem Neustart (nichts „neu") sofort die Seed-Lanes bilden.
            self.last_refresh = 0.0

    # ------------------------------------------------------------ echter Stand
    def _probe_targets(self) -> dict:
        """Kategorie-Gruppe -> group_ids aller Schau-Gruppen mit Twitch-Belohnung."""
        out = {}
        for c in self.discovered:
            if c["upcoming"]:
                continue
            for g in c["groups"]:
                if (g["kind"] != "watch" or (g["types"] == ["item"] and not g["startable"])
                        or not g["category_ids"] or g["channel_bound"]):
                    continue
                out.setdefault(frozenset(g["category_ids"]), []).append(g["id"])
        return out

    def _probe(self, token, proxies, fp):
        """Höchstens eine Kategorie-Gruppe pro Tick: Live-Kanal suchen und dessen
        Kanal-Fortschritt lesen. Der zeigt, was der Account dort wirklich verdienen
        kann (gesperrt = `self` fehlt, fertig = CLAIMED).

        Fehlt eine Gruppe in der Antwort, kommt es darauf an, ob der Kanal ihre
        Kampagne überhaupt führt:
        - ja: Twitch bietet die Gruppe dem Account nicht an -> „nicht verfügbar", 6 h.
        - nein: der Kanal nimmt an der Kampagne nicht teil, das ist keine Auskunft.
          Dann fragt die nächste Prüfung einen anderen Kanal, bis zu PROBE_CHANNELS je
          Runde. Führt keiner sie, gilt „gerade kein Kanal"; die Suche geht nach
          30 Minuten mit weiteren Kanälen weiter und wird nach PROBE_PATIENCE
          erfolglosen Runden seltener."""
        targets = self._probe_targets()
        mono = time.monotonic()
        first, self._probe_first = self._probe_first, None
        if first in targets and self._probe_due.get(first, 0.0) <= mono:
            key = first
        else:
            key = next((k for k in targets if self._probe_due.get(k, 0.0) <= mono), None)
        if key is None or (key != first and mono - self._last_probe < PROBE_GAP):
            return
        self._last_probe = mono
        self._probe_due[key] = mono + PROBE_RETRY
        rnd = self._probe_round.setdefault(key, {"asked": set(), "n": 0, "rounds": 0})
        node = self._directory_node(token, proxies, fp, set(key), exclude=rnd["asked"], limit=2)
        if not node or not node.get("id"):
            if rnd["asked"]:
                # Alle Live-Kanäle der Kategorie sind durch: die Runde endet ohne Fund,
                # die nächste beginnt wieder beim größten.
                self._probe_unresolved(key, targets[key], rnd, mono)
                rnd["asked"].clear()
            return
        try:
            cp = self._gql(token, proxies, fp, "DropChannelCampaignsProgress",
                           quest.GQL_CHANNEL_PROGRESS, {"channelID": node["id"]})
        except Exception as e:  # noqa: BLE001
            logger.debug("probe %s failed: %s", node.get("login"), e)
            return
        answer = cp.get("channelDropCampaignsProgress") or []
        info = quest.parse_availability(answer)
        self._sub_observe(answer, complete=False)
        if not info:
            # Kanal ohne aktivierte Drops: seine Antwort ist leer und sagt nichts
            # darüber, ob der Account die Belohnung verdienen kann (gemessen 13.12.).
            # Nicht als „nicht verfügbar" werten; in 30 min noch einmal nachsehen.
            return
        carried = {c.get("id") for c in answer}
        campaign_of = {g["id"]: c["id"] for c in self.discovered for g in c["groups"]}
        rnd["asked"].add(node["login"])
        rnd["n"] += 1
        with self._lock:
            self._avail.update(info)
            unknown = []
            for gid in targets[key]:
                if gid in info:
                    continue
                if campaign_of.get(gid) in carried:
                    self._avail[gid] = {"locked": True, "self": None, "absent": True}
                else:
                    unknown.append(gid)     # dieser Kanal führt die Kampagne nicht
            quest.apply_availability(self.lanes, self._avail)
        if not unknown:
            self._probe_due[key] = mono + PROBE_INTERVAL
            self._probe_round.pop(key, None)
        elif rnd["n"] < PROBE_CHANNELS:
            self._probe_due[key] = mono     # gleich (nach PROBE_GAP) einen anderen Kanal fragen
        else:
            self._probe_unresolved(key, unknown, rnd, mono)

    def _probe_unresolved(self, key, group_ids, rnd, mono):
        """Runde ohne Fund beenden: Gruppen, deren Kampagne kein gefragter Kanal führte,
        gelten als „gerade kein Kanal". Schon geklärte Gruppen bleiben, wie sie sind."""
        with self._lock:
            for gid in group_ids:
                known = self._avail.get(gid)
                if known is None or known.get("nochannel") or not known.get("locked"):
                    self._avail[gid] = {"locked": True, "self": None, "absent": True,
                                        "nochannel": True}
            quest.apply_availability(self.lanes, self._avail)
        rnd["n"] = 0
        rnd["rounds"] += 1
        self._probe_due[key] = mono + (PROBE_RETRY if rnd["rounds"] < PROBE_PATIENCE
                                       else PROBE_INTERVAL)

    def _refresh_badges(self, token, proxies, fp):
        try:
            data = self._gql(token, proxies, fp, "PokemonOwnedBadges",
                             quest.GQL_OWNED_BADGES)
            with self._lock:
                self.badges = [
                    {"set_id": b.get("setID"), "title": b.get("title"),
                     "image": b.get("imageURL"), "version": b.get("version") or "1"}
                    for b in ((data.get("currentUser") or {}).get("availableBadges") or [])
                ]
                self.selected_badge = (((data.get("currentUser") or {}).get("selectedBadge")
                                        or {}).get("setID") or "")
            owned = {b["set_id"] for b in self.badges}
            self._remember("badges", owned, {b["set_id"]: b.get("title") or "" for b in self.badges})
            if self._owned_sets is not None and owned != self._owned_sets:
                # Neues Abzeichen kann eine gesperrte Stufe öffnen (Plinfa -> Pliprin).
                self._probe_due = {}
                self._probe_round = {}
                self.last_refresh = 0.0
            self._owned_sets = owned
        except Exception as e:  # noqa: BLE001
            self._log(f"Badge-Liste nicht geladen: {e}")
        self._refresh_emotes(token, proxies, fp)
        self._refresh_streaks(token, proxies, fp)
        if (self._cfg.get("auto_open") and self.emotes
                and sum(self.emotes["chests"].values()) and time.monotonic() >= self._next_open):
            # Fehlschlag -> erst in 6 h wieder (keine Schleife gegen eine Twitch-Sperre).
            self._next_open = time.monotonic() + 6 * 3600
            res = self._open_chests(token, proxies, fp)
            if not res["ok"]:
                self._log(f"Emote-Kisten nicht geöffnet: {res['error']}", event=True)

    def _refresh_streaks(self, token, proxies, fp):
        try:
            data = self._gql(token, proxies, fp, "CheckoutWatchStreaks", quest.GQL_WATCH_STREAKS)
        except Exception as e:  # noqa: BLE001
            logger.debug("watch streaks failed: %s", e)
            return
        new = quest.parse_streaks(data)
        with self._lock:
            old = {s["channel_id"]: s for s in self.streaks}
            for s in new:
                o = old.get(s["channel_id"])
                if o and s["suspended"] and not o["suspended"]:
                    self._log(f"Watch-Streak bei {s['name']} ({s['value']}) ist ausgesetzt", event=True)
            self.streaks = new

    def _refresh_emotes(self, token, proxies, fp):
        """Legendäre Emotes: Sammlung und ungeöffnete Kisten (nur lesen)."""
        try:
            data = self._gql(token, proxies, fp, "LegendaryEmoteSeason",
                             quest.GQL_LEGENDARY, {"channelID": None})
        except Exception as e:  # noqa: BLE001
            logger.debug("legendary emotes failed: %s", e)
            return
        new = quest.parse_legendary(data)
        with self._lock:
            old = self.emotes
            if old and new:
                had = {e["token"] for e in old["pool"] if e["owned"]}
                for e in new["pool"]:
                    if e["owned"] and e["token"] not in had:
                        self._log(f"🎉 Legendäres Emote erhalten: {e['token']} ({e['tier'].lower()})",
                                  event=True)
                if sum(new["chests"].values()) > sum(old["chests"].values()):
                    self._log(f"🎁 Neue Emote-Kiste: {sum(new['chests'].values())} ungeöffnet",
                              event=True)
            self.emotes = new
        if new:
            self._remember("emotes", {e["token"] for e in new["pool"] if e["owned"]}, {})
            dates = (self._history or {}).get("emotes") or {}
            for e in new["pool"]:
                e["earned_at"] = (dates.get(e["token"]) or {}).get("at")

    # Eigene Historie: Twitch nennt weder Datum noch Herkunft eines Abzeichens.
    def _remember(self, kind: str, owned: set, titles: dict):
        import json as _json
        if self._history is None:
            try:
                with Session(engine) as s:
                    self._history = _json.loads(quest._get(s, quest.HISTORY_KEY, "") or "{}")
            except Exception:  # noqa: BLE001
                logger.exception("quest history not loaded")
                return
        h = self._history
        known_key = f"known_{kind}"
        first = known_key not in h
        known = set(h.get(known_key) or [])
        new = {x for x in owned if x and x not in known}
        if not new and not first:
            return
        entries = h.setdefault(kind, {})
        if not first:
            sources = quest.reward_sources(self.discovered) if kind == "badges" else {}
            for x in sorted(new):
                src = (sources.get(x) or [None])[0] or {}
                entries[x] = {"at": _now().isoformat(), "title": titles.get(x, ""),
                              "campaign": src.get("campaign") or "",
                              "requirement": src.get("requirement") or ""}
        h[known_key] = sorted(known | {x for x in owned if x})
        try:
            with Session(engine) as s:
                quest.set_setting(s, quest.HISTORY_KEY, _json.dumps(h))
                s.commit()
        except Exception:  # noqa: BLE001
            logger.exception("quest history not saved")

    def open_chests(self) -> dict:
        """UI: alle ungeöffneten Emote-Kisten öffnen (wie der Knopf im Twitch-Chat)."""
        token, proxies, fp, _ = self._creds(self._username or quest.DEFAULT_ACCOUNT)
        self._refresh_emotes(token, proxies, fp)
        return self._open_chests(token, proxies, fp)

    def _open_chests(self, token, proxies, fp) -> dict:
        """Das Ergebnis kommt bei Twitch asynchron; danach wird die Sammlung neu gelesen.
        Live geprüft 2026-12-12 (8 Kisten -> 8 neue Emotes)."""
        chests = (self.emotes or {}).get("chests") or {}
        if not sum(chests.values()):
            return {"ok": False, "error": "keine ungeöffnete Kiste"}
        channel_id = self._ref_channel_id
        if not channel_id:
            node = self._directory_node(token, proxies, fp, {JUST_CHATTING}, limit=1)
            channel_id = (node or {}).get("id")
        if not channel_id:
            return {"ok": False, "error": "kein Kanal für die Anfrage gefunden"}
        try:
            res = self._gql(token, proxies, fp, "EmoteLevelingOpenChests", quest.GQL_OPEN_CHESTS,
                            {"input": {"channelID": channel_id, "freeCount": chests.get("free", 0),
                                       "paidCount": chests.get("paid", 0),
                                       "shouldOpenFtue": chests.get("ftue", 0) > 0}})
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}
        err = (res.get("openChests") or {}).get("error")
        if err:
            return {"ok": False, "error": f"{err.get('code')}: {err.get('message') or ''}".strip(": ")}
        self._log(f"Emote-Kisten geöffnet ({sum(chests.values())})", event=True)
        time.sleep(4)   # Twitch bucht asynchron
        self._refresh_emotes(token, proxies, fp)
        return {"ok": True, "error": None}

    # ------------------------------------------------------------ Abzeichen im Chat
    def select_badge(self, set_id: str) -> dict:
        """UI: globales Chat-Abzeichen anlegen ("" = ablegen)."""
        token, proxies, fp, _ = self._creds(self._username or quest.DEFAULT_ACCOUNT)
        try:
            if not set_id:
                res = self._gql(token, proxies, fp, "ChatSettings_DeselectGlobalBadge",
                                quest.GQL_DESELECT_BADGE)
                user = (res.get("deselectGlobalBadge") or {}).get("user")
            else:
                badge = next((b for b in self.badges if b["set_id"] == set_id), None)
                if badge is None:
                    return {"ok": False, "error": "Abzeichen nicht im Besitz"}
                res = self._gql(token, proxies, fp, "ChatSettings_SelectGlobalBadge",
                                quest.GQL_SELECT_BADGE,
                                {"input": {"badgeSetID": set_id,
                                           "badgeSetVersion": badge.get("version") or "1"}})
                user = (res.get("selectGlobalBadge") or {}).get("user")
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}
        if user is None:
            return {"ok": False, "error": "Twitch hat die Auswahl nicht bestätigt"}
        got = ((user.get("selectedBadge") or {}).get("setID")) or ""
        with self._lock:
            self.selected_badge = got
        if got != set_id:
            return {"ok": False, "error": "Twitch trägt ein anderes Abzeichen ein"}
        return {"ok": True, "error": None}

    # ------------------------------------------------------------ Tageslimit
    def _used_today(self) -> int:
        today = _local_now().strftime("%Y-%m-%d")
        if self._usage is None:
            import json as _json
            with Session(engine) as s:
                try:
                    self._usage = _json.loads(quest._get(s, quest.USAGE_KEY, "") or "{}")
                except ValueError:
                    self._usage = {}
        if self._usage.get("date") != today:
            self._usage = {"date": today, "minutes": 0}
        return int(self._usage.get("minutes") or 0)

    def _count_minute(self):
        import json as _json
        self._usage = {"date": _local_now().strftime("%Y-%m-%d"),
                       "minutes": self._used_today() + 1}
        try:
            with Session(engine) as s:
                quest.set_setting(s, quest.USAGE_KEY, _json.dumps(self._usage))
                s.commit()
        except Exception:  # noqa: BLE001
            logger.exception("quest usage not saved")

    # ------------------------------------------------------------ Einlösen / Verknüpfung
    def _claim(self, token, proxies, fp, lanes):
        """Fertig geschaute, einlösbare Belohnungen abholen (Spielgegenstände)."""
        mono = time.monotonic()
        for l in lanes:
            if (l.status or "").upper() != "CLAIMABLE" or not self.user_id:
                continue
            if mono - self._claim_tried.get(l.group_id, -1e9) < 1800:
                continue
            self._claim_tried[l.group_id] = mono
            try:
                res = self._gql(token, proxies, fp, "DropsPage_ClaimDropRewards", quest.GQL_CLAIM,
                                {"input": {"dropInstanceID":
                                           f"{self.user_id}#{l.campaign_id}#{l.group_id}"}})
                c = res.get("claimDropRewards") or {}
                err = (c.get("error") or {}).get("code")
                self._log(f"{l.name} eingelöst: {c.get('status') or err or 'keine Antwort'}"
                          + ("" if c.get("isUserAccountConnected") in (True, None)
                             else " (Spielkonto nicht verknüpft)"), event=True)
            except Exception as e:  # noqa: BLE001
                self._log(f"{l.name} nicht eingelöst: {e}", event=True)

    def _probe_links(self, token, proxies, fp):
        """Spielgegenstände: Verknüpfung des Spielkontos je Spiel nachladen (steht nur
        in den Kampagnen-Details). Nur wenn jemand die Spielgegenstände ansieht oder
        eine solche Kampagne freigegeben hat; höchstens eine Abfrage je PROBE_GAP."""
        mono = time.monotonic()
        if mono - self._last_probe < PROBE_GAP:
            return
        cfg = self._cfg
        want_all = mono < self._want_links_until
        todo = None
        for c in self.discovered:
            if "item" not in c["types"] or c["upcoming"]:
                continue
            key = c["auto_key"] or c["id"]
            info = self._links.get(key)
            if info and mono - info["ts"] < 24 * 3600:
                continue
            on = (c["id"] in (cfg.get("campaigns_on") or [])
                  or (c["auto_key"] and c["auto_key"] in (cfg.get("auto_keys") or [])))
            if on or want_all:
                todo = (key, c)
                break
        if todo is None:
            return
        key, c = todo
        self._last_probe = mono
        self._links[key] = {"connected": None, "ts": mono}
        try:
            d = self._gql(token, proxies, fp, "NewAllCampaignsCampaignDetails",
                          quest.GQL_CAMPAIGN_LINK, {"campaignID": c["id"]})
        except Exception as e:  # noqa: BLE001
            logger.debug("link probe %s failed: %s", c["name"], e)
            return
        flags = [r.get("isAccountConnected")
                 for g in ((d.get("dropsCampaign") or {}).get("rewardGroups") or [])
                 for r in g.get("rewards") or []
                 if (r.get("distributionType") or "").upper() == "DIRECT_ENTITLEMENT"]
        connected = bool(flags) and all(flags)
        url = next((r.get("accountLinkURL") for g in ((d.get("dropsCampaign") or {})
                    .get("rewardGroups") or []) for r in g.get("rewards") or []
                    if r.get("accountLinkURL")), "") or ""
        self._links[key] = {"connected": connected, "ts": mono, "url": url}
        # Gilt je Spiel: auf alle Kampagnen desselben Spiels übertragen.
        now = _now()
        with self._lock:
            out = []
            for x in self.discovered:
                if (x["auto_key"] or x["id"]) == key and "item" in x["types"]:
                    info = {r.get("id"): {"connected": connected, "url": url}
                            for g in x["raw"].get("rewardGroups") or []
                            for r in g.get("rewards") or []
                            if (r.get("distributionType") or "").upper() == "DIRECT_ENTITLEMENT"}
                    quest.set_connected(x["raw"], info)
                    x = quest.describe_campaign(x["raw"], now) or x
                out.append(x)
            self.discovered = out
        if connected:
            self.last_refresh = 0.0     # freigegebene Kampagnen jetzt anstoßen

    # ------------------------------------------------------------ Streak retten
    def _start_rescue(self, token, proxies, fp, cand) -> bool:
        self._live_cache.pop(cand["login"], None)
        info = self._stream_info(token, proxies, fp, cand["login"])
        self._rescue_tried[cand["channel_id"]] = time.monotonic()
        if not info or not info["live"]:
            return False
        if self.watch:
            self._stop_watch("Watch-Streak retten")
        now = _now()
        self.watch = {
            "kind": "rescue", "lane": "", "key": "", "group_id": "",
            "lane_name": f"Watch-Streak {cand['name']}", "channel": cand["login"],
            "channel_id": info["channel_id"], "broadcast_id": info["broadcast_id"],
            "game": info["game"], "game_id": info["game_id"],
            "started_at": now, "start_minutes": 0, "start_grants": 0,
            "last_minutes": 0, "last_progress_at": now,
            "beacons": 0, "beacon_errors": 0, "bytes_kb": 0, "minutes_logged": 0,
        }
        self._player = None
        self._log(f"Schaue {cand['login']} {quest.STREAK_RESCUE_MINUTES} min, um den ausgesetzten "
                  f"Watch-Streak ({cand['value']}) zu halten", event=True)
        return True

    def _rescue_tick(self, token, proxies, fp, ua_web):
        self._player_tick(token, proxies, fp, ua_web)
        w = self.watch
        if not w:
            return
        if w["beacons"] >= quest.STREAK_RESCUE_MINUTES:
            cid = w["channel_id"]
            self._stop_watch("Streak-Sitzung fertig")
            self._refresh_streaks(token, proxies, fp)
            st = next((x for x in self.streaks if x["channel_id"] == cid), None)
            if st is not None:
                self._log(f"Watch-Streak {st['name']}: "
                          + ("wieder aktiv" if not st["suspended"] else "weiter ausgesetzt")
                          + f" ({st['value']})", event=True)

    def _lane_by_id(self, lane_id):
        """Erste OFFENE Gruppe der Lane (Glutexo/Glurak teilen sich eine Lane-ID)."""
        open_ = [l for l in self.lanes if l.lane == lane_id and not quest.lane_done(l)]
        if open_:
            return open_[0]
        for l in self.lanes:
            if l.lane == lane_id:
                return l
        return None

    def _lane_by_group(self, group_id):
        for l in self.lanes:
            if l.group_id == group_id:
                return l
        return None

    def _selected_for(self, lanes):
        """Die gewählte Lane des (einzigen) Tracks; bei mehreren Tracks die erste."""
        for l in lanes:
            if l.track in self.selected:
                return self.selected[l.track]
        return None

    def _select_lane(self, token, proxies, fp, lane) -> bool:
        try:
            res = self._gql(token, proxies, fp, "SetProgressionTrackSelection",
                            quest.GQL_SET_TRACK,
                            {"input": {"track": lane.track, "lane": lane.lane}})
        except Exception as e:  # noqa: BLE001
            self.last_error = f"Lane-Wechsel fehlgeschlagen: {e}"
            self._log(self.last_error, event=True)
            self.blocked[lane.key] = _now() + timedelta(minutes=30)
            return False
        err = (res.get("setTrackSelection") or {}).get("error")
        if err:
            self.last_error = f"Lane-Wechsel abgelehnt: {err}"
            self._log(self.last_error, event=True)
            self.blocked[lane.key] = _now() + timedelta(minutes=30)
            return False
        with self._lock:
            self.selected[lane.track] = lane.lane
        self._log(f"Lane gewechselt -> {quest.german_name(lane.name)}", event=True)
        return True

    def select_lane_manual(self, lane_id: str) -> dict:
        """UI: Lane von Hand wählen (laufende Sitzung wird beendet)."""
        lane = self._lane_by_id(lane_id)
        if lane is None or lane.trackless:
            return {"ok": False, "error": "unbekannte Lane"}
        token, proxies, fp, _ = self._creds(self._username or quest.DEFAULT_ACCOUNT)
        ok = self._select_lane(token, proxies, fp, lane)
        if ok:
            self.blocked.pop(lane.key, None)
            self._stop_watch("manueller Lane-Wechsel")
            self.poke()
        return {"ok": ok, "error": None if ok else self.last_error}

    # ------------------------------------------------------------ channel
    def _stream_info(self, token, proxies, fp, login: str):
        ts, info = self._live_cache.get(login, (0.0, None))
        if time.monotonic() - ts < LIVE_CACHE:
            return info
        info = None
        try:
            data = self._gql(token, proxies, fp, "VideoPlayerStreamInfoOverlayChannel",
                             quest.GQL_STREAM_INFO, {"channel": login})
            u = data.get("user") or {}
            st = u.get("stream")
            game = ((st or {}).get("game") or (u.get("broadcastSettings") or {}).get("game") or {})
            info = {
                "channel_id": u.get("id"), "live": st is not None,
                "broadcast_id": (st or {}).get("id"),
                "game_id": str(game.get("id")) if game.get("id") else None,
                "game": game.get("displayName") or game.get("name"),
            }
        except Exception as e:  # noqa: BLE001
            logger.debug("stream info %s failed: %s", login, e)
        self._live_cache[login] = (time.monotonic(), info)
        return info

    def _start_watch(self, token, proxies, fp, lane, cfg):
        pool = list(cfg["pool"])
        if not pool:
            # Kein eigener Pool: die Tarn-Kanäle nehmen (nur hier gebraucht).
            with Session(engine) as s:
                pool = list(cover.get_config(s).get("pool") or [])
        streak = {}
        if cfg.get("streak_channels"):
            # Kanäle mit Watch-Streak: Farmen dort hält den Streak nebenbei.
            streak = {s["login"]: s["value"] for s in self.streaks
                      if s.get("live") and s.get("login") and not s.get("suspended")}
            pool += [l for l in streak if l not in pool]
        live = {}
        for login in pool:
            info = self._stream_info(token, proxies, fp, login)
            if info:
                live[login] = (info["game_id"], info["live"])
        now0 = _now()
        self._bad_channels = {k: v for k, v in self._bad_channels.items() if v > now0}
        bad = set(self._bad_channels)
        open_lanes = [l for l in self.lanes if l.enabled and not l.locked
                      and not quest.twin_queued(l, self.lanes)
                      and (quest.ready_at(l, now0) or now0 + timedelta(days=1)) <= now0]
        chosen = set(self.selected.values())

        def score(login):
            n = (quest.bundle_score(live[login][0], lane, open_lanes, chosen)
                 if cfg.get("bundle") else 0)
            return (n, 1 if login in streak else 0)
        channel = quest.pick_channel(pool, live, lane.categories, None, exclude=bad,
                                     score=score)
        if channel is None:
            channel = self._channel_from_directory(token, proxies, fp, lane, exclude=bad,
                                                   open_lanes=open_lanes if cfg.get("bundle") else None)
        if channel is None:
            self.last_error = "kein Live-Kanal in einer zählenden Kategorie gefunden"
            if time.monotonic() - self._last_nochannel_log > 600:
                self._log(self.last_error)
                self._last_nochannel_log = time.monotonic()
            return
        info = self._stream_info(token, proxies, fp, channel)
        if not info or not info["live"]:
            return
        now = _now()
        if cfg.get("precheck") and not self._precheck(token, proxies, fp, lane, channel, info, now):
            return
        # Minutenstand zählt nur, solange das Fenster noch offen ist; ein
        # abgelaufenes Fenster zeigt bis zum nächsten Refresh den alten Stand.
        window_open = lane.window_end is not None and now < lane.window_end
        # Einmalige Belohnungen haben kein Tagesfenster: ihr Stand gilt immer.
        minutes0 = lane.minutes if (window_open or lane.repeat_times <= 1) else 0
        self.watch = {
            "lane": lane.lane, "key": lane.key, "group_id": lane.group_id,
            "lane_name": lane.name, "channel": channel,
            "channel_id": info["channel_id"], "broadcast_id": info["broadcast_id"],
            "game": info["game"], "game_id": info["game_id"],
            "started_at": now, "start_minutes": minutes0,
            "start_grants": lane.grants,
            "last_minutes": minutes0, "last_progress_at": now,
            "beacons": 0, "beacon_errors": 0, "bytes_kb": 0, "minutes_logged": 0,
        }
        self._player = None
        self._ref_channel_id = info["channel_id"] or self._ref_channel_id
        self._log(f"Schaue {channel} ({info['game']}) für {quest.german_name(lane.name)} "
                  f"— Tag {lane.grants + 1}/{lane.repeat_times}, {minutes0}/{lane.required_minutes} min",
                  event=True)

    def _precheck(self, token, proxies, fp, lane, channel, info, now) -> bool:
        """Vor dem Schauen fragen, ob der Kanal die Belohnung überhaupt führt. Spart
        die Minuten bis zur Stillstands-Erkennung. Lehnt die Prüfung drei Kanäle in
        Folge ab, gilt sie für diese Belohnung als unzuverlässig und wird übergangen."""
        if self._precheck_miss.get(lane.key, 0) >= 3:
            return True
        try:
            cp = self._gql(token, proxies, fp, "DropChannelCampaignsProgress",
                           quest.GQL_CHANNEL_PROGRESS, {"channelID": info["channel_id"]})
            groups = quest.parse_availability(cp.get("channelDropCampaignsProgress") or None)
            self._sub_observe(cp.get("channelDropCampaignsProgress"), complete=False)
        except Exception as e:  # noqa: BLE001
            logger.debug("precheck %s failed: %s", channel, e)
            return True
        if not groups:
            return True     # leere Antwort sagt nichts aus
        ids = {lane.group_id} | {o.group_id for o in self.lanes if quest.twins(lane, o)}
        if ids & set(groups):
            self._avail.update(groups)
            self._ref_groups = set(groups)
            self._precheck_miss.pop(lane.key, None)
            return True
        n = self._precheck_miss.get(lane.key, 0) + 1
        self._precheck_miss[lane.key] = n
        self._bad_channels[channel] = now + timedelta(hours=2)
        self._last_dir_lookup = 0.0
        self._log(f"{quest.german_name(lane.name)}: {channel} führt die Kampagne nicht -> "
                  + ("anderer Kanal" if n < 3 else "Vorab-Prüfung für diese Belohnung ausgesetzt"))
        return False

    def _channel_from_directory(self, token, proxies, fp, lane, exclude=None, open_lanes=None):
        """Fallback: größter (bevorzugt deutscher) Live-Stream einer zählenden Kategorie.
        Höchstens alle 2 Minuten abgefragt (Cache wie _stream_info)."""
        if time.monotonic() - self._last_dir_lookup < LIVE_CACHE:
            return None
        self._last_dir_lookup = time.monotonic()
        order = None
        if open_lanes is not None:
            order = quest.rank_categories(lane, open_lanes, set(self.selected.values()))
        node = self._directory_node(token, proxies, fp, lane.categories, exclude=exclude,
                                    order=order)
        if node:
            self._live_cache.pop(node["login"], None)  # frisch holen
            return node["login"]
        return None

    def _directory_node(self, token, proxies, fp, categories, exclude=None, limit=4,
                        order=None):
        """{"id", "login"} des größten Live-Kanals in einer der Kategorien."""
        # Just Chatting zuerst (immer gut gefüllt), dann die übrigen Kategorien.
        cats = order or sorted(categories, key=lambda c: (c != JUST_CHATTING, c))
        # Spiele-Kampagnen zählen nur auf Kanälen mit aktivierten Drops -> die zuerst.
        # Twitch-weite Kampagnen (Pokémon: Just Chatting u. a.) zählen überall.
        if JUST_CHATTING in categories:
            tries = [(None, ["DE"]), (None, None)]
        else:
            tries = [(["DROPS_ENABLED"], ["DE"]), (["DROPS_ENABLED"], None), (None, None)]
        for cat in cats[:limit]:
            for filters, langs in tries:
                try:
                    d = self._gql(token, proxies, fp, "QuestDirectory", quest.GQL_DIRECTORY,
                                  {"id": cat, "langs": langs, "filters": filters})
                except Exception as e:  # noqa: BLE001
                    logger.debug("directory %s failed: %s", cat, e)
                    continue
                edges = ((d.get("game") or {}).get("streams") or {}).get("edges") or []
                node = quest.directory_best(edges, set(categories), exclude=exclude)
                if node:
                    return node
        return None

    def _stop_watch(self, reason: str):
        if self.watch:
            self._log(f"Watch beendet ({reason}): {self.watch['channel']}, "
                      f"{self.watch['beacons']} Minuten gemeldet")
            if self._cfg.get("humanize") and self.watch.get("beacons"):
                # Nicht im Sekundentakt von Kanal zu Kanal springen.
                self._rest_until = time.monotonic() + random.randint(30, 240)
        self.watch = None
        self._player = None
        self._last_dir_lookup = 0.0  # nächster Start darf sofort im Verzeichnis suchen

    # ------------------------------------------------------------ player session
    # Twitch zählt Reward-Drop-Minuten nur über die Player-Events an die Edge-
    # Tracking-URL aus dem Master-Manifest (siehe quest.parse_master_manifest);
    # das alte spade.twitch.tv-Beacon des Miners zählt hier nachweislich nicht
    # (Sonden 2026-11-04). Deshalb: echte Player-Session — Master-Manifest holen,
    # `video-play`, niedrigste Variante laufend laden, jede Minute `minute-watched`.
    def _web_headers(self, ua_web: str) -> dict:
        return {"User-Agent": ua_web or redeem._FALLBACK_TV_UA,
                "Origin": "https://www.twitch.tv", "Referer": "https://www.twitch.tv/"}

    def _open_player(self, token, proxies, fp, ua_web, login):
        pat = self._gql(token, proxies, fp, "PlaybackAccessToken", quest.GQL_PLAYBACK_TOKEN,
                        {"login": login, "isLive": True, "isVod": False, "vodID": "",
                         "playerType": "site"})
        tok = pat.get("streamPlaybackAccessToken") or {}
        if not tok.get("signature") or not tok.get("value"):
            raise RuntimeError("kein PlaybackAccessToken")
        sess = requests.Session()
        r = sess.get(f"https://usher.ttvnw.net/api/channel/hls/{login}.m3u8",
                     params={"sig": tok["signature"], "token": tok["value"],
                             "allow_source": "true", "player_backend": "mediaplayer",
                             "playlist_include_framerate": "true", "fast_bread": "true",
                             "p": str(random.randint(1000000, 9999999))},
                     headers=self._web_headers(ua_web), proxies=proxies, timeout=20)
        if r.status_code != 200:
            raise RuntimeError(f"usher {r.status_code}")
        man = quest.parse_master_manifest(r.text)
        if not man.get("track_url") or not man.get("lowest_url"):
            raise RuntimeError("Master-Manifest ohne Tracking-URL/Variante")
        return {"manifest": man, "psid": quest.new_play_session_id(), "sess": sess,
                "seen": set(), "minutes": 0, "t0": time.monotonic(),
                "last_minute": time.monotonic(), "last_playlist": 0.0, "bytes": 0,
                "errors": 0}

    def _send_event(self, pl, event, login, channel_id, ua_web, proxies, w):
        payload = quest.player_event_payload(
            event, manifest=pl["manifest"], login=login, channel_id=channel_id,
            user_id=self.user_id, user_login=(self._username or "").lower(),
            device_id=self._device_id, user_agent=ua_web or redeem._FALLBACK_TV_UA,
            play_session_id=pl["psid"], game=w.get("game"), game_id=w.get("game_id"),
            minutes_logged=pl["minutes"], position=time.monotonic() - pl["t0"])
        r = pl["sess"].post(pl["manifest"]["track_url"], data={"data": payload},
                            headers=self._web_headers(ua_web), proxies=proxies, timeout=20)
        if r.status_code not in (200, 204):
            raise RuntimeError(f"tracking {r.status_code}")

    def _player_tick(self, token, proxies, fp, ua_web):
        w = self.watch
        if not w:
            return
        login = w["channel"]
        mono = time.monotonic()
        try:
            # Live-/Kategorie-Check (gecacht, alle LIVE_CACHE Sekunden)
            info = self._stream_info(token, proxies, fp, login)
            lane = self._lane_by_group(w["group_id"])
            rescue = w.get("kind") == "rescue" or bool(w.get("free"))
            if not info or not info["live"] or (not rescue and (
                    lane is None or info["game_id"] not in lane.categories)):
                self._stop_watch("Kanal offline oder Kategorie gewechselt")
                return
            pl = self._player
            if pl is None:
                pl = self._player = self._open_player(token, proxies, fp, ua_web, login)
                w["broadcast_id"] = pl["manifest"].get("broadcast_id") or w["broadcast_id"]
                self._send_event(pl, "video-play", login, w["channel_id"], ua_web, proxies, w)
                self._log(f"Player-Session für {login} geöffnet (Edge-Tracking)")
            if mono - pl["last_playlist"] >= PLAYLIST_INTERVAL:
                pl["last_playlist"] = mono
                r = pl["sess"].get(pl["manifest"]["lowest_url"], headers=self._web_headers(ua_web),
                                   proxies=proxies, timeout=20)
                if r.status_code != 200:
                    raise RuntimeError(f"playlist {r.status_code}")
                for seg in quest.new_segments(r.text, pl["seen"], limit=2):
                    pl["seen"].add(seg)
                    pl["bytes"] += len(pl["sess"].get(seg, headers=self._web_headers(ua_web),
                                                      proxies=proxies, timeout=20).content)
                if len(pl["seen"]) > 500:
                    pl["seen"] = set(list(pl["seen"])[-100:])
            if mono - pl["last_minute"] >= MINUTE_INTERVAL * random.uniform(0.97, 1.03):
                pl["last_minute"] = mono
                pl["minutes"] += 1
                self._send_event(pl, "minute-watched", login, w["channel_id"], ua_web, proxies, w)
                w["beacons"] += 1
                self._count_minute()
            pl["errors"] = 0
            w["bytes_kb"] = pl["bytes"] // 1024
            w["minutes_logged"] = pl["minutes"]
            self.last_error = ""
        except Exception as e:  # noqa: BLE001
            w["beacon_errors"] += 1
            self.last_error = f"Player-Fehler: {e}"
            logger.warning("quest player failed: %s", e)
            if self._player is not None:
                self._player["errors"] += 1
                if self._player["errors"] >= 5:
                    self._log("Player-Session neu aufbauen (Fehlerserie)")
                    self._player = None
            if w["beacon_errors"] >= 20 and w["beacons"] == 0:
                self._stop_watch("Player-Session schlägt dauerhaft fehl")
                self._live_cache.pop(login, None)

    # ------------------------------------------------------------ status
    def status(self) -> dict:
        with self._lock:
            now = _now()
            w = None
            if self.watch:
                w = {k: (v.isoformat() if isinstance(v, datetime) else v)
                     for k, v in self.watch.items()}
                w["lane_name_de"] = quest.german_name(self.watch["lane_name"])
            lanes = self._lanes_view(now)
            return {
                "account": self._username,
                "user_id": self.user_id,
                "lanes": lanes,
                "badges": list(self.badges),
                "emotes": self.emotes,
                "selected_badge": self.selected_badge,
                "streaks": list(self.streaks),
                "pause": self.pause,
                "usage": {"minutes": int((self._usage or {}).get("minutes") or 0),
                          "limit": int(self._cfg.get("daily_minutes") or 0)},
                "watch": w,
                "decision": ({"action": self.decision.action, "reason": self.decision.reason,
                              "lane": self.decision.lane.lane if self.decision.lane else None,
                              "resume_at": self.decision.resume_at.isoformat()
                              if self.decision.resume_at else None}
                             if self.decision else None),
                "alerts": self._alerts(now),
                "lines": quest.track_lines(self.lanes, self._cfg.get("priority") or [],
                                           self.selected),
                "resting": bool(not self.watch and time.monotonic() < self._rest_until),
                "last_error": self.last_error,
                "last_refresh_age": (time.monotonic() - self.last_refresh)
                if self.last_refresh else None,
                "refreshed_at": self._refreshed_at.isoformat() if self._refreshed_at else None,
                "log": quest.log_view(list(self.log)[-30:], _local_now()),
            }


    def _alerts(self, now) -> list:
        """Störungen fürs Banner im Tab: [{"level": "error"|"warn", "text"}]."""
        out = []
        err = self.last_error or ""
        if err and self._error_since and (now - self._error_since) >= timedelta(minutes=10):
            low = err.lower()
            if any(x in low for x in ("401", "unauthorized", "oauth", "invalid token")):
                out.append({"level": "error",
                            "text": "Twitch lehnt den Login ab – Token des Accounts erneuern. " + err})
            else:
                mins = int((now - self._error_since).total_seconds() // 60)
                out.append({"level": "error", "text": f"Seit {mins} min: {err}"})
        for v in self._stall_blocks.values():
            if v["until"] > now:
                out.append({"level": "warn", "text":
                            f"{v['name']} zählte auf zwei Kanälen nicht und pausiert bis "
                            f"{v['until'].astimezone().strftime('%d.%m. %H:%M')}."})
        w = self.watch
        if w and not w.get("free") and w.get("kind") != "rescue":
            idle = (now - w["last_progress_at"]).total_seconds() / 60
            if idle >= 30:
                out.append({"level": "warn", "text":
                            f"Seit {int(idle)} min auf {w['channel']} ohne gezählte Minute."})
        try:
            late = [quest.german_name(l.name) for l in self.lanes
                    if l.enabled and l.preconditions_met and not l.locked and l.checked
                    and (self._forecast_view(now).get(l.group_id) or {}).get("late")]
        except Exception:  # noqa: BLE001
            late = []
        if late:
            out.append({"level": "warn", "text":
                        "Frist in Gefahr: " + ", ".join(sorted(set(late))[:6])})
        return out

    def sub_advice(self) -> dict:
        with self._lock:
            measure = quest.sub_measure_view(self._sub_state(), _now())
        return {"entries": quest.sub_advice(self.campaigns_view(items=False)),
                "verified": measure["verified"], "measure": measure}

    # ------------------------------------------------------------ Sub-Messung
    def _sub_state(self) -> dict:
        import json as _json
        with self._lock:
            if self._subs is None:
                try:
                    with Session(engine) as s:
                        self._subs = _json.loads(quest._get(s, quest.SUB_MEASURE_KEY, "") or "{}")
                except Exception:  # noqa: BLE001
                    logger.exception("quest sub measure not loaded")
                    self._subs = {}
                self._subs_saved = _json.dumps(self._subs, sort_keys=True)
            return self._subs

    def _sub_observe(self, campaigns, complete: bool):
        """Sub-Zähler einer Twitch-Antwort (Inventar oder Kanal-Fortschritt) in die
        Messung einarbeiten. Ohne Kampagnenliste fehlen Namen und Kategorien für den
        Vergleich -> erst auswerten, wenn sie geladen ist."""
        import json as _json
        if not self.discovered or (not campaigns and not complete):
            return
        try:
            with self._lock:
                state = self._sub_state()
                notes = quest.sub_observe(state, quest.sub_counts(campaigns),
                                          quest.sub_campaigns(self.discovered), _now(), complete)
                dump = _json.dumps(state, sort_keys=True)
            for note in notes:
                self._log(note, event=True)
            if notes:
                self._sub_checks.clear()        # neue Messung: Nachprüfungen von vorn
            if dump != self._subs_saved:
                with Session(engine) as s:
                    quest.set_setting(s, quest.SUB_MEASURE_KEY, dump)
                    s.commit()
                self._subs_saved = dump
        except Exception:  # noqa: BLE001
            logger.exception("quest sub measure failed")

    def _sub_check(self, token, proxies, fp):
        """Nach einem erkannten Sub: Kampagnen, die hätten mitzählen können, über einen
        Kanal ihrer Kategorie nachsehen (und nach fünf Minuten ein zweites Mal, siehe
        quest.sub_observe). Führt ein Kanal die Kampagne nicht, kommt beim nächsten
        Versuch ein anderer dran; findet sich keiner, zählt das nicht als Versuch."""
        pending = quest.sub_pending(self._sub_state(), _now())
        mono = time.monotonic()
        if not pending or mono - self._last_probe < PROBE_GAP:
            return
        meta = quest.sub_campaigns(self.discovered)
        for cid in pending:
            st = self._sub_checks.setdefault(
                cid, {"tries": 0, "misses": 0, "next": 0.0, "asked": set(), "good": None})
            if (cid not in meta or mono < st["next"] or st["tries"] >= SUB_CHECK_TRIES
                    or st["misses"] >= SUB_CHECK_MISSES):
                continue
            self._last_probe = mono
            node = st["good"] or self._directory_node(
                token, proxies, fp, set(meta[cid]["categories"]), exclude=st["asked"], limit=2)
            if not node or not node.get("id"):
                st["misses"] += 1
                st["next"] = mono + PROBE_RETRY
                return
            st["tries"] += 1
            st["next"] = mono + SUB_CHECK_GAP
            st["good"] = None
            try:
                cp = self._gql(token, proxies, fp, "DropChannelCampaignsProgress",
                               quest.GQL_CHANNEL_PROGRESS, {"channelID": node["id"]})
                answer = cp.get("channelDropCampaignsProgress")
            except Exception as e:  # noqa: BLE001
                logger.debug("sub check %s failed: %s", cid, e)
                return
            if cid in quest.sub_counts(answer):
                st["good"] = node               # führt die Kampagne: für den zweiten Blick
            else:
                st["asked"].add(node["login"])  # führt sie nicht: nächstes Mal ein anderer
            self._sub_observe(answer, complete=False)
            return

    def _lanes_view(self, now) -> list:
        selected = self._selected_for(self.lanes)
        lanes = []
        for l in self.lanes:
            d = l.to_dict()
            d["selected"] = (l.lane == selected)
            d["day_complete"] = quest.day_complete(l, now)
            d["queued"] = quest.twin_queued(l, self.lanes)
            r = quest.ready_at(l, now)
            d["ready_at"] = r.isoformat() if r else None
            b = self.blocked.get(l.key)
            d["blocked_until"] = b.isoformat() if b and b > now else None
            lanes.append(d)
        return lanes

    def campaigns_view(self, items: bool = False) -> list:
        """Alle Kampagnen mit Belohnungen, Bedingungen und echtem Stand je Gruppe.
        items=False lässt reine Spielgegenstand-Kampagnen weg (mehrere hundert)."""
        if items:
            self._want_links_until = time.monotonic() + 600
        with self._lock:
            now = _now()
            cfg = self._cfg
            fc = self._forecast_view(now)
            order = cfg.get("order") or []
            owned = {b.get("set_id") for b in self.badges}
            images = {b.get("set_id"): b.get("image") for b in self.badges}
            lanes = {l["group_id"]: l for l in self._lanes_view(now)}
            watching = self.watch["group_id"] if self.watch else None
            sources = quest.reward_sources(self.discovered)
            auto_keys = cfg.get("auto_keys") or []

            def view(c, groups, in_inventory, state, why):
                out_groups = []
                for g in groups:
                    e = {k: v for k, v in g.items() if k != "category_ids"}
                    lane = lanes.get(g["id"])
                    e.update(quest.group_view(g, lane, self._avail.get(g["id"]), owned,
                                              watching == g["id"]))
                    e["progress"] = lane
                    f = fc.get(g["id"])
                    e["eta"] = f["eta"] if f else None
                    e["late"] = bool(f and f["late"] and e["state"] in ("ready", "waiting", "running"))
                    e["minutes_left"] = f["minutes_left"] if f else None
                    pre = quest.prerequisite_set(g)
                    e["prereq"] = ({"set": pre, "name": quest.german_name(pre).capitalize(),
                                    "owned": pre in owned, "image": images.get(pre) or "",
                                    "sources": sources.get(pre, [])} if pre else None)
                    out_groups.append(e)
                e = {k: v for k, v in c.items() if k not in ("raw", "groups")}
                e["description"] = (e.get("description") or "")[:700]
                e.update(groups=out_groups, in_inventory=in_inventory, state=state, why=why,
                         auto=bool(c["auto_key"]) and c["auto_key"] in auto_keys)
                e["bucket"] = quest.campaign_bucket(e, state)
                e["late"] = state == "on" and any(g["late"] for g in out_groups)
                e["rank"] = order.index(c["id"]) if c["id"] in order else None
                return e

            out = []
            listed = set()
            for c in self.discovered:
                listed.add(c["id"])
                if not items and c["types"] == ["item"] and not c["startable"]:
                    continue
                inv = c["id"] in self._inventory_ids
                state, why = quest.campaign_decision(c["id"], c["auto_key"], inv, cfg, c)
                out.append(view(c, c["groups"], inv, state, why))
            # Begonnene Kampagnen, die die Liste nicht (mehr) führt, bleiben schaltbar.
            rest = {}
            for l in self.lanes:
                if l.campaign_id not in listed:
                    rest.setdefault(l.campaign_id, []).append(l)
            for cid, ls in rest.items():
                groups = [quest.group_from_lane(l) for l in ls]
                state, why = quest.campaign_decision(cid, "", True, cfg)
                c = {"id": cid, "name": ls[0].campaign_name, "brand": "", "game": "",
                     "image": "", "description": "", "details_url": "", "start": None,
                     "end": ls[0].campaign_end.isoformat() if ls[0].campaign_end else None,
                     "upcoming": False, "auto_key": "", "auto_label": "", "startable": True,
                     "types": sorted({t for g in groups for t in g["types"]}),
                     "auto_types": [], "max_group_minutes": 0, "badge_sets": []}
                out.append(view(c, groups, True, state, why))
            # Reihenfolge von Hand zuerst, der Rest bleibt nach Frist sortiert.
            out.sort(key=lambda e: (e["rank"] is None, e["rank"] or 0))
            return out

    def collection_view(self) -> dict:
        """Abzeichen-Sammlung: Besitz mit Herkunft (soweit eine laufende Kampagne sie
        führt) und Datum (nur was das Modul selbst gemeldet hat), dazu was noch fehlt."""
        with self._lock:
            badges = [dict(b) for b in self.badges]
            selected = self.selected_badge
            sources = quest.reward_sources(self.discovered)
            owned = {b["set_id"] for b in badges}
            missing = {}
            for c in self.discovered:
                if c["upcoming"]:
                    continue
                for g in c["groups"]:
                    for r in g["rewards"]:
                        for x in ([r] if r["badge_set"] else []) + r["pool"]:
                            sid = x.get("badge_set")
                            if not sid or sid in owned or sid in missing:
                                continue
                            missing[sid] = {
                                "set_id": sid, "title": quest.german_name(x["name"]),
                                "image": x["thumbnail"], "campaign": c["name"],
                                "campaign_id": c["id"], "requirement": g["requirement"],
                                "kind": g["kind"], "end": c["end"]}
            account_id = self._account_id
        dates = {}
        if account_id is not None:
            try:
                with Session(engine) as s:
                    rows = s.exec(select(Event).where(
                        Event.account_id == account_id, Event.type == "quest",
                        Event.message.like("%freigeschaltet%"))).all()
                for ev in rows:
                    name = (ev.message or "").replace("🎉", "").split("freigeschaltet")[0].strip().lower()
                    dates.setdefault(name, ev.ts.replace(tzinfo=timezone.utc).isoformat())
            except Exception:  # noqa: BLE001
                logger.exception("quest collection dates failed")
        hist = ((self._history or {}).get("badges") or {})
        for b in badges:
            src = (sources.get(b["set_id"]) or [None])[0]
            h = hist.get(b["set_id"]) or {}
            if src is None and h.get("campaign"):
                src = {"campaign": h["campaign"], "group": h.get("title") or "",
                       "kind": "", "requirement": h.get("requirement") or ""}
            b["source"] = src
            b["earned_at"] = h.get("at") or dates.get((b.get("title") or "").lower())
            b["selected"] = b["set_id"] == selected
        return {"badges": badges, "missing": sorted(missing.values(), key=lambda m: m["end"] or "9"),
                "selected": selected}

    def _forecast_view(self, now) -> dict:
        """Zeitplan je Reward-Gruppe, höchstens einmal pro Minute neu gerechnet."""
        ts, data = self._forecast
        if time.monotonic() - ts < 60 and data:
            return data
        cfg = self._cfg
        try:
            data = quest.forecast(self.lanes, now, _local_now(), cfg.get("priority") or [],
                                  cfg.get("order") or [], int(cfg.get("daily_minutes") or 0),
                                  quest.parse_quiet(cfg.get("quiet") or ""), self._used_today(),
                                  self.blocked, fresh_first=bool(cfg.get("fresh_first")))
        except Exception:  # noqa: BLE001
            logger.exception("quest forecast failed")
            data = {}
        self._forecast = (time.monotonic(), data)
        return data


quest_manager = QuestManager()
