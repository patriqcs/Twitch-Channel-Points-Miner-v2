# -*- coding: utf-8 -*-
"""Badge-Quests (Reward-Drops: GTA VI, Pokémon): Konfiguration, Status, manuelle Lane-Wahl.

Die Arbeit macht der Hintergrund-Thread backend/quest_manager.py; hier nur die
Oberfläche dazu. Der Manager wird bei jedem Aufruf über das Modul geholt
(`qm.quest_manager`), weil er nach einem Neuladen ein anderes Objekt ist.
"""
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from backend import quest, quest_manager as qm, quest_reload
from backend.db import get_session

router = APIRouter(prefix="/api/quest", tags=["quest"])


class QuestConfig(BaseModel):
    enabled: bool | None = None
    account: str | None = None
    priority_raw: str | None = None
    pool_raw: str | None = None
    max_minutes: int | None = None
    stall_minutes: int | None = None
    auto_new: bool | None = None
    auto_types: list[str] | None = None
    auto_max_minutes: int | None = None
    auto_open: bool | None = None
    daily_minutes: int | None = None
    quiet: str | None = None
    streak_rescue: bool | None = None
    humanize: bool | None = None
    precheck: bool | None = None
    bundle: bool | None = None
    fresh_first: bool | None = None
    streak_channels: bool | None = None


class OrderBody(BaseModel):
    ids: list[str]


class BadgeBody(BaseModel):
    set_id: str


class SelectBody(BaseModel):
    lane: str


class CampaignBody(BaseModel):
    id: str
    enabled: bool


class AutoBody(BaseModel):
    key: str
    enabled: bool


@router.get("/config")
def get_config(session: Session = Depends(get_session)):
    return quest.get_config(session)


@router.put("/config")
def put_config(body: QuestConfig, session: Session = Depends(get_session)):
    if body.enabled is not None:
        quest.set_setting(session, quest.ENABLED_KEY, "1" if body.enabled else "0")
    if body.account is not None and body.account.strip():
        quest.set_setting(session, quest.ACCOUNT_KEY, body.account.strip())
    if body.priority_raw is not None:
        quest.set_setting(session, quest.PRIORITY_KEY, body.priority_raw)
    if body.pool_raw is not None:
        quest.set_setting(session, quest.POOL_KEY, body.pool_raw)
    if body.max_minutes is not None:
        quest.set_setting(session, quest.MAX_MINUTES_KEY, str(body.max_minutes))
    if body.stall_minutes is not None:
        quest.set_setting(session, quest.STALL_MINUTES_KEY, str(body.stall_minutes))
    if body.auto_new is not None:
        quest.set_setting(session, quest.AUTO_NEW_KEY, "1" if body.auto_new else "0")
    if body.auto_types is not None:
        quest.set_list(session, quest.AUTO_TYPES_KEY,
                       [t for t in body.auto_types if t in quest.REWARD_TYPES])
    if body.auto_max_minutes is not None:
        quest.set_setting(session, quest.AUTO_MAX_KEY, str(body.auto_max_minutes))
    if body.auto_open is not None:
        quest.set_setting(session, quest.AUTO_OPEN_KEY, "1" if body.auto_open else "0")
    if body.daily_minutes is not None:
        quest.set_setting(session, quest.DAILY_LIMIT_KEY, str(body.daily_minutes))
    if body.quiet is not None:
        q = body.quiet.strip()
        if q and quest.parse_quiet(q) is None:
            raise HTTPException(status_code=400, detail="Ruhezeit im Format HH:MM-HH:MM angeben")
        quest.set_setting(session, quest.QUIET_KEY, q)
    if body.streak_rescue is not None:
        quest.set_setting(session, quest.STREAK_RESCUE_KEY, "1" if body.streak_rescue else "0")
    for field, key in (("humanize", quest.HUMANIZE_KEY), ("precheck", quest.PRECHECK_KEY),
                       ("bundle", quest.BUNDLE_KEY), ("fresh_first", quest.FRESH_FIRST_KEY),
                       ("streak_channels", quest.STREAK_CHANNELS_KEY)):
        v = getattr(body, field)
        if v is not None:
            quest.set_setting(session, key, "1" if v else "0")
    session.commit()
    qm.quest_manager.poke()
    return quest.get_config(session)


@router.get("/status")
def get_status():
    return {**qm.quest_manager.status(), "runtime": quest_reload.runtime()}


@router.get("/campaigns")
def get_campaigns(items: bool = False):
    """items=1 nimmt reine Spielgegenstand-Kampagnen dazu (große Antwort)."""
    return qm.quest_manager.campaigns_view(items=items)


@router.put("/order")
def put_order(body: OrderBody, session: Session = Depends(get_session)):
    """Reihenfolge der Kampagnen von Hand (leer = wieder nach Frist)."""
    import json
    seen, ids = set(), []
    for i in body.ids:
        if i and i not in seen:
            seen.add(i)
            ids.append(i)
    quest.set_setting(session, quest.ORDER_KEY, json.dumps(ids))
    session.commit()
    qm.quest_manager.poke()
    return {"ok": True, "order": ids}


@router.get("/subs")
def get_subs():
    """Sub-Ratgeber: wo ein Sub die meisten offenen Sub-Belohnungen bedient."""
    return qm.quest_manager.sub_advice()


@router.put("/lines")
def put_lines(body: OrderBody, session: Session = Depends(get_session)):
    """Reihenfolge der Entwicklungs-Linien von Hand (Namen; leer = automatisch)."""
    names = [n.strip() for n in body.ids if n and n.strip()]
    quest.set_setting(session, quest.PRIORITY_KEY, ", ".join(names))
    session.commit()
    qm.quest_manager.poke()
    return {"ok": True, "priority": names}


@router.get("/collection")
def get_collection():
    return qm.quest_manager.collection_view()


@router.post("/badge")
def select_badge(body: BadgeBody):
    """Chat-Abzeichen anlegen (leere set_id = ablegen)."""
    res = qm.quest_manager.select_badge(body.set_id.strip())
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "Fehler")
    return res


@router.post("/chests/open")
def open_chests():
    """Alle ungeöffneten Legendäre-Emote-Kisten öffnen."""
    res = qm.quest_manager.open_chests()
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "Fehler")
    return res


@router.get("/runtime")
def get_runtime():
    """Laufender Code-Stand: Image und zuletzt neu geladener Stand."""
    return quest_reload.runtime()


@router.post("/reload")
def reload_module(rev: str = ""):
    """Quest-Modul neu laden, ohne die Miner anzufassen (siehe bin/quest-hot.sh).
    `rev` = Commit der nachgeschobenen Dateien; er wird erst nach dem Erfolg
    festgehalten. 409 = der alte Manager hält noch nicht an (gleich noch einmal),
    500 = der neue Code lädt nicht (der alte läuft weiter)."""
    rev = rev.strip().lower()
    if rev and not re.fullmatch(r"[0-9a-f]{7,40}", rev):
        raise HTTPException(status_code=400, detail="rev ist keine Commit-ID")
    res = quest_reload.reload(rev=rev)
    if not res.get("ok"):
        raise HTTPException(status_code=409 if res.get("retry") else 500,
                            detail=res.get("error") or "Fehler")
    return res


@router.post("/refresh")
def refresh():
    qm.quest_manager.poke()
    return {"ok": True}


@router.post("/select")
def select_lane(body: SelectBody):
    res = qm.quest_manager.select_lane_manual(body.lane)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "Fehler")
    return res


@router.post("/campaign")
def set_campaign(body: CampaignBody, session: Session = Depends(get_session)):
    """Kampagne freigeben oder abschalten (Entscheidung von Hand gewinnt)."""
    cid = body.id.strip()
    if not cid:
        raise HTTPException(status_code=400, detail="Kampagne fehlt")
    quest.toggle_in_list(session, quest.CAMPAIGNS_ON_KEY, cid, body.enabled)
    quest.toggle_in_list(session, quest.CAMPAIGNS_OFF_KEY, cid, not body.enabled)
    session.commit()
    qm.quest_manager.poke()
    return {"ok": True}


@router.post("/auto")
def set_auto(body: AutoBody, session: Session = Depends(get_session)):
    """Dauerfreigabe für ein Spiel/eine Marke: künftige Kampagnen ohne Rückfrage farmen."""
    key = body.key.strip()
    if not key:
        raise HTTPException(status_code=400, detail="Schlüssel fehlt")
    quest.toggle_in_list(session, quest.AUTO_KEYS_KEY, key, body.enabled)
    session.commit()
    qm.quest_manager.poke()
    return {"ok": True}
