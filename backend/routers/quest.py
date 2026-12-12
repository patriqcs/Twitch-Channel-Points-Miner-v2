# -*- coding: utf-8 -*-
"""Badge-Quests (Reward-Drops: GTA VI, Pokémon): Konfiguration, Status, manuelle Lane-Wahl.

Die Arbeit macht der Hintergrund-Thread backend/quest_manager.py; hier nur die
Oberfläche dazu.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from backend import quest
from backend.db import get_session
from backend.quest_manager import quest_manager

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
    session.commit()
    quest_manager.poke()
    return quest.get_config(session)


@router.get("/status")
def get_status():
    return quest_manager.status()


@router.get("/campaigns")
def get_campaigns(items: bool = False):
    """items=1 nimmt reine Spielgegenstand-Kampagnen dazu (große Antwort)."""
    return quest_manager.campaigns_view(items=items)


@router.post("/chests/open")
def open_chests():
    """Alle ungeöffneten Legendäre-Emote-Kisten öffnen."""
    res = quest_manager.open_chests()
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "Fehler")
    return res


@router.post("/refresh")
def refresh():
    quest_manager.poke()
    return {"ok": True}


@router.post("/select")
def select_lane(body: SelectBody):
    res = quest_manager.select_lane_manual(body.lane)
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
    quest_manager.poke()
    return {"ok": True}


@router.post("/auto")
def set_auto(body: AutoBody, session: Session = Depends(get_session)):
    """Dauerfreigabe für ein Spiel/eine Marke: künftige Kampagnen ohne Rückfrage farmen."""
    key = body.key.strip()
    if not key:
        raise HTTPException(status_code=400, detail="Schlüssel fehlt")
    quest.toggle_in_list(session, quest.AUTO_KEYS_KEY, key, body.enabled)
    session.commit()
    quest_manager.poke()
    return {"ok": True}
