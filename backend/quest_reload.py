# -*- coding: utf-8 -*-
"""Quest-Modul im laufenden Prozess neu laden.

Ein Ausrollen erstellt den Container neu und startet damit alle Miner-Prozesse
neu. Betrifft eine Änderung nur backend/quest.py und backend/quest_manager.py,
reicht es, diese beiden Module neu zu laden und den Manager-Thread zu tauschen;
alles andere im Prozess bleibt unberührt. Die Dateien schiebt bin/quest-hot.sh in
den laufenden Container (nur bereits gepushte Stände, damit das Image beim
nächsten Neuerstellen denselben Code hat).

Wer den Manager braucht, holt ihn bei jedem Zugriff über `manager()` bzw.
`quest_manager.quest_manager` und hält kein Objekt fest: nach dem Neuladen ist es
ein anderes.
"""
import importlib
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from backend import config, quest, quest_manager

logger = logging.getLogger("backend.quest")

_lock = threading.Lock()
_state = {"loaded_at": None, "reloads": 0, "last_error": ""}


def manager():
    return quest_manager.quest_manager


def runtime() -> dict:
    """Welcher Code-Stand läuft: der des Images und, falls seither Dateien
    nachgeschoben wurden, der zuletzt neu geladene (Commit-IDs)."""
    try:
        hot = Path(os.environ.get("QUEST_HOT_REV_FILE", "/app/HOT_REV")).read_text().strip()
    except OSError:
        hot = ""
    return {"image_rev": os.environ.get("IMAGE_REV", ""), "hot_rev": hot, **_state}


def reload(timeout: float = 90.0) -> dict:
    """Manager anhalten, beide Module frisch von der Platte laden, neuen Manager
    starten. Lädt der neue Code nicht, läuft danach wieder der alte."""
    with _lock:
        old = quest_manager.quest_manager
        old.stop()
        if old.ident is not None:
            old.join(timeout)
            if old.is_alive():
                # Hängt in einer Netzabfrage und endet danach von selbst. Bis dahin
                # nichts Neues starten: zwei Manager wären zwei Player-Sitzungen.
                msg = f"alter Manager hält nach {timeout:.0f} s noch nicht an – gleich noch einmal versuchen"
                _state["last_error"] = msg
                return {"ok": False, "retry": True, "error": msg}
        saved = [(m, dict(vars(m))) for m in (quest, quest_manager)]
        error = ""
        try:
            for m in (quest, quest_manager):
                importlib.reload(m)
        except Exception as e:  # noqa: BLE001
            error = f"{type(e).__name__}: {e}"
            logger.exception("quest reload failed, restoring the previous code")
            # Ohne Zwischenzustand zurück: erst die alten Namen, dann die neuen weg
            # (andere Threads lesen währenddessen aus diesen Modulen).
            for m, names in saved:
                ns = vars(m)
                ns.update(names)
                for name in [n for n in ns if n not in names]:
                    del ns[name]
            quest_manager.quest_manager = quest_manager.QuestManager()
        new = quest_manager.quest_manager
        new.log.extend(old.log)          # der Verlauf im Tab bleibt stehen
        if config.QUEST_MANAGER_ENABLED:
            new.start()
        if error:
            _state["last_error"] = error
            return {"ok": False, "retry": False, "error": error}
        _state.update(loaded_at=datetime.now(timezone.utc).isoformat(),
                      reloads=_state["reloads"] + 1, last_error="")
        info = runtime()
        new._log("Quest-Modul neu geladen" + (f" (Stand {info['hot_rev'][:7]})" if info["hot_rev"] else ""))
        return {"ok": True, "retry": False, "error": None, **info}
