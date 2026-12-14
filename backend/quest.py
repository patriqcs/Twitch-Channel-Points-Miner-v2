# -*- coding: utf-8 -*-
"""Badge-Quests (Twitch Reward-Drops: Pokémon-Chat-Badges, GTA-VI-Ketten, …) — Logik.

Twitch zählt diese Badges NICHT über die klassischen `DropCampaign`/
`timeBasedDrops`, sondern über `DropsCampaign.rewardGroups` mit Tageszähler:
20 Minuten pro rollierendem 24-h-Fenster, an `repeatableTimes` Tagen, und nur
für die im Track ausgewählte Lane (`isAutoProgressable: false`). Jede Lane
(= ein Pokémon) führt ihr eigenes Fenster, deshalb lohnt die **Rotation**: ist
der Tag einer Lane voll, wird per `SetProgressionTrackSelection` die nächste
Lane ausgewählt und weitergeschaut. Sind alle Lanes für heute voll, wird
pausiert, bis das früheste Fenster abläuft.

Daneben gibt es Kampagnen OHNE Track/Lane (z. B. „GTAVI Launch Celebration":
60 Minuten pro 24-h-Fenster in der Kategorie GTA VI, an 6 Tagen, jede volle
Stunde bringt sofort ein Ketten-Badge, `isAutoProgressable: true`). Die zählen
ohne Lane-Auswahl; hier heißen sie „tracklos" und werden nur geschaut, nie
umgeschaltet. Gutschrift der Badges macht Twitch selbst (kein Abholen nötig,
geprüft 2026-11-22).

Dieses Modul enthält nur reine Logik (Parsen, Planen, Kanalwahl, Payload) und
die GQL-Texte. Netz, Thread und Zustand liegen in quest_manager.py.
"""
import base64
import json
import re as _re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from backend.models import AppSetting

# ---------------------------------------------------------------- Settings
ENABLED_KEY = "QUEST_ENABLED"
ACCOUNT_KEY = "QUEST_ACCOUNT"            # Username (Default: patriQcs)
PRIORITY_KEY = "QUEST_PRIORITY"          # Lane-Reihenfolge, Namen kommasepariert
POOL_KEY = "QUEST_POOL"                  # eigener Kanal-Pool (leer -> Tarn-Pool)
MAX_MINUTES_KEY = "QUEST_MAX_MINUTES"    # Deckel je Lane und Tag (Stall-Schutz)
STALL_MINUTES_KEY = "QUEST_STALL_MINUTES"  # ohne Fortschritt -> Lane heute sperren
# Freigaben (JSON-Listen). Regel siehe campaign_state().
CAMPAIGNS_ON_KEY = "QUEST_CAMPAIGNS_ON"    # Kampagnen-IDs: von Hand freigegeben
CAMPAIGNS_OFF_KEY = "QUEST_CAMPAIGNS_OFF"  # Kampagnen-IDs: von Hand abgeschaltet
AUTO_KEYS_KEY = "QUEST_AUTO_KEYS"          # Spiel-/Marken-Schlüssel: „immer farmen"
SEEN_KEY = "QUEST_CAMPAIGNS_SEEN"          # schon gemeldete Kampagnen-IDs
AUTO_NEW_KEY = "QUEST_AUTO_NEW"            # neue Kampagnen ohne Rückfrage farmen
AUTO_TYPES_KEY = "QUEST_AUTO_TYPES"        # JSON-Liste der Belohnungsarten dafür
AUTO_MAX_KEY = "QUEST_AUTO_MAX_MINUTES"    # Deckel: Schauminuten je Belohnung
AUTO_OPEN_KEY = "QUEST_AUTO_OPEN_CHESTS"   # Legendäre-Emote-Kisten selbst öffnen
DAILY_LIMIT_KEY = "QUEST_DAILY_MINUTES"    # Schauminuten pro Kalendertag (0 = kein Limit)
QUIET_KEY = "QUEST_QUIET"                  # Ruhezeit "HH:MM-HH:MM" (leer = keine)
ORDER_KEY = "QUEST_ORDER"                  # JSON-Liste Kampagnen-IDs: Reihenfolge von Hand
STREAK_RESCUE_KEY = "QUEST_STREAK_RESCUE"  # ausgesetzte Watch-Streaks retten
USAGE_KEY = "QUEST_DAY_USAGE"              # {"date": "YYYY-MM-DD", "minutes": n}
HUMANIZE_KEY = "QUEST_HUMANIZE"            # Sitzungen nicht auf die Minute beenden, Pausen
PRECHECK_KEY = "QUEST_PRECHECK"            # vor dem Schauen prüfen, ob der Kanal zählt
BUNDLE_KEY = "QUEST_BUNDLE"                # Kanal wählen, in dem mehrere Kampagnen zählen
FRESH_FIRST_KEY = "QUEST_FRESH_FIRST"      # Mehrtages-Belohnungen zuerst (Fenster sofort neu)
STREAK_CHANNELS_KEY = "QUEST_STREAK_CHANNELS"  # Kanäle mit Watch-Streak bevorzugen
STATE_KEY = "QUEST_STATE"                  # Sperren/Stillstände (übersteht Neustarts)
HISTORY_KEY = "QUEST_HISTORY"              # wann welches Abzeichen/Emote dazukam
SUB_MEASURE_KEY = "QUEST_SUB_MEASURE"      # Sub-Zähler und Messungen (sub_observe)
LOG_KEY = "QUEST_LOG"                      # Verlauf im Tab (übersteht Neustarts)
JUST_CHATTING = "509658"

DEFAULT_ACCOUNT = "patriQcs"
DEFAULT_MAX_MINUTES = 35
DEFAULT_STALL_MINUTES = 8
REWARD_TYPES = ("badge", "emote", "chest", "code", "item")
# Spielgegenstände: Verknüpfung des Spielkontos steht nur in den Kampagnen-Details.
GQL_CAMPAIGN_LINK = (
    "query NewAllCampaignsCampaignDetails($campaignID: ID!) { dropsCampaign(id: $campaignID) { "
    "id rewardGroups { id rewards { id distributionType isAccountConnected accountLinkURL } } } }"
)
# Fertig geschaute Spielgegenstände einlösen (Status CLAIMABLE).
GQL_CLAIM = (
    "mutation DropsPage_ClaimDropRewards($input: ClaimDropRewardsInput!) { "
    "claimDropRewards(input: $input) { status isUserAccountConnected error { code message } } }"
)
GQL_WATCH_STREAKS = (
    "query CheckoutWatchStreaks { batchGetWatchStreaks { channel { id displayName name "
    "stream { id } } value isSuspended state expiresAt achievedAt } }"
)
GQL_SELECT_BADGE = (
    "mutation ChatSettings_SelectGlobalBadge($input: SelectGlobalBadgeInput!) { "
    "selectGlobalBadge(input: $input) { user { id selectedBadge { id setID version } } } }"
)
GQL_DESELECT_BADGE = (
    "mutation ChatSettings_DeselectGlobalBadge { deselectGlobalBadge { "
    "user { id selectedBadge { id setID version } } } }"
)
DEFAULT_AUTO_TYPES = ["badge", "emote", "chest"]
DEFAULT_AUTO_MAX = 240
DEFAULT_DAILY_LIMIT = 300
DEFAULT_QUIET = "02:00-08:00"
STREAK_RESCUE_MINUTES = 12   # so lange schaut das Modul einen Kanal, um den Streak zu halten

GERMAN_NAMES = {
    "pichu": "Pichu", "pikachu": "Pikachu", "raichu": "Raichu",
    "bulbasaur": "Bisasam", "ivysaur": "Bisaknosp", "venusaur": "Bisaflor",
    "charmander": "Glumanda", "charmeleon": "Glutexo", "charizard": "Glurak",
    "squirtle": "Shiggy", "wartortle": "Schillok", "blastoise": "Turtok",
    "gastly": "Nebulak", "haunter": "Alpollo", "gengar": "Gengar",
    "piplup": "Plinfa", "prinplup": "Pliprin", "empoleon": "Impoleon",
    "psyduck": "Enton", "golduck": "Entoron",
    "slowpoke": "Flegmon", "slowbro": "Lahmus",
    "munchlax": "Mampfaxo", "snorlax": "Relaxo",
}

# Entwicklung -> Vorstufe (Twitch-setIDs). Twitch liefert die Vorbedingung nicht
# als Feld (nur „erfüllt ja/nein"), deshalb steht die Kette hier von Hand.
EVOLVES_FROM = {
    "pikachu": "pichu", "raichu": "pikachu",
    "ivysaur": "bulbasaur", "venusaur": "ivysaur",
    "charmeleon": "charmander", "charizard": "charmeleon",
    "wartortle": "squirtle", "blastoise": "wartortle",
    "haunter": "gastly", "gengar": "haunter",
    "prinplup": "piplup", "empoleon": "prinplup",
    "golduck": "psyduck", "slowbro": "slowpoke", "snorlax": "munchlax",
}


def german_name(name: str) -> str:
    return GERMAN_NAMES.get((name or "").strip().lower(), name)


def parse_priority(raw: str) -> list:
    out = []
    for part in (raw or "").replace("\n", ",").split(","):
        p = part.strip().lower()
        if p and p not in out:
            out.append(p)
    return out


def _get(session: Session, key: str, default=None):
    s = session.get(AppSetting, key)
    return s.value if s is not None else default


def set_setting(session: Session, key: str, value: str) -> None:
    s = session.get(AppSetting, key)
    if s is None:
        session.add(AppSetting(key=key, value=value))
    else:
        s.value = value
        session.add(s)


def get_list(session: Session, key: str) -> list:
    try:
        v = json.loads(_get(session, key, "[]") or "[]")
    except ValueError:
        return []
    return [str(x) for x in v] if isinstance(v, list) else []


def set_list(session: Session, key: str, values) -> None:
    set_setting(session, key, json.dumps(sorted({str(v) for v in values})))


def toggle_in_list(session: Session, key: str, value: str, present: bool) -> None:
    cur = set(get_list(session, key))
    (cur.add if present else cur.discard)(value)
    set_list(session, key, cur)


def _as_int(v, default, lo, hi):
    try:
        return max(lo, min(hi, int(float(v))))
    except (TypeError, ValueError):
        return default


_TRUE = ("1", "true", "yes", "on")


def get_config(session: Session) -> dict:
    # Eine Abfrage für alle Einstellungen: der Manager liest sie in jedem Tick.
    vals = {row.key: row.value for row in session.exec(
        select(AppSetting).where(AppSetting.key.startswith("QUEST_")))}

    def flag(key: str, default: bool) -> bool:
        v = vals.get(key)
        return default if v is None else (v or "").strip().lower() in _TRUE

    def items(key: str) -> list:
        try:
            v = json.loads(vals.get(key) or "[]")
        except ValueError:
            return []
        return [str(x) for x in v] if isinstance(v, list) else []

    def number(key: str, default: int, lo: int, hi: int) -> int:
        return _as_int(vals.get(key, default), default, lo, hi)

    return {
        "enabled": (vals.get(ENABLED_KEY) or "0").strip().lower() in _TRUE,
        "account": (vals.get(ACCOUNT_KEY) or DEFAULT_ACCOUNT).strip(),
        "priority": parse_priority(vals.get(PRIORITY_KEY) or ""),
        "priority_raw": vals.get(PRIORITY_KEY) or "",
        "pool": parse_priority(vals.get(POOL_KEY) or ""),
        "pool_raw": vals.get(POOL_KEY) or "",
        "max_minutes": number(MAX_MINUTES_KEY, DEFAULT_MAX_MINUTES, 20, 180),
        "stall_minutes": number(STALL_MINUTES_KEY, DEFAULT_STALL_MINUTES, 3, 60),
        "campaigns_on": items(CAMPAIGNS_ON_KEY),
        "campaigns_off": items(CAMPAIGNS_OFF_KEY),
        "auto_keys": items(AUTO_KEYS_KEY),
        "auto_new": (vals.get(AUTO_NEW_KEY) or "1").strip().lower() in _TRUE,
        # Nichts gespeichert -> Standardarten; eine gespeicherte leere Liste bleibt leer.
        "auto_types": ([t for t in items(AUTO_TYPES_KEY) if t in REWARD_TYPES]
                       if AUTO_TYPES_KEY in vals else list(DEFAULT_AUTO_TYPES)),
        "auto_max_minutes": number(AUTO_MAX_KEY, DEFAULT_AUTO_MAX, 15, 3000),
        "auto_open": flag(AUTO_OPEN_KEY, True),
        "daily_minutes": number(DAILY_LIMIT_KEY, DEFAULT_DAILY_LIMIT, 0, 1440),
        # Gespeichertes "" heißt: keine Ruhezeit.
        "quiet": vals.get(QUIET_KEY, DEFAULT_QUIET) or "",
        "order": items(ORDER_KEY),
        "streak_rescue": flag(STREAK_RESCUE_KEY, True),
        "humanize": flag(HUMANIZE_KEY, True),
        "precheck": flag(PRECHECK_KEY, True),
        "bundle": flag(BUNDLE_KEY, True),
        "fresh_first": flag(FRESH_FIRST_KEY, True),
        "streak_channels": flag(STREAK_CHANNELS_KEY, True),
    }


# ---------------------------------------------------------------- GQL texts
# Volltext-Queries (aus den Twitch-Web-Bundles rekonstruiert). Volltext statt
# persisted hash, damit eine APQ-Rotation uns nicht trifft.
_FRAG_REWARDS = (
    "fragment questRewards on DropsReward { id name thumbnailURL distributionType "
    "dropDetail { badge { id setID } } "
    "pool { id rewards { id name thumbnailURL dropDetail { badge { id setID } } } } }"
)
_FRAG_GROUPS = (
    "fragment questCampaign on DropsCampaign { id status name brandName description "
    "detailsURL imageURL startAt endAt rewardGroups { id name track lane "
    "progressCriteria { requirementType requirements { minutesWatched subs } "
    "isRepeatable isAutoProgressable repeatableConfig { repeatableTimes "
    "resetIntervalSeconds shouldCompleteAllRepeatsToEarn } "
    "categories { id displayName } channels { id } } "
    "self { status currentMinutesWatched currentSubs grantCount nextEligibleAt "
    "currentWindow { startedAt expiresAt } hasPreconditionsMet "
    "earnedReward { id name thumbnailURL } } rewards { ...questRewards } } }"
)
GQL_INVENTORY = (
    "query ViewerRewardDropInventory { currentUser { id inventory { "
    "viewerRewardDropCampaignsInProgress { ...questCampaign } } } } "
    + _FRAG_GROUPS + " " + _FRAG_REWARDS
)
GQL_CHANNEL_PROGRESS = (
    "query DropChannelCampaignsProgress($channelID: ID!) { "
    "channelDropCampaignsProgress(channelID: $channelID) { ...questCampaign } } "
    + _FRAG_GROUPS + " " + _FRAG_REWARDS
)
# Alle laufenden und angekündigten Kampagnen (auch nicht begonnene). Achtung:
# `self` ist hier ein Platzhalter (immer 0 Minuten, Vorbedingung erfüllt) und
# sagt nichts über den echten Fortschritt -> nur zum Entdecken und Anstoßen.
GQL_DISCOVERY = (
    "query NewAllCampaignsPage { dropsCampaigns(includeUpcoming: true) { ...questCampaign "
    "game { id displayName } } } " + _FRAG_GROUPS + " " + _FRAG_REWARDS
)
GQL_TRACK_SELECTIONS = (
    "query ProgressionTrackSelections($tracks: [ID!]!) { "
    "trackSelections(tracks: $tracks) { id track lane } }"
)
GQL_SET_TRACK = (
    "mutation SetProgressionTrackSelection($input: SetTrackSelectionInput!) { "
    "setTrackSelection(input: $input) { error } }"
)
GQL_OWNED_BADGES = (
    "query PokemonOwnedBadges { currentUser { id selectedBadge { id setID version } "
    "availableBadges { id setID version title imageURL(size: QUADRUPLE) } } }"
)
# Legendäre Emotes (seit 2026-12-09, intern „Emote Leveling"): Sammlung und
# ungeöffnete Kisten. Aus den Web-Bundles rekonstruiert (2026-12-12).
GQL_LEGENDARY = (
    "query LegendaryEmoteSeason($channelID: ID) { legendaryEmoteSeason(channelID: $channelID) { "
    "id campaign { id name } emotePool { tier isOwned emote { id token } } "
    "userProgress { chestInventory { chestType unopenedCount } } } }"
)
GQL_OPEN_CHESTS = (
    "mutation EmoteLevelingOpenChests($input: OpenChestsInput!) { "
    "openChests(input: $input) { txnID error { code message } } }"
)
GQL_STREAM_INFO = (
    "query VideoPlayerStreamInfoOverlayChannel($channel: String!) { "
    "user(login: $channel) { id broadcastSettings { id title game { id name displayName } } "
    "stream { id viewersCount game { id displayName } } } }"
)
# Verzeichnis-Fallback: größte Live-Streams einer Kategorie (bevorzugt deutsch),
# falls im Kanal-Pool gerade niemand in einer zählenden Kategorie live ist.
GQL_DIRECTORY = (
    "query QuestDirectory($id: ID!, $langs: [String!], $filters: [SystemFilter!]) { "
    "game(id: $id) { id displayName streams(first: 15, options: {sort: VIEWER_COUNT, "
    "languages: $langs, systemFilters: $filters}) { edges { node { "
    "id viewersCount language broadcaster { id login displayName } game { id displayName } } } } } }"
)
GQL_PLAYBACK_TOKEN = (
    "query PlaybackAccessToken($login: String!, $isLive: Boolean!, $vodID: ID!, "
    "$isVod: Boolean!, $playerType: String!) { "
    "streamPlaybackAccessToken(channelName: $login, params: {platform: \"web\", "
    "playerBackend: \"mediaplayer\", playerType: $playerType}) @include(if: $isLive) "
    "{ value signature } "
    "videoPlaybackAccessToken(id: $vodID, params: {platform: \"web\", "
    "playerBackend: \"mediaplayer\", playerType: $playerType}) @include(if: $isVod) "
    "{ value signature } }"
)


# ---------------------------------------------------------------- model
def _parse_dt(s):
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def from_iso(value) -> "datetime | None":
    """Zeitstempel, den das Modul selbst gespeichert hat (isoformat mit Zeitzone).
    `_parse_dt` kennt nur Twitchs Schreibweise."""
    try:
        t = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo is not None else t.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------ Verlauf
# Zeilen des Verlaufs: "JJJJ-MM-TT HH:MM:SS Text" (Ortszeit). Er steht in der
# Datenbank und reicht deshalb über mehrere Tage.
_LOG_DATED = _re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (.*)$", _re.S)


def merge_log(stored, current: list) -> list:
    """Gespeicherter Verlauf zuerst, dann was seit dem Start dazukam. Was schon
    gespeichert ist, kommt nicht doppelt: beim Nachladen reicht der alte Manager
    seine Zeilen an den neuen weiter. Unlesbares (kein Text, keine Liste) fällt weg."""
    old = [line for line in stored if isinstance(line, str)] if isinstance(stored, list) else []
    known = set(old)
    return old + [line for line in current if line not in known]


def log_view(lines: list, now: datetime) -> list:
    """Verlauf für die Anzeige: heutige Zeilen nur mit Uhrzeit, ältere mit Datum.
    Zeilen ohne Datum (aus der Zeit vor dem Speichern) bleiben, wie sie sind."""
    today = now.strftime("%Y-%m-%d")
    out = []
    for line in lines:
        m = _LOG_DATED.match(line)
        if not m:
            out.append(line)
        elif line.startswith(today + " "):
            out.append(m.group(4))
        else:
            out.append(f"{m.group(3)}.{m.group(2)}. {m.group(4)}")
    return out


@dataclass
class Lane:
    """Eine rewardGroup mit WATCH-Kriterium = ein verdienbares Pokémon."""
    group_id: str
    name: str
    track: str
    lane: str
    campaign_id: str
    campaign_name: str
    campaign_end: "datetime | None"
    required_minutes: int = 20
    repeat_times: int = 3
    reset_seconds: int = 86400
    status: str = ""
    minutes: int = 0
    grants: int = 0
    window_start: "datetime | None" = None
    window_end: "datetime | None" = None
    next_eligible: "datetime | None" = None
    preconditions_met: bool = False
    earned: bool = False
    categories: set = field(default_factory=set)
    category_names: list = field(default_factory=list)
    thumbnail: str = ""
    badge_set: str = ""
    pool: list = field(default_factory=list)   # [{name, thumbnail, badge_set}] bei Truhen
    seed: bool = False      # aus der Kampagnenliste, noch nicht im Inventar (Fortschritt unbekannt)
    enabled: bool = True    # False = Kampagne von Hand abgeschaltet
    checked: bool = True    # False = Seed, dessen echter Stand noch nicht geprüft ist
    locked: bool = False    # Twitch führt die Gruppe für den Account (noch) nicht

    @property
    def key(self) -> str:
        """Eindeutiger Schlüssel für Sperren/Zähler: Lane-ID, tracklos die Gruppen-ID."""
        return self.lane or self.group_id

    @property
    def trackless(self) -> bool:
        return not (self.track and self.lane)

    def to_dict(self) -> dict:
        iso = lambda d: d.isoformat() if d else None  # noqa: E731
        return {
            "group_id": self.group_id, "name": self.name,
            "name_de": german_name(self.name), "track": self.track,
            "lane": self.lane, "campaign_id": self.campaign_id,
            "campaign_name": self.campaign_name, "campaign_end": iso(self.campaign_end),
            "required_minutes": self.required_minutes, "repeat_times": self.repeat_times,
            "status": self.status, "minutes": self.minutes, "grants": self.grants,
            "window_start": iso(self.window_start), "window_end": iso(self.window_end),
            "next_eligible": iso(self.next_eligible),
            "preconditions_met": self.preconditions_met, "earned": self.earned,
            "done": lane_done(self), "categories": sorted(self.categories),
            "category_names": self.category_names, "thumbnail": self.thumbnail,
            "badge_set": self.badge_set, "key": self.key,
            "trackless": self.trackless, "pool": list(self.pool),
            "seed": self.seed, "enabled": self.enabled,
            "checked": self.checked, "locked": self.locked,
        }


def parse_campaigns(data: dict, now: "datetime | None" = None,
                    extra: "list | None" = None, seeds: "list | None" = None) -> list:
    """`ViewerRewardDropInventory`-Antwort -> Lanes (nur WATCH-Gruppen aktiver Kampagnen).

    Twitch lässt abgelaufene Kampagnen (status EXPIRED, endAt vorbei) noch im
    Inventar stehen; die fliegen hier raus, damit sie weder geplant noch angezeigt werden.

    extra: Kampagnen aus `DropChannelCampaignsProgress` eines Kanals. Das Inventar
    zeigt nur begonnene Gruppen; Abschluss-Belohnungen (z. B. „Ultimate Reward" =
    Golden Iguana) stehen nur dort. Übernommen werden daraus nur zusätzliche
    Gruppen von Kampagnen, die schon im Inventar sind.

    seeds: freigegebene Kampagnen aus der Kampagnenliste (`GQL_DISCOVERY`). Sie
    werden genommen, solange die Kampagne im Inventar noch fehlt, damit das Modul
    sie anstoßen kann. Steht die Kampagne im Inventar, gilt für Gruppen ohne
    Lane-Auswahl nur der Stand von dort. Linien-Gruppen (Entoron neben Pliprin)
    führt das Inventar aber erst, wenn ihre Linie gewählt wurde – die kommen
    weiter aus der Liste, sonst würde das Modul sie nie wählen."""
    now = now or datetime.now(timezone.utc)
    lanes = []
    seen_groups = set()
    known_campaigns = set()
    inv = ((data or {}).get("currentUser") or {}).get("inventory") or {}
    in_inventory = inv.get("viewerRewardDropCampaignsInProgress") or []
    inventory_ids = {c.get("id") for c in in_inventory}
    sources = [(c, "inv") for c in in_inventory]
    sources += [(c, "extra") for c in extra or []]
    sources += [(c, "seed") for c in seeds or []]
    for camp, kind in sources:
        is_extra = kind == "extra"
        if (camp.get("status") or "").upper() == "EXPIRED":
            continue
        end = _parse_dt(camp.get("endAt"))
        if end is not None and end <= now:
            continue
        if is_extra and camp.get("id") not in known_campaigns:
            continue
        for g in camp.get("rewardGroups") or []:
            if g.get("id") in seen_groups:
                continue
            if kind == "seed" and not _seedable(camp, g, now):
                continue
            if kind == "seed" and camp.get("id") in inventory_ids and not g.get("track"):
                continue
            lane = _lane_from_group(camp, g)
            if lane is not None:
                lane.seed = kind == "seed"
                lane.checked = kind != "seed"
                seen_groups.add(g.get("id"))
                known_campaigns.add(camp.get("id"))
                lanes.append(lane)
    return lanes


def _twitch_reward(g: dict) -> bool:
    """Belohnung kommt beim Account an: liegt bei Twitch selbst (Abzeichen, Emote,
    Truhe) oder ist ein Spielgegenstand, dessen Spielkonto verknüpft ist
    (`isAccountConnected`, wird vom Manager aus den Kampagnen-Details nachgetragen)."""
    return any((r.get("distributionType") or "").upper() != "DIRECT_ENTITLEMENT"
               or r.get("isAccountConnected") for r in g.get("rewards") or [])


def set_connected(camp: dict, connected: dict) -> None:
    """Verknüpfungsstand (reward_id -> {"connected", "url"}) in die Rohdaten eintragen."""
    for g in camp.get("rewardGroups") or []:
        for r in g.get("rewards") or []:
            info = connected.get(r.get("id"))
            if info is not None:
                r["isAccountConnected"] = bool(info.get("connected"))
                r["accountLinkURL"] = info.get("url") or ""


def _seedable(camp: dict, g: dict, now: datetime) -> bool:
    """Darf eine Gruppe aus der Kampagnenliste angestoßen werden?"""
    start = _parse_dt(camp.get("startAt"))
    if start is not None and start > now:
        return False
    return _startable(g)


def _startable(g: dict) -> bool:
    """Kann das Modul diese Gruppe von sich aus beginnen?"""
    if not _twitch_reward(g):
        return False
    # Ohne Lane und ohne Auto-Fortschritt: Abschluss-Belohnung mit Vorbedingung
    # (Golden Iguana) oder Auswahl-Kampagne ohne Lane (Pokémon Night Out) -- die
    # Liste zeigt die Vorbedingung nicht ehrlich an, und wählen können wir dort nichts.
    pc = g.get("progressCriteria") or {}
    if (not g.get("track") or not g.get("lane")) and not pc.get("isAutoProgressable"):
        return False
    return True


def campaign_auto_key(camp: dict) -> tuple:
    """(Schlüssel, Anzeigename) für „dieses Spiel immer farmen": Spiel der Kampagne,
    sonst die einzige Kategorie, sonst die Marke. ("", "") = keine Dauerfreigabe möglich."""
    game = camp.get("game") or {}
    if game.get("id"):
        return f"g:{game['id']}", game.get("displayName") or ""
    cats = {}
    for g in camp.get("rewardGroups") or []:
        for c in (g.get("progressCriteria") or {}).get("categories") or []:
            if c.get("id"):
                cats[str(c["id"])] = c.get("displayName") or ""
    if len(cats) == 1:
        cid, name = next(iter(cats.items()))
        return f"g:{cid}", name
    brand = (camp.get("brandName") or "").strip()
    if brand:
        return f"b:{brand.lower()}", brand
    return "", ""


def campaign_decision(campaign_id: str, auto_key: str, in_inventory: bool, cfg: dict,
                      camp: "dict | None" = None) -> tuple:
    """(Zustand, Grund). Zustand on | off | new; Grund hand | spiel | begonnen | auto | "".

    Abschalten von Hand gewinnt; sonst zählt Freigabe von Hand, Dauerfreigabe des
    Spiels oder dass die Kampagne schon begonnen wurde. Als Letztes greift die
    Auto-Freigabe neuer Kampagnen (`camp` = Eintrag aus parse_discovery)."""
    if campaign_id in (cfg.get("campaigns_off") or []):
        return "off", "hand"
    if campaign_id in (cfg.get("campaigns_on") or []):
        return "on", "hand"
    if auto_key and auto_key in (cfg.get("auto_keys") or []):
        return "on", "spiel"
    if in_inventory:
        return "on", "begonnen"
    if camp is not None and auto_eligible(camp, cfg):
        return "on", "auto"
    return "new", ""


def campaign_state(campaign_id: str, auto_key: str, in_inventory: bool, cfg: dict,
                   camp: "dict | None" = None) -> str:
    return campaign_decision(campaign_id, auto_key, in_inventory, cfg, camp)[0]


def auto_eligible(camp: dict, cfg: dict) -> bool:
    """Darf eine neue Kampagne ohne Rückfrage gefarmt werden? Nur wenn reines
    Zuschauen reicht, die Belohnungsart freigegeben ist und keine Belohnung mehr
    Schauzeit verlangt als der Deckel."""
    if not cfg.get("auto_new") or not camp.get("startable"):
        return False
    if not set(camp.get("auto_types") or []) & set(cfg.get("auto_types") or []):
        return False
    return int(camp.get("max_group_minutes") or 0) <= int(cfg.get("auto_max_minutes") or 0)


def reward_type(reward: dict) -> str:
    """Twitch-distributionType -> badge | emote | chest | code | item | other."""
    return {"BADGE": "badge", "EMOTE": "emote", "POOL": "chest", "CODE": "code",
            "DIRECT_ENTITLEMENT": "item"}.get((reward.get("distributionType") or "").upper(), "other")


def requirement_text(kind: str, minutes: int, repeat: int, subs: int) -> str:
    if kind == "watch":
        if repeat > 1:
            return f"{minutes} min zuschauen an {repeat} Tagen"
        return f"{minutes} min zuschauen"
    if kind == "sub":
        return f"{subs} Sub{'s' if subs != 1 else ''} (neu oder verschenkt)"
    if kind == "event_triggered":
        return "Ereignis im Stream"
    return kind or "unbekannt"


def _describe_group(camp: dict, g: dict) -> dict:
    """Eine rewardGroup in Anzeigeform: Bedingung, Belohnungen, ob anstoßbar."""
    pc = g.get("progressCriteria") or {}
    req = pc.get("requirements") or {}
    rc = pc.get("repeatableConfig") or {}
    kind = (pc.get("requirementType") or "").lower()
    cats = [c for c in (pc.get("categories") or []) if c.get("id")]
    minutes = int(req.get("minutesWatched") or 0)
    repeat = int(rc.get("repeatableTimes") or 1)
    subs = int(req.get("subs") or 0)
    rewards = []
    thumb = ""
    for r in g.get("rewards") or []:
        thumb = thumb or (r.get("thumbnailURL") or "")
        rewards.append({
            "name": r.get("name") or "", "type": reward_type(r),
            "thumbnail": r.get("thumbnailURL") or "",
            "badge_set": ((r.get("dropDetail") or {}).get("badge") or {}).get("setID") or "",
            # None = unbekannt (noch nicht geprüft); nur bei Spielgegenständen von Belang
            "connected": r.get("isAccountConnected"), "link_url": r.get("accountLinkURL") or "",
            "pool": [{"name": pr.get("name") or "", "thumbnail": pr.get("thumbnailURL") or "",
                      "badge_set": ((pr.get("dropDetail") or {}).get("badge") or {}).get("setID") or ""}
                     for pr in ((r.get("pool") or {}).get("rewards") or [])],
        })
    name = g.get("name") or (rewards[0]["name"] if rewards else "") or camp.get("name") or ""
    return {
        "id": g.get("id") or "", "name": name, "name_de": german_name(name), "kind": kind,
        "minutes": minutes, "repeat": repeat, "subs": subs,
        "requirement": requirement_text(kind, minutes, repeat, subs),
        "thumbnail": thumb, "rewards": rewards,
        "types": sorted({r["type"] for r in rewards}),
        "categories": [c.get("displayName") or "" for c in cats[:3]],
        "category_count": len(cats),
        "category_ids": sorted(str(c["id"]) for c in cats),
        "category_map": {str(c["id"]): c.get("displayName") or "" for c in cats},
        "channel_bound": bool(pc.get("channels")),
        "track": g.get("track") or "", "lane": g.get("lane") or "",
        "needs_selection": bool(g.get("track")) and not pc.get("isAutoProgressable"),
        "startable": kind == "watch" and bool(minutes) and bool(cats) and _startable(g),
    }


def group_badge_sets(group: dict) -> set:
    out = set()
    for r in group.get("rewards") or []:
        out.add(r.get("badge_set") or "")
        out |= {p.get("badge_set") or "" for p in r.get("pool") or []}
    out.discard("")
    return out


def parse_discovery(data: dict, now: "datetime | None" = None) -> list:
    """`GQL_DISCOVERY`-Antwort -> ALLE laufenden und angekündigten Kampagnen mit
    ihren Gruppen (Bedingung + Belohnungen). `startable` sagt, ob das Modul die
    Kampagne von sich aus farmen kann: Schau-Gruppe mit Kategorie, deren Belohnung
    bei Twitch liegt. Spielgegenstände (brauchen ein verknüpftes Spielkonto) und
    Sub-Belohnungen werden nur angezeigt."""
    now = now or datetime.now(timezone.utc)
    out = [c for c in (describe_campaign(camp, now)
                       for camp in (data or {}).get("dropsCampaigns") or []) if c]
    out.sort(key=lambda c: c["end"] or "9999")
    return out


def describe_campaign(camp: dict, now: datetime) -> "dict | None":
    """Eine Kampagne der Liste in Anzeigeform; None = abgelaufen oder ohne Belohnung."""
    if (camp.get("status") or "").upper() == "EXPIRED":
        return None
    end = _parse_dt(camp.get("endAt"))
    if end is not None and end <= now:
        return None
    groups = [_describe_group(camp, g) for g in camp.get("rewardGroups") or []]
    groups = [g for g in groups if g["rewards"]]
    if not groups:
        return None
    can = [g for g in groups if g["startable"]]
    badge_sets = set()
    for g in groups:
        if g["kind"] == "watch":
            badge_sets |= group_badge_sets(g)
    key, label = campaign_auto_key(camp)
    start = _parse_dt(camp.get("startAt"))
    return {
        "id": camp.get("id") or "", "name": (camp.get("name") or "").strip(),
        "brand": (camp.get("brandName") or "").strip(),
        "game": ((camp.get("game") or {}).get("displayName") or ""),
        "image": camp.get("imageURL") or "",
        "description": (camp.get("description") or "").strip(),
        "details_url": camp.get("detailsURL") or "",
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
        "upcoming": bool(start and start > now),
        "auto_key": key, "auto_label": label,
        "groups": groups, "startable": bool(can),
        "types": sorted({t for g in groups for t in g["types"]}),
        "auto_types": sorted({t for g in can for t in g["types"]}),
        "max_group_minutes": max((g["minutes"] * g["repeat"] for g in can), default=0),
        "badge_sets": sorted(badge_sets), "raw": camp,
    }


# ---------------------------------------------------------------- availability
def parse_availability(campaigns: "list | None") -> dict:
    """`DropChannelCampaignsProgress` -> group_id -> {"locked", "self"}.

    Anders als die Kampagnenliste zeigt der Kanal-Fortschritt den echten Stand:
    `self` fehlt (null), solange die Vorbedingung nicht erfüllt ist (Alpollo ohne
    Nebulak); fertige Gruppen stehen als CLAIMED drin. Gruppen, die der Account
    gar nicht verdienen kann, fehlen ganz (das wertet der Aufrufer)."""
    out = {}
    for camp in campaigns or []:
        for g in camp.get("rewardGroups") or []:
            me = g.get("self")
            locked = me is None or not me.get("hasPreconditionsMet")
            out[g.get("id") or ""] = {"locked": locked, "self": me}
    out.pop("", None)
    return out


def _read_self(lane: Lane, me: dict) -> None:
    win = me.get("currentWindow") or {}
    lane.status = me.get("status") or ""
    lane.minutes = int(me.get("currentMinutesWatched") or 0)
    lane.grants = int(me.get("grantCount") or 0)
    lane.window_start = _parse_dt(win.get("startedAt"))
    lane.window_end = _parse_dt(win.get("expiresAt"))
    lane.next_eligible = _parse_dt(me.get("nextEligibleAt"))
    lane.preconditions_met = bool(me.get("hasPreconditionsMet"))
    lane.earned = bool(me.get("earnedReward"))


def apply_availability(lanes: list, avail: dict) -> None:
    """Echten Stand auf Seed-Lanes legen (deren `self` aus der Liste ist ein Platzhalter)."""
    for lane in lanes:
        if not lane.seed:
            continue
        info = avail.get(lane.group_id)
        if info is None:
            lane.checked = False
            continue
        lane.checked = True
        lane.locked = bool(info.get("locked"))
        if lane.locked:
            lane.preconditions_met = False
        elif info.get("self"):
            _read_self(lane, info["self"])


def group_from_lane(lane: Lane) -> dict:
    """Anzeige-Gruppe für eine Lane, deren Kampagne die Liste nicht (mehr) führt."""
    kind = "chest" if lane.pool else "badge"
    return {
        "id": lane.group_id, "name": lane.name, "name_de": german_name(lane.name),
        "kind": "watch", "minutes": lane.required_minutes, "repeat": lane.repeat_times,
        "subs": 0, "requirement": requirement_text("watch", lane.required_minutes,
                                                   lane.repeat_times, 0),
        "thumbnail": lane.thumbnail,
        "rewards": [{"name": lane.name, "type": kind, "thumbnail": lane.thumbnail,
                     "badge_set": lane.badge_set, "pool": list(lane.pool)}],
        "types": [kind], "categories": lane.category_names[:3],
        "category_count": len(lane.category_names), "category_ids": sorted(lane.categories),
        "channel_bound": False, "track": lane.track, "lane": lane.lane,
        "needs_selection": not lane.trackless, "startable": True,
    }


TIER_ORDER = ["UNCOMMON", "RARE", "EPIC", "DIVINE"]


def parse_legendary(data: dict) -> "dict | None":
    """`LegendaryEmoteSeason` -> {name, pool, chests} oder None, wenn es für den
    Account keine Saison gibt (Funktion nicht freigeschaltet)."""
    season = (data or {}).get("legendaryEmoteSeason") or {}
    if not season.get("campaign"):
        return None
    pool = []
    for e in season.get("emotePool") or []:
        em = e.get("emote") or {}
        if not em.get("id"):
            continue
        pool.append({
            "token": em.get("token") or "", "tier": (e.get("tier") or "UNKNOWN").upper(),
            "owned": bool(e.get("isOwned")),
            "image": f"https://static-cdn.jtvnw.net/emoticons/v2/{em['id']}/default/dark/2.0",
        })
    rank = {t: i for i, t in enumerate(TIER_ORDER)}
    pool.sort(key=lambda x: (rank.get(x["tier"], 9), x["token"]))
    chests = {"free": 0, "paid": 0, "ftue": 0}
    for c in ((season.get("userProgress") or {}).get("chestInventory") or []):
        k = (c.get("chestType") or "").lower()
        if k in chests:
            chests[k] = int(c.get("unopenedCount") or 0)
    return {"name": (season.get("campaign") or {}).get("name") or "Legendary Emotes",
            "pool": pool, "chests": chests}


def parse_streaks(data: dict) -> list:
    """`batchGetWatchStreaks` -> [{channel_id, login, name, value, state, suspended,
    expires_at, achieved_at, live}], ausgesetzte zuerst, dann nach Länge."""
    out = []
    for s in (data or {}).get("batchGetWatchStreaks") or []:
        ch = (s or {}).get("channel") or {}
        if not ch.get("id"):
            continue
        state = (s.get("state") or "").upper()
        out.append({
            "channel_id": str(ch["id"]), "login": (ch.get("name") or "").lower(),
            "name": ch.get("displayName") or ch.get("name") or "",
            "value": int(s.get("value") or 0), "state": state,
            "suspended": bool(s.get("isSuspended")) or state == "SUSPENDED",
            "expires_at": s.get("expiresAt"), "achieved_at": s.get("achievedAt"),
            "live": bool(ch.get("stream")),
        })
    out.sort(key=lambda x: (not x["suspended"], -x["value"]))
    return out


def streak_to_rescue(streaks: list, tried: "set | None" = None):
    """Der längste ausgesetzte Streak, dessen Kanal gerade live ist (und der in
    dieser Runde noch nicht versucht wurde)."""
    tried = tried or set()
    for s in streaks:
        if s["suspended"] and s["live"] and s["login"] and s["channel_id"] not in tried:
            return s
    return None


def prerequisite_set(group: dict) -> str:
    """setID des Abzeichens, das für diese Gruppe schon im Besitz sein muss ("" = unbekannt/keins)."""
    for s in sorted(group_badge_sets(group)):
        if s in EVOLVES_FROM:
            return EVOLVES_FROM[s]
    return ""


def reward_sources(campaigns: list) -> dict:
    """setID -> [{campaign, group, requirement, kind}]: wo ein Abzeichen herkommt.
    Je Gruppenname und Bedingungsart nur die günstigste Variante (1 Sub statt 1/2/3)."""
    best = {}
    for c in campaigns:
        for g in c["groups"]:
            cost = g["subs"] if g["kind"] == "sub" else g["minutes"] * g["repeat"]
            src = {"campaign": c["name"], "group": g["name"], "kind": g["kind"],
                   "requirement": g["requirement"]}
            for s in group_badge_sets(g):
                key = (s, g["name"], g["kind"])
                if key not in best or cost < best[key][0]:
                    best[key] = (cost, src)
    out = {}
    for (s, _, _), (_, src) in best.items():
        out.setdefault(s, []).append(src)
    return out


def group_view(g: dict, lane: "dict | None", info: "dict | None", owned: set,
               watching: bool) -> dict:
    """Zustand einer Gruppe für die Oberfläche.

    done | running | waiting | ready | locked | sub | item | manual"""
    sets = group_badge_sets(g)
    me = (info or {}).get("self") or {}
    minutes = lane["minutes"] if lane else int(me.get("currentMinutesWatched") or 0)
    grants = lane["grants"] if lane else int(me.get("grantCount") or 0)
    done = bool(lane and lane["done"]) or bool(sets and sets <= owned) \
        or (me.get("status") or "").upper() == "CLAIMED" or bool(me.get("earnedReward"))
    locked = bool(lane and lane.get("locked")) or bool(info and info.get("locked"))
    if lane and not lane.get("seed") and not lane.get("preconditions_met"):
        locked = True
    if done:
        state = "done"
    elif watching:
        state = "running"
    elif g["kind"] != "watch":
        state = "sub" if g["kind"] == "sub" else "manual"
    elif g["types"] == ["item"] and not g["startable"] and not lane:
        state = "item"
    elif locked:
        state = "locked"
    elif lane and (lane.get("day_complete") or lane.get("blocked_until")):
        state = "waiting"
    elif g["startable"] or lane:
        state = "ready"
    else:
        state = "manual"
    # absent: Twitch führt die Gruppe für den Account gar nicht (Region, Kontingent,
    # fehlende Vorstufe) -- anders als "Vorbedingung nicht erfüllt" (self fehlt).
    # nochannel: kein gefragter Live-Kanal führte die Kampagne; das sagt nichts über
    # den Account und wird alle 30 Minuten neu geprüft.
    return {"state": state, "watched": minutes, "grants": grants,
            "absent": state == "locked" and bool(info and info.get("absent")),
            "nochannel": state == "locked" and bool(info and info.get("nochannel")),
            "checked": bool(info) or bool(lane and not lane.get("seed"))}


def campaign_bucket(camp: dict, state: str) -> str:
    """upcoming | running | active | available | blocked | subs | items | done — Abschnitt im Tab."""
    if camp.get("upcoming"):
        return "upcoming"
    states = [g["state"] for g in camp["groups"]]
    if "running" in states:
        return "running"
    rest = [g for g in camp["groups"] if g["state"] != "done"]
    if not rest:
        return "done"
    if any(g["state"] in ("ready", "waiting") for g in rest):
        return "active" if state == "on" else "available"
    if all(g["state"] == "item" or g.get("types") == ["item"] for g in rest):
        return "items"
    if all(g["state"] == "sub" for g in rest):
        return "subs"
    return "blocked"


def _lane_from_group(camp: dict, g: dict):
    pc = g.get("progressCriteria") or {}
    req = pc.get("requirements") or {}
    if (pc.get("requirementType") or "").upper() != "WATCH":
        return None
    if not req.get("minutesWatched"):
        return None
    # Gruppen ohne Progression-Track (tracklos) zählen nur, wenn sie an
    # Kategorien hängen (GTA VI). Kanalgebundene Streamer-Badges („WoW Grinder",
    # categories leer, channels gesetzt) bleiben draußen: für die gibt es keine
    # Kanalwahl, und der eigene Miner schaut diese Kanäle ohnehin nicht.
    if (not g.get("track") or not g.get("lane")) and not pc.get("categories"):
        return None
    rc = pc.get("repeatableConfig") or {}
    rewards = g.get("rewards") or []
    thumb = ""
    badge_set = ""
    pool = []
    for r in rewards:
        thumb = thumb or (r.get("thumbnailURL") or "")
        badge_set = badge_set or (((r.get("dropDetail") or {}).get("badge") or {}).get("setID") or "")
        for pr in ((r.get("pool") or {}).get("rewards") or []):
            pool.append({
                "name": pr.get("name") or "", "thumbnail": pr.get("thumbnailURL") or "",
                "badge_set": ((pr.get("dropDetail") or {}).get("badge") or {}).get("setID") or "",
            })
    lane = Lane(
        group_id=g.get("id") or "",
        name=g.get("name") or (rewards[0].get("name") if rewards else "") or camp.get("name") or "",
        track=g.get("track") or "", lane=g.get("lane") or "",
        campaign_id=camp.get("id") or "", campaign_name=camp.get("name") or "",
        campaign_end=_parse_dt(camp.get("endAt")),
        required_minutes=int(req.get("minutesWatched") or 20),
        repeat_times=int(rc.get("repeatableTimes") or 1),
        reset_seconds=int(rc.get("resetIntervalSeconds") or 86400),
        categories={str(c.get("id")) for c in (pc.get("categories") or []) if c.get("id")},
        category_names=[c.get("displayName") for c in (pc.get("categories") or [])
                        if c.get("displayName")],
        thumbnail=thumb, badge_set=badge_set, pool=pool,
    )
    if g.get("self"):
        _read_self(lane, g["self"])
    lane.locked = bool(g.get("self")) and not lane.preconditions_met
    return lane


# ---------------------------------------------------------------- lane state
def lane_done(lane: Lane) -> bool:
    # CLAIMABLE: fertig geschaut, muss nur noch eingelöst werden (Spielgegenstände).
    return (lane.earned or lane.grants >= lane.repeat_times
            or (lane.status or "").upper() in ("CLAIMED", "CLAIMABLE"))


# ---------------------------------------------------------------- Ruhezeit / Tageslimit
def parse_quiet(raw: str):
    """"02:00-08:00" -> (120, 480) Minuten seit Mitternacht; None = keine Ruhezeit."""
    m = _re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", raw or "")
    if not m:
        return None
    a = int(m.group(1)) * 60 + int(m.group(2))
    b = int(m.group(3)) * 60 + int(m.group(4))
    if a == b or a >= 1440 or b >= 1440:
        return None
    return a, b


def quiet_until(local: datetime, quiet):
    """Ende der laufenden Ruhezeit (lokale Zeit) oder None, wenn gerade keine ist."""
    if not quiet:
        return None
    a, b = quiet
    m = local.hour * 60 + local.minute
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    if a < b:
        return day + timedelta(minutes=b) if a <= m < b else None
    if m >= a:                      # über Mitternacht, vor Mitternacht
        return day + timedelta(days=1, minutes=b)
    return day + timedelta(minutes=b) if m < b else None


def pause_until(local: datetime, quiet, daily_limit: int, used_today: int):
    """(bis wann, Grund) falls das Modul gerade nicht schauen soll, sonst (None, "")."""
    q = quiet_until(local, quiet)
    if q is not None:
        return q, "Ruhezeit"
    if daily_limit and used_today >= daily_limit:
        nxt = local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        q2 = quiet_until(nxt, quiet)
        return (q2 or nxt), "Tageslimit erreicht"
    return None, ""


# ---------------------------------------------------------------- Zeitplan
def sub_advice(views: list) -> list:
    """Sub-Ratgeber (#5): in welcher Kategorie ein Sub die meisten offenen Sub-
    Belohnungen zugleich bedient. `views` = Kampagnen aus campaigns_view().
    Ob Twitch einen Sub wirklich mehrfach anrechnet, ist nicht gemessen."""
    by_set = {}
    for c in views:
        if c.get("upcoming"):
            continue
        cheapest = {}
        for g in c.get("groups") or []:
            if g.get("kind") != "sub" or g.get("state") != "sub":
                continue
            k = g.get("name")
            if k not in cheapest or g.get("subs", 0) < cheapest[k].get("subs", 0):
                cheapest[k] = g
        for g in cheapest.values():
            cmap = g.get("category_map") or {}
            rew = {"campaign": c.get("name"), "name": g.get("name_de") or g.get("name"),
                   "subs": g.get("subs") or 1, "thumbnail": g.get("thumbnail") or "",
                   "channel_bound": bool(g.get("channel_bound")), "end": c.get("end")}
            for cid, cname in cmap.items():
                e = by_set.setdefault(cid, {"name": cname, "rewards": []})
                e["rewards"].append(rew)
    merged = {}
    for cid, e in by_set.items():
        key = tuple(sorted((r["campaign"], r["name"]) for r in e["rewards"]))
        m = merged.setdefault(key, {"categories": [], "rewards": e["rewards"]})
        m["categories"].append(e["name"])
    out = []
    for m in merged.values():
        m["categories"].sort()
        m["count"] = len(m["rewards"])
        m["subs"] = max(r["subs"] for r in m["rewards"])
        out.append(m)
    out.sort(key=lambda m: (-m["count"], m["subs"], m["categories"][0] if m["categories"] else ""))
    return out


# ---------------------------------------------------------------- Sub-Messung
# Zählt ein Sub für mehrere Kampagnen zugleich? Das Modul kauft nie Subs; es merkt
# sich die Sub-Zähler, die Twitch im Inventar und im Kanal-Fortschritt mitliefert,
# und wertet aus, was sich nach einem Sub des Nutzers bewegt hat.
SUB_PENDING_HOURS = 24                  # so lange wird einer offenen Nachprüfung nachgegangen
SUB_MAX_GAP = timedelta(minutes=15)     # älter darf der Vergleichsstand für „mehrfach" nicht sein
SUB_SETTLE = timedelta(minutes=10)      # so lange gehört ein nachziehender Zähler zum selben Sub
SUB_CONFIRM = timedelta(minutes=5)      # „nicht gezählt" gilt erst nach einem zweiten Blick


def sub_counts(campaigns: "list | None") -> dict:
    """Kampagnen-JSON (Inventar oder Kanal-Fortschritt) -> Kampagnen-ID -> gezählte
    Subs. Die Stufen einer Kampagne (1/2/3 Subs) teilen sich einen Zähler; Twitch
    liefert `null` statt 0. Gesperrte Gruppen (`self: null`) sagen nichts aus."""
    out = {}
    for camp in campaigns or []:
        n = None
        for g in camp.get("rewardGroups") or []:
            pc = g.get("progressCriteria") or {}
            me = g.get("self")
            if (pc.get("requirementType") or "").upper() != "SUB" or me is None:
                continue
            n = max(n or 0, int(me.get("currentSubs") or 0))
        if n is not None and camp.get("id"):
            out[camp["id"]] = n
    return out


def sub_campaigns(discovered: list) -> dict:
    """Laufende Kampagnen mit Sub-Belohnung (aus parse_discovery):
    ID -> {"name", "categories": {id: name}, "need": höchste Stufe}. Draußen bleiben
    kanalgebundene Sub-Belohnungen (dort zählt nur ein Sub in genau diesen Kanälen)
    und Spielgegenstände ohne verknüpftes Spielkonto (unklar, ob der Sub dort zählt)."""
    out = {}
    for c in discovered:
        if c.get("upcoming"):
            continue
        cats, need = {}, 0
        for g in c.get("groups") or []:
            if g.get("kind") != "sub" or g.get("channel_bound"):
                continue
            if g.get("types") == ["item"] and not all(
                    r.get("connected") for r in g.get("rewards") or []):
                continue
            cats.update(g.get("category_map") or {})
            need = max(need, int(g.get("subs") or 0))
        if need:
            out[c["id"]] = {"name": c["name"], "categories": cats, "need": need}
    return out


def _sub_state(ev: dict, meta: dict) -> str:
    """multi: zwei Kampagnen einer Kategorie zählten zugleich (und ihr alter Stand war
    frisch). single: eine vergleichbare blieb auch beim zweiten Blick stehen. open:
    Nachprüfung steht aus. unclear: Zähler bewegten sich, aber die Zuordnung zu einem
    Sub ist nicht sicher. alone: es gab keinen Vergleich."""
    cats = [set((meta.get(c["id"]) or {}).get("categories") or {}) for c in ev["counted"]]
    if any(a & b for i, a in enumerate(cats) for b in cats[i + 1:]):
        gap = ev.get("gap")
        return "multi" if gap is not None and gap <= SUB_MAX_GAP.total_seconds() else "unclear"
    if any(c.get("confirmed") for c in ev["not_counted"]):
        return "single"
    if ev["pending"] or ev["not_counted"]:
        return "open"
    return "unclear" if ev.get("unknown") else "alone"


def _sub_note(ev: dict, meta: dict) -> str:
    names = ", ".join(c["name"] for c in ev["counted"])
    if ev["state"] == "multi":
        return f"Sub erkannt: zählt für {len(ev['counted'])} Kampagnen zugleich ({names})"
    if ev["state"] == "single":
        return (f"Sub erkannt: zählt für {names}, nicht für "
                + ", ".join(c["name"] for c in ev["not_counted"] if c.get("confirmed")))
    if ev["state"] == "open":
        rest = [(meta.get(c) or {}).get("name") or c for c in ev["pending"]]
        rest += [c["name"] for c in ev["not_counted"] if not c.get("confirmed")]
        return f"Sub erkannt: zählt für {names} – prüfe noch {', '.join(rest)}"
    if ev["state"] == "unclear":
        return f"Sub erkannt: zählt für {names} – ob er mehrfach zählte, ist nicht eindeutig"
    return f"Sub erkannt: zählt für {names} (keine vergleichbare Kampagne)"


def sub_observe(state: dict, counts: dict, meta: dict, now: datetime, complete: bool) -> list:
    """Beobachtete Sub-Zähler (Kampagnen-ID -> Subs) in den Messzustand einarbeiten;
    `state` = {"seen", "at", "complete_at", "events"} wird verändert. Gibt Meldungen
    fürs Protokoll zurück.

    complete=True: `counts` stammt aus dem Inventar. Das führt jede begonnene
    Kampagne; was dort neu auftaucht, stand bei der letzten Inventar-Antwort noch
    bei 0. In einer Kanal-Antwort (False) kann ein unbekannter Zähler von früher
    stammen -> nur merken. Die erste Inventar-Antwort setzt nur den Ausgangsstand.

    Lieber kein Urteil als ein falsches:
    - „mehrfach" nur, wenn der alte Stand aller gestiegenen Zähler frisch war
      (SUB_MAX_GAP); nach einer Beobachtungslücke können es zwei Subs gewesen sein.
    - „nicht gezählt" erst, wenn die Vergleichs-Kampagne nach SUB_CONFIRM noch
      unverändert ist (Twitch könnte den zweiten Zähler nachziehen).
    - Ein Zähler, der nachzieht, gehört nur innerhalb von SUB_SETTLE zum selben Sub.
    - Verglichen wird nur mit Kampagnen, die den Sub in jeder Kategorie der
      zählenden Kampagne hätten annehmen müssen (Obermenge der Kategorien) und noch
      nicht fertig sind. `meta` = sub_campaigns()."""
    stamp = now.isoformat()
    if "seen" not in state:
        if complete:
            state.update(seen=dict(counts), at={c: stamp for c in counts}, complete_at=stamp)
            state.setdefault("events", [])
        return []
    seen, events = state["seen"], state.setdefault("events", [])
    at = state.setdefault("at", {})
    last_complete = from_iso(state.get("complete_at"))

    # Gestiegene Zähler: (alt, neu, wann der alte Stand zuletzt bekannt war)
    risen = {}
    for cid, n in counts.items():
        known_at = from_iso(at.get(cid))
        if complete:
            old = seen.get(cid, 0)
            since = max((t for t in (last_complete, known_at) if t is not None), default=None)
        elif cid in seen:
            old, since = seen[cid], known_at
        else:
            continue
        if n > old:
            risen[cid] = (old, n, since)

    def entry(cid, **more):
        return {"id": cid, "name": (meta.get(cid) or {}).get("name") or cid, **more}

    changed = []
    for ev in events:
        ev_at = from_iso(ev.get("at"))
        if ev_at is None or now - ev_at > timedelta(hours=SUB_PENDING_HOURS):
            continue
        age, before = now - ev_at, (len(ev["counted"]), len(ev["pending"]),
                                    sum(1 for c in ev["not_counted"] if c.get("confirmed")),
                                    len(ev.get("unknown") or []))
        for cid in [c for c in ev["pending"] if c in counts]:
            ev["pending"].remove(cid)
            n, need = counts[cid], (meta.get(cid) or {}).get("need") or 0
            fresh = (cid in risen and risen[cid][2] is not None
                     and ev_at - risen[cid][2] <= SUB_MAX_GAP)
            if fresh and age <= SUB_SETTLE:
                old, n, _ = risen.pop(cid)
                ev["counted"].append(entry(cid, **{"from": old, "to": n}))
            elif (cid in seen and n == seen[cid]) or (cid not in seen and n == 0):
                ev["not_counted"].append(entry(cid, confirmed=age >= SUB_CONFIRM))
            elif cid not in seen and need and n >= need:
                pass        # war schon vor der Messung fertig: kein Vergleich
            else:
                ev.setdefault("unknown", []).append(entry(cid))
        for c in list(ev["not_counted"]):
            if c.get("confirmed") or c["id"] not in counts:
                continue
            if c["id"] in risen and age <= SUB_SETTLE:
                old, n, _ = risen.pop(c["id"])
                ev["not_counted"].remove(c)
                ev["counted"].append(entry(c["id"], **{"from": old, "to": n}))
            elif c["id"] in risen:
                # Gestiegen, aber erst nach einer Beobachtungslücke gesehen (Ruhezeit
                # ohne Abfragen, Neustart): nachgezogen oder ein zweiter Sub? Kein
                # Urteil. Der Anstieg ist damit verbraucht; als eigener Sub gewertet,
                # hieße es danach „zählt für diese, nicht für die erste".
                risen.pop(c["id"])
                ev["not_counted"].remove(c)
                ev.setdefault("unknown", []).append(entry(c["id"]))
            elif age >= SUB_CONFIRM:
                c["confirmed"] = True
        if before != (len(ev["counted"]), len(ev["pending"]),
                      sum(1 for c in ev["not_counted"] if c.get("confirmed")),
                      len(ev.get("unknown") or [])):
            changed.append(ev)

    if risen:
        gaps = [None if since is None else (now - since).total_seconds()
                for _, _, since in risen.values()]
        ev = {"at": stamp, "gap": None if None in gaps else int(max(gaps)),
              "not_counted": [], "pending": [], "unknown": [],
              "counted": [entry(cid, **{"from": old, "to": n})
                          for cid, (old, n, _) in sorted(risen.items())]}
        for rid, info in sorted(meta.items()):
            known = counts.get(rid, seen.get(rid))
            if rid in risen or (known is not None and known >= info["need"]):
                continue
            rival = set(info["categories"])
            if not any(set((meta.get(cid) or {}).get("categories") or {"?"}) <= rival
                       for cid in risen):
                continue
            if rid not in counts:
                ev["pending"].append(rid)
            elif complete or rid in seen or counts[rid] == 0:
                ev["not_counted"].append(entry(rid, confirmed=False))
            else:
                ev["unknown"].append(entry(rid))
        events.append(ev)
        changed.append(ev)

    notes = []
    for ev in changed:
        before, ev["state"] = ev.get("state"), _sub_state(ev, meta)
        if ev["state"] != before:
            notes.append(_sub_note(ev, meta))
    for cid, n in counts.items():
        if complete or n >= seen.get(cid, n):   # eine Kanal-Antwort senkt keinen bekannten Zähler
            seen[cid] = n
        at[cid] = stamp
    if complete:
        state["complete_at"] = stamp
    del events[:-10]
    return notes


def sub_pending(state: "dict | None", now: datetime) -> list:
    """Kampagnen, deren Zähler nach einem Sub noch (einmal) nachgesehen werden muss:
    noch nie gesehen oder erst einmal unverändert gesehen."""
    out = []
    for ev in (state or {}).get("events") or []:
        at = from_iso(ev.get("at"))
        if at is None or now - at > timedelta(hours=SUB_PENDING_HOURS):
            continue
        ids = list(ev["pending"]) + [c["id"] for c in ev["not_counted"] if not c.get("confirmed")]
        out += [c for c in ids if c not in out]
    return out


def sub_measure_view(state: "dict | None", now: "datetime | None" = None) -> dict:
    """Ergebnis der Messung für den Sub-Ratgeber (letzte entschiedene Messung)."""
    events = (state or {}).get("events") or []
    decided = [e for e in events if e.get("state") in ("multi", "single")]
    if not decided:
        text = ("Ob Twitch einen Sub für mehrere Kampagnen zugleich anrechnet, ist noch nicht "
                "gemessen. Das Modul misst beim nächsten Sub selbst mit.")
        if now is not None and sub_pending(state, now):
            text = "Ein Sub wurde erkannt; die Nachprüfung der anderen Kampagnen läuft noch."
        elif events and events[-1].get("state") == "unclear":
            text = ("Ein Sub wurde erkannt, das Ergebnis war aber nicht eindeutig (zwischen zwei "
                    "Abfragen lag zu viel Zeit, oder ein Zähler war vorher unbekannt). "
                    "Das Modul misst beim nächsten Sub weiter.")
        return {"state": "none", "verified": False, "at": None, "text": text,
                "multi": 0, "single": 0, "events": []}
    last = decided[-1]
    names = ", ".join(c["name"] for c in last["counted"])
    if last["state"] == "multi":
        text = f"Ein Sub zählte für {len(last['counted'])} Kampagnen zugleich ({names})."
    else:
        text = (f"Der Sub zählte für {names}, aber nicht für "
                + ", ".join(c["name"] for c in last["not_counted"] if c.get("confirmed"))
                + ". Möglich ist auch, dass der Kanal dort nicht teilnimmt.")
    multi = sum(1 for e in decided if e["state"] == "multi")
    return {"state": last["state"], "verified": True, "at": last["at"], "text": text,
            "multi": multi, "single": len(decided) - multi, "events": decided[-5:]}


def forecast(lanes: list, now: datetime, local: datetime, priority: list, order: list,
             daily_limit: int, quiet, used_today: int, blocked: "dict | None" = None,
             step: int = 5, horizon_days: int = 45, fresh_first: bool = False) -> dict:
    """Spielt den Planer in 5-Minuten-Schritten vor: group_id -> {"eta", "late",
    "minutes_left"}. Berücksichtigt 24-h-Fenster, Reihenfolge, Tageslimit und
    Ruhezeit; nur ein Kanal gleichzeitig. Kampagnen ohne Lane-Auswahl mit denselben
    Kategorien zählen gemeinsam (zwei RuneScape-Kampagnen auf einem Kanal)."""
    import copy
    sim = [copy.copy(l) for l in lanes if l.enabled and not l.locked and not lane_done(l)]
    out = {}
    for l in sim:
        left = (l.repeat_times - l.grants) * l.required_minutes
        # Angefangener Tag zählt mit; ein voller Tag ist schon als grant verbucht.
        if (l.repeat_times <= 1 or (l.window_end is not None and now < l.window_end)) \
                and l.minutes < l.required_minutes:
            left -= l.minutes
        out[l.group_id] = {"eta": None, "late": True, "minutes_left": max(0, left)}
    if not sim:
        return out
    blocked = dict(blocked or {})
    t, loc = now, local
    used = used_today
    day = loc.date()
    selected = None
    for _ in range(horizon_days * 1440 // step):
        if not sim:
            break
        if loc.date() != day:
            day, used = loc.date(), 0
        if pause_until(loc, quiet, daily_limit, used)[0] is None:
            for l in sim:              # abgelaufene Fenster zurücksetzen
                if l.window_end is not None and t >= l.window_end:
                    l.minutes, l.window_end = 0, None
            d = plan(sim, selected, t, priority, blocked, order, fresh_first)
            if d.action == "watch":
                lane = d.lane
                selected = lane.lane or selected
                together = [lane]
                for o in sorted(sim, key=lambda l: (-l.grants, -l.minutes, l.name)):
                    if (o is lane or not (o.trackless and lane.trackless)
                            or not (set(o.categories) & set(lane.categories))
                            or ready_at(o, t) is None or ready_at(o, t) > t):
                        continue
                    if any(twins(x, o) for x in together):
                        continue           # gleichartige Bälle zählen nacheinander
                    together.append(o)
                used += step
                for l in together:
                    if l.window_end is None:
                        l.window_end = t + timedelta(seconds=l.reset_seconds)
                    l.minutes += step
                    if l.minutes >= l.required_minutes:
                        if l.repeat_times > 1:
                            l.grants += 1
                            l.minutes = l.required_minutes   # Tag voll bis Fensterende
                        else:
                            l.grants = l.repeat_times
                        if l.grants >= l.repeat_times:
                            eta = t + timedelta(minutes=step)
                            end = l.campaign_end
                            out[l.group_id].update(eta=eta.isoformat(),
                                                   late=bool(end and eta > end))
                            sim.remove(l)
        t += timedelta(minutes=step)
        loc += timedelta(minutes=step)
    return out


def day_complete(lane: Lane, now: datetime) -> bool:
    """Heutiges Fenster offen und 20 Minuten voll -> heute nichts mehr zu holen."""
    if lane.window_end is None or now >= lane.window_end:
        return False
    return lane.minutes >= lane.required_minutes


def ready_at(lane: Lane, now: datetime):
    """Ab wann die Lane wieder Minuten annimmt. None = nie (fertig/gesperrt)."""
    if lane_done(lane) or not lane.preconditions_met:
        return None
    if lane.campaign_end is not None and now >= lane.campaign_end:
        return None
    candidates = []
    if day_complete(lane, now):
        candidates.append(lane.window_end)
    if lane.next_eligible is not None and lane.next_eligible > now:
        candidates.append(lane.next_eligible)
    return max(candidates) if candidates else now


# ---------------------------------------------------------------- planning
@dataclass
class Decision:
    action: str                     # watch | idle | done
    lane: "Lane | None" = None
    switch: bool = False            # Lane muss erst ausgewählt werden
    resume_at: "datetime | None" = None
    reason: str = ""


def _priority_rank(lane: Lane, priority: list) -> int:
    n = lane.name.lower()
    de = german_name(lane.name).lower()
    for i, p in enumerate(priority):
        p = (p or "").strip().lower()
        if p and (p == n or p == de or p in n or p in de):
            return i
    return len(priority)


def twins(lane: Lane, other: Lane) -> bool:
    """Gleichartige Belohnung derselben Kampagne (drei „Great Ball“ nach drei Subs).
    Twitch zählt davon immer nur eine zurzeit, die anderen stehen so lange bei 0."""
    return (other is not lane and lane.trackless and other.trackless
            and other.campaign_id == lane.campaign_id and other.name == lane.name
            and other.required_minutes == lane.required_minutes)


def twin_queued(lane: Lane, lanes: list) -> bool:
    """Noch nicht begonnener Zwilling, während ein anderer läuft. Gemessen am
    13.12.2026: Twitch zählt den zweiten Great Ball erst, wenn der erste ganz
    fertig ist (alle 3 Tage) – vorher bleiben 18 Minuten Zuschauen bei 0."""
    if lane.grants or lane.minutes:
        return False
    return any(twins(lane, o) and not lane_done(o) and (o.grants or o.minutes)
               for o in lanes)


def counting_twin(lane: Lane, lanes: list, seen: dict):
    """Der Zwilling von `lane`, dessen Minuten seit `seen` (group_id -> Minuten)
    gestiegen sind: Twitch zählt gerade ihn statt der geschauten Lane."""
    for o in lanes:
        if twins(lane, o) and o.minutes > seen.get(o.group_id, o.minutes):
            return o
    return None


URGENT_HOURS = 48


def campaign_rank(lane: Lane, order: "list | None", now: "datetime | None" = None,
                  fresh_first: bool = False):
    """Sortierschlüssel einer Kampagne: Platz in der Reihenfolge von Hand, sonst
    hinter allen gereihten nach Frist.

    fresh_first: Mehrtages-Belohnungen kommen vor einmaligen, weil bei ihnen jede
    Stunde Verzug das Fertig-Datum um dieselbe Stunde schiebt (rollierende 24-h-
    Fenster). Ausnahme: was in den nächsten 48 h endet, geht vor."""
    far = datetime.max.replace(tzinfo=timezone.utc)
    order = order or []
    pos = order.index(lane.campaign_id) if lane.campaign_id in order else len(order)
    cls = 0
    if fresh_first and now is not None:
        end = lane.campaign_end
        if end is not None and end - now <= timedelta(hours=URGENT_HOURS):
            cls = 0
        else:
            cls = 1 if lane.repeat_times > 1 else 2
    return (pos, cls, lane.campaign_end or far)


def line_days_left(lanes: list) -> dict:
    """Lane-ID -> noch fehlende Tage der ganzen Linie (Pliprin + Impoleon)."""
    out = {}
    for l in lanes:
        if l.lane and not lane_done(l):
            out[l.lane] = out.get(l.lane, 0) + max(0, l.repeat_times - l.grants)
    return out


def track_lines(lanes: list, priority: list, selected: "dict | None" = None) -> list:
    """Linien eines Tracks in der Reihenfolge, in der sie drankommen (#7):
    von Hand gereihte zuerst, sonst begonnene vor neuen, kürzere vor längeren."""
    selected = selected or {}
    left = line_days_left(lanes)
    lines = {}
    for l in lanes:
        if not l.lane or l.trackless:
            continue
        e = lines.setdefault(l.lane, {"lane": l.lane, "track": l.track, "names": [],
                                      "names_de": [], "grants": 0, "minutes": 0,
                                      "rank": len(priority), "locked": True, "done": True,
                                      "campaign": l.campaign_name})
        e["names"].append(l.name)
        e["names_de"].append(german_name(l.name))
        e["rank"] = min(e["rank"], _priority_rank(l, priority))
        if not lane_done(l):
            e["done"] = False
            e["grants"] = max(e["grants"], l.grants)
            e["minutes"] = max(e["minutes"], l.minutes)
            if not l.locked and l.preconditions_met:
                e["locked"] = False
    out = []
    for e in lines.values():
        if e["done"]:
            continue
        e["days_left"] = left.get(e["lane"], 0)
        e["selected"] = selected.get(e["track"]) == e["lane"]
        e["manual"] = e["rank"] < len(priority)
        out.append(e)
    out.sort(key=lambda e: (e["rank"], e["locked"], -e["grants"], -e["minutes"],
                            e["days_left"], e["names"][0]))
    return out


def line_to_ride_along(lanes: list, selected: dict, game_id, now: datetime, priority: list,
                       blocked: "dict | None" = None):
    """Läuft eine Sitzung für eine Belohnung ohne Lane-Auswahl (Great Ball), zählt die
    gewählte Linie im selben Kanal nebenbei mit. Ist sie für heute voll, gibt diese
    Funktion die Linie zurück, die stattdessen gewählt werden sollte: frei, geprüft,
    in dieser Kategorie zählend. None, solange die gewählte Linie selbst noch Minuten
    braucht oder keine frei ist. `selected` = Track -> gewählte Lane."""
    blocked = blocked or {}
    free = []
    for l in lanes:
        r = ready_at(l, now)
        until = blocked.get(l.key)
        if (l.trackless or l.locked or not l.checked or not l.enabled or r is None or r > now
                or str(game_id) not in l.categories or (until is not None and until > now)):
            continue
        free.append(l)
    counting = {l.track for l in free if selected.get(l.track) == l.lane}
    free = [l for l in free if l.track not in counting]
    if not free:
        return None
    left = line_days_left(lanes)
    return sorted(free, key=lambda l: (_priority_rank(l, priority), -l.grants, -l.minutes,
                                       left.get(l.lane, 0), l.name))[0]


def plan(lanes: list, selected_lane, now: datetime, priority: list,
         blocked: "dict | None" = None, order: "list | None" = None,
         fresh_first: bool = False) -> Decision:
    """Nächste Aktion: weiter auf der gewählten Lane, umschalten, warten, fertig."""
    blocked = blocked or {}
    open_lanes = []
    waits = []
    queued = False
    for lane in lanes:
        r = ready_at(lane, now)
        if r is None:
            continue
        if twin_queued(lane, lanes):
            # Kommt dran, wenn der laufende Zwilling ganz fertig ist. Wann es weitergeht,
            # bestimmt dessen eigene Wartezeit; eine eigene hat diese Lane nicht.
            queued = True
            continue
        until = blocked.get(lane.key)
        if until is not None and until > now:
            r = max(r, until)
        if r <= now:
            open_lanes.append(lane)
        else:
            waits.append(r)
    if not open_lanes and not waits:
        if queued:
            # Der laufende Zwilling kann gerade selbst nicht weiter: später nachsehen.
            return Decision("idle", resume_at=now + timedelta(hours=1),
                            reason="wartet auf die laufende gleiche Belohnung")
        return Decision("done", reason="keine offene Lane mehr")
    if not open_lanes:
        return Decision("idle", resume_at=min(waits),
                        reason="alle Lanes für heute voll")
    # Reihenfolge von Hand zuerst, sonst die Kampagne mit der frühesten Frist
    # (GTA VI endet vor Pokémon); innerhalb einer Kampagne gilt die bisherige Reihenfolge.
    best_rank = min(campaign_rank(l, order, now, fresh_first) for l in open_lanes)
    open_lanes = [l for l in open_lanes
                  if campaign_rank(l, order, now, fresh_first) == best_rank]
    left = line_days_left(lanes)
    # Angefangene (ausgewählte) Lane nicht wechseln, solange sie heute noch zählt.
    for lane in open_lanes:
        if selected_lane and lane.lane == selected_lane:
            return Decision("watch", lane=lane, switch=False,
                            reason="gewählte Lane braucht heute noch Minuten")
    # Sonst: Priorität, dann die mit den meisten Tagen, dann mit den meisten Minuten.
    # Bei Gleichstand die kürzere Linie: so sind die meisten Abzeichen früh sicher.
    best = sorted(open_lanes, key=lambda l: (_priority_rank(l, priority),
                                             -l.grants, -l.minutes,
                                             left.get(l.lane, 0), l.name))[0]
    if best.trackless:
        return Decision("watch", lane=best, switch=False,
                        reason="Kampagne ohne Lane-Auswahl braucht heute noch Minuten")
    return Decision("watch", lane=best, switch=(best.lane != selected_lane),
                    reason="nächste Lane nach Priorität/Fortschritt")


# ---------------------------------------------------------------- channel pick
def bundle_score(game_id, lane: Lane, open_lanes: list,
                 selected: "set | None" = None) -> int:
    """Wie viele weitere offene Belohnungen in dieser Kategorie gleichzeitig
    mitzählen. Zwillinge zählen einfach; Linien nur, wenn sie gerade gewählt sind."""
    selected = selected or set()
    gid, seen = str(game_id), []
    for o in open_lanes:
        if o is lane or twins(lane, o) or gid not in o.categories:
            continue
        if not o.trackless and o.lane not in selected:
            continue
        if o.campaign_id == lane.campaign_id and not lane.trackless:
            continue
        if any(twins(x, o) for x in seen):
            continue
        seen.append(o)
    return len(seen)


def rank_categories(lane: Lane, open_lanes: list, selected: "set | None" = None) -> list:
    """Kategorien der Lane, beste zuerst: wo am meisten mitzählt, dann Just Chatting."""
    return sorted(lane.categories,
                  key=lambda c: (-bundle_score(c, lane, open_lanes, selected),
                                 c != JUST_CHATTING, c))


def pick_channel(pool: list, live: dict, categories: set, current,
                 exclude: "set | None" = None, score=None):
    """live: login -> (game_id, is_live). Bleibt beim aktuellen Kanal, solange
    er live und in einer zählenden Kategorie ist; sonst erster passender im Pool.
    exclude: Kanäle, die zuletzt nicht gezählt haben (werden übersprungen)."""
    exclude = exclude or set()
    def ok(login):
        if login in exclude:
            return False
        info = live.get(login)
        return bool(info and info[1] and str(info[0]) in categories)
    if current and ok(current):
        return current
    good = [login for login in pool if ok(login)]
    if not good:
        return None
    if score is None:
        return good[0]
    # höchste Wertung gewinnt, bei Gleichstand die Reihenfolge im Pool
    return max(good, key=lambda login: (score(login), -good.index(login)))


# ---------------------------------------------------------------- payload
def minute_watched_payload(channel_id, broadcast_id, user_id, login,
                           game=None, game_id=None) -> str:
    props = {
        "channel_id": channel_id, "broadcast_id": broadcast_id, "player": "site",
        "user_id": user_id, "live": True, "channel": login,
    }
    if game is not None and game_id is not None:
        props["game"] = game
        props["game_id"] = game_id
    body = json.dumps([{"event": "minute-watched", "properties": props}],
                      separators=(",", ":"))
    return base64.b64encode(body.encode("utf-8")).decode("utf-8")


# ---------------------------------------------------------------- watch outcome
def watch_outcome(lane: Lane, start_minutes: int, started_at: datetime,
                  last_progress_at: datetime, now: datetime,
                  max_minutes: int, stall_minutes: int) -> str:
    """Bewertet eine laufende Watch-Sitzung auf einer Lane.

    day_done  -> Tagesziel erreicht (Fenster offen, Minuten voll)
    stalled   -> seit `stall_minutes` kein Minuten-Fortschritt (Twitch zählt nicht)
    capped    -> länger als `max_minutes` dran -> Notbremse
    continue  -> weiterschauen

    Der Deckel ist auf 20-Minuten-Tage ausgelegt; braucht eine Lane mehr
    (GTA VI: 60), gilt mindestens „fehlende Minuten + 15".
    """
    if day_complete(lane, now):
        return "day_done"
    if (now - last_progress_at).total_seconds() >= stall_minutes * 60:
        return "stalled"
    max_minutes = max(max_minutes, lane.required_minutes - start_minutes + 15)
    if (now - started_at).total_seconds() >= max_minutes * 60:
        return "capped"
    return "continue"


def directory_best(edges: list, categories: set, exclude: "set | None" = None):
    """Größter Live-Stream einer Verzeichnis-Antwort, dessen Kategorie zählt:
    {"id", "login"} des Kanals oder None."""
    exclude = exclude or set()
    best, best_v = None, -1
    for e in edges or []:
        n = (e or {}).get("node") or {}
        game = n.get("game") or {}
        b = n.get("broadcaster") or {}
        login = b.get("login")
        if not login or login in exclude or str(game.get("id")) not in categories:
            continue
        v = int(n.get("viewersCount") or 0)
        if v > best_v:
            best, best_v = {"id": b.get("id"), "login": login}, v
    return best


def pick_from_directory(edges: list, categories: set, exclude: "set | None" = None):
    """Login des größten Live-Streams aus einer Verzeichnis-Antwort, dessen Kategorie zählt."""
    best = directory_best(edges, categories, exclude)
    return best["login"] if best else None


# ---------------------------------------------------------------- player session (Edge-Tracking)
# Befund 2026-11-04: Für Reward-Drops zählt Twitch NICHT mehr das alte
# spade.twitch.tv-Beacon des Miners, sondern nur die Player-Events, die der echte
# Web-Player an die Tracking-URL des HLS-Edge-Knotens schickt. Diese URL steht
# base64-kodiert im Usher-Master-Manifest (`#EXT-X-TWITCH-INFO … C="…"`), zusammen
# mit SERVING-ID / VIDEO-SESSION-ID, die in jedem Event mitlaufen müssen.
import uuid as _uuid


def parse_master_manifest(text: str) -> dict:
    """Usher-Master-m3u8 -> Tracking-URL, Session-IDs, niedrigste Variante."""
    attrs = {}
    lines = (text or "").split("\n")
    for line in lines:
        if line.startswith("#EXT-X-TWITCH-INFO"):
            attrs = dict(_re.findall(r'([A-Z\-]+)="([^"]*)"', line))
            break
    track_url = None
    c = attrs.get("C")
    if c:
        try:
            track_url = base64.b64decode(c + "=" * (-len(c) % 4)).decode("utf-8")
        except Exception:  # noqa: BLE001
            track_url = None
    variants = []
    for i, line in enumerate(lines):
        if line.startswith("http") and i > 0:
            fmt = ""
            for back in range(i - 1, max(-1, i - 3), -1):
                m = _re.search(r'GROUP-ID="([^"]+)"', lines[back])
                if m:
                    fmt = m.group(1)
                    break
            variants.append((fmt, line.strip()))
    return {
        "track_url": track_url,
        "serving_id": attrs.get("SERVING-ID"),
        "video_session_id": attrs.get("VIDEO-SESSION-ID"),
        "broadcast_id": attrs.get("BROADCAST-ID"),
        "node": attrs.get("NODE"),
        "cluster": attrs.get("CLUSTER"),
        "manifest_node": attrs.get("MANIFEST-NODE"),
        "manifest_node_type": attrs.get("MANIFEST-NODE-TYPE"),
        "manifest_cluster": attrs.get("MANIFEST-CLUSTER"),
        "origin": attrs.get("ORIGIN"),
        "transcode_mode": attrs.get("TRANSCODEMODE"),
        "transcoder_type": attrs.get("TRANSCODESTACK"),
        "lowest_url": variants[-1][1] if variants else None,
        "lowest_format": variants[-1][0] if variants else "",
    }


def new_play_session_id() -> str:
    return _uuid.uuid4().hex


def player_event_payload(event: str, manifest: dict, login: str, channel_id: str,
                         user_id: str, user_login: str, device_id: str, user_agent: str,
                         play_session_id: str, game, game_id, minutes_logged: int,
                         position: float, now: "float | None" = None) -> str:
    """Base64-Body (`data=`) eines Player-Events, Feldsatz wie der Web-Player (twilight)."""
    import time as _time
    ts = now if now is not None else _time.time()
    props = {
        "backend": "mediaplayer", "broadcast_id": manifest.get("broadcast_id"),
        "browser_family": "chrome", "browser_version": "142.0", "build_dist_id": "npm",
        "channel": login, "channel_id": channel_id, "client_app": "twilight",
        "client_time": _time.strftime("%Y-%m-%dT%H:%M:%S.000Z", _time.gmtime(ts)),
        "cluster": manifest.get("cluster"), "content_mode": "live",
        "core_version": "1.58.0-rc.2", "device_id": device_id, "domain": "twitch.tv",
        "hidden": False, "host": "www.twitch.tv", "live": True, "low_latency": True,
        "login": user_login, "manifest_cluster": manifest.get("manifest_cluster"),
        "manifest_node": manifest.get("manifest_node"),
        "manifest_node_type": manifest.get("manifest_node_type"), "minutes_logged": minutes_logged,
        "muted": False, "node": manifest.get("node"), "origin_dc": manifest.get("origin"),
        "os_name": "Windows", "os_version": "10", "platform": "web",
        "play_session_id": play_session_id, "playback_rate": 1, "player": "site",
        "player_position": round(position, 3), "player_state": "Playing", "protocol": "HLS",
        "quality": "auto", "seconds_offset": round(position, 3),
        "serving_id": manifest.get("serving_id"), "sink_type": "mse-worker",
        "stream_format": manifest.get("lowest_format") or "160p30", "stream_type": "live",
        "time": round(ts, 3), "transcode_mode": manifest.get("transcode_mode"),
        "transcoder_type": manifest.get("transcoder_type"), "url": f"https://www.twitch.tv/{login}",
        "user_agent": user_agent, "user_id": user_id,
        "video_session_id": manifest.get("video_session_id"), "volume": 0.5,
    }
    if game is not None and game_id is not None:
        props["game"] = game
        props["game_id"] = game_id
    if event == "video-play":
        props.update({"location": "channel", "in_ad": False, "preloaded": False})
    body = json.dumps({"event": event, "properties": props})
    return base64.b64encode(body.encode("utf-8")).decode("utf-8")


def new_segments(playlist: str, seen: set, limit: int = 2) -> list:
    """Noch nicht geladene Segment-URLs (die letzten `limit`) einer Varianten-Playlist."""
    segs = [l.strip() for l in (playlist or "").split("\n") if l.startswith("http")]
    return [s for s in segs[-limit:] if s not in seen]
