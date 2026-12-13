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


def _hot_rev_file() -> Path:
    return Path(os.environ.get("QUEST_HOT_REV_FILE", "/app/HOT_REV"))


def _hot_rev() -> str:
    try:
        return _hot_rev_file().read_text().strip()
    except OSError:
        return ""


# loaded_rev: der Stand, der wirklich im Speicher läuft. Beim Prozessstart ist das,
# was auf der Platte liegt; danach ändert ihn nur ein geglücktes Neuladen. hot_rev
# (die Datei) kann davon abweichen, wenn ein Tausch mittendrin abgebrochen ist.
_state = {"loaded_at": None, "reloads": 0, "last_error": "", "loaded_rev": _hot_rev()}


def manager():
    return quest_manager.quest_manager


def runtime() -> dict:
    """Welcher Code-Stand läuft: der des Images und, falls seither Dateien
    nachgeschoben wurden, der zuletzt geladene (Commit-IDs)."""
    return {"image_rev": os.environ.get("IMAGE_REV", ""), "hot_rev": _hot_rev(), **_state}


def _start(new, old):
    try:
        new.log.extend(old.log)          # der Verlauf im Tab bleibt stehen
    except Exception:  # noqa: BLE001 — nur Komfort, darf das Neuladen nicht kippen
        logger.exception("quest log not carried over")
    if config.QUEST_MANAGER_ENABLED:
        new.start()


def reload(timeout: float = 90.0, rev: str = "") -> dict:
    """Manager anhalten, beide Module frisch von der Platte laden, neuen Manager
    starten. Lädt oder startet der neue Code nicht, läuft danach wieder der alte.
    `rev` (Commit der neuen Dateien) wird erst nach dem Erfolg festgehalten."""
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
        try:
            for m in (quest, quest_manager):
                importlib.reload(m)
            _start(quest_manager.quest_manager, old)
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
            try:
                _start(quest_manager.quest_manager, old)
            except Exception:  # noqa: BLE001
                logger.exception("previous quest code could not be restarted either")
            _state["last_error"] = error
            return {"ok": False, "retry": False, "error": error}
        # Ab hier läuft der neue Manager: nichts mehr darf als Fehlschlag enden.
        if rev:
            try:
                _hot_rev_file().write_text(rev + "\n")
            except OSError:
                logger.warning("hot revision file not written")
        _state.update(loaded_at=datetime.now(timezone.utc).isoformat(),
                      reloads=_state["reloads"] + 1, last_error="",
                      loaded_rev=rev or _hot_rev())
        try:
            shown = f" (Stand {_state['loaded_rev'][:7]})" if _state["loaded_rev"] else ""
            quest_manager.quest_manager._log("Quest-Modul neu geladen" + shown)
        except Exception:  # noqa: BLE001
            logger.exception("quest reload not logged")
        return {"ok": True, "retry": False, "error": None, **runtime()}
