#!/usr/bin/env bash
# Quest-Modul und Frontend im laufenden Container austauschen, ohne ihn neu zu
# erstellen: die Miner-Prozesse aller Accounts laufen dabei weiter.
#
# Geht nur, wenn sich seit dem laufenden Stand ausschließlich backend/quest.py,
# backend/quest_manager.py, frontend/, tests/, bin/ oder Doku geändert haben;
# alles andere braucht bin/rollout.sh. Und nur für gepushte Stände: GitHub baut
# daraus dasselbe Image, sodass der Container beim nächsten Neuerstellen nicht
# auf älteren Code zurückfällt. Bis dahin weicht der laufende Code vom Image ab;
# der Reiter Einstellungen im Tab Badges zeigt beide Stände.
#
#   bin/quest-hot.sh
set -euo pipefail
source "$(dirname "$0")/lib.sh"

APP=/app
STAGE=/tmp/quest-hot
HOT=(quest.py quest_manager.py)

require_pushed

RUNTIME=$(curl -fsS -m 10 "$API/api/quest/runtime") \
  || die "Der Container kennt das Neuladen noch nicht: einmal bin/rollout.sh."
BASE=$(printf '%s' "$RUNTIME" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("hot_rev") or d.get("image_rev") or "")')
[ -n "$BASE" ] || BASE=$(image_rev)
git cat-file -e "$BASE^{commit}" 2>/dev/null || die "Laufender Stand $BASE ist hier unbekannt."
git merge-base --is-ancestor "$BASE" HEAD || die "Laufender Stand ${BASE:0:7} ist kein Vorgänger von HEAD."
if [ "$BASE" = "$HEAD_SHA" ]; then
  say "Der Container läuft schon mit ${HEAD_SHA:0:7}."
  exit 0
fi

BACKEND=0
FRONTEND=0
while IFS= read -r f; do
  case "$f" in
    backend/quest.py|backend/quest_manager.py) BACKEND=1 ;;
    frontend/*) FRONTEND=1 ;;
    tests/*|bin/*|*.md) ;;
    *) die "$f hat sich seit ${BASE:0:7} geändert: das braucht bin/rollout.sh." ;;
  esac
done < <(git diff --name-only "$BASE" HEAD)
if [ "$BACKEND" = 0 ] && [ "$FRONTEND" = 0 ]; then
  say "Seit ${BASE:0:7} hat sich am laufenden Code nichts geändert."
  exit 0
fi

say "Tests …"
.venv/bin/python -m pytest tests -q -p no:cacheprovider >/dev/null \
  || die "Tests schlagen fehl: .venv/bin/python -m pytest tests"
if [ "$FRONTEND" = 1 ]; then
  say "Frontend bauen …"
  (cd frontend && npm run build >/dev/null) || die "Frontend-Build fehlgeschlagen."
fi

BEFORE=$(running_accounts)
STARTED=$(on_host "docker inspect $CT --format '{{.State.StartedAt}}'")

if [ "$BACKEND" = 1 ]; then
  # Erst mit dem Python des Containers übersetzen, dann tauschen; die alten Dateien
  # bleiben als *.hotprev liegen, falls der neue Code nicht lädt.
  say "Code in den Container legen und dort übersetzen …"
  tar -C backend -cf - "${HOT[@]}" | on_host "docker exec -i $CT sh -c '
    rm -rf $STAGE && mkdir -p $STAGE && tar -C $STAGE -xf - &&
    python -m py_compile $STAGE/quest.py $STAGE/quest_manager.py'" \
    || die "Der Code lässt sich im Container nicht übersetzen. Nichts geändert."
  on_host "docker exec $CT sh -c '
    cd $APP/backend && for f in ${HOT[*]}; do cp -p \$f \$f.hotprev && cp $STAGE/\$f \$f || exit 1; done
    [ -f $APP/HOT_REV ] && cp -p $APP/HOT_REV $APP/HOT_REV.hotprev
    echo $HEAD_SHA > $APP/HOT_REV'" || die "Dateien nicht getauscht: Zustand von $APP/backend im Container prüfen."
fi
if [ "$FRONTEND" = 1 ]; then
  say "Frontend in den Container legen …"
  tar -C frontend/dist -cf - . | on_host "docker exec -i $CT tar -C $APP/frontend/dist -xf -" \
    || die "Frontend nicht kopiert."
  [ "$BACKEND" = 1 ] || on_host "docker exec $CT sh -c 'echo $HEAD_SHA > $APP/HOT_REV'"
fi

if [ "$BACKEND" = 1 ]; then
  restore() {
    on_host "docker exec $CT sh -c '
      cd $APP/backend && for f in ${HOT[*]}; do cp -p \$f.hotprev \$f; done
      if [ -f $APP/HOT_REV.hotprev ]; then cp -p $APP/HOT_REV.hotprev $APP/HOT_REV; else rm -f $APP/HOT_REV; fi'"
  }
  say "Quest-Modul neu laden …"
  CODE=000
  for _ in $(seq 8); do
    CODE=$(curl -s -m 120 -o /tmp/quest-hot.$$ -w '%{http_code}' -X POST "$API/api/quest/reload") || CODE=000
    [ "$CODE" = 409 ] || break
    say "Der alte Manager hält noch nicht an. Neuer Versuch in 15 s …"
    sleep 15
  done
  if [ "$CODE" != 200 ]; then
    DETAIL=$(cat /tmp/quest-hot.$$ 2>/dev/null || true)
    rm -f /tmp/quest-hot.$$
    if [ "$CODE" = 409 ]; then
      die "Der alte Manager hält nicht an; gerade läuft KEIN Quest-Manager. Wiederholen: curl -X POST $API/api/quest/reload"
    fi
    restore
    die "Neuer Code lädt nicht ($CODE): $DETAIL. Alter Code läuft weiter, alte Dateien sind zurück."
  fi
  rm -f /tmp/quest-hot.$$
fi

sleep 20
curl -fsS -m 10 "$API/api/quest/status" | python3 -c '
import json, sys
d = json.load(sys.stdin)
r = d.get("runtime") or {}
print("         Stand:", (r.get("hot_rev") or "")[:7], "| neu geladen:", r.get("loaded_at"),
      "| Fehler:", d.get("last_error") or "keiner")
print("         Quest-Modul:", (d.get("decision") or {}).get("action"), "|",
      (d.get("decision") or {}).get("reason"))' 2>/dev/null || say "HINWEIS: Quest-Status gerade nicht lesbar."
AFTER=$(running_accounts)
[ "$(on_host "docker inspect $CT --format '{{.State.StartedAt}}'")" = "$STARTED" ] \
  || die "Der Container ist zwischendurch neu gestartet!"
say "Fertig: ${HEAD_SHA:0:7} läuft. Accounts vorher/nachher: $BEFORE/$AFTER, Container nicht neu gestartet."

read -r SHA STATUS CONCL < <(last_build) || true
if [ "${SHA:-}" = "$HEAD_SHA" ] && [ "${STATUS:-}" = completed ] && [ "${CONCL:-}" = success ]; then
  say "Image-Build für ${HEAD_SHA:0:7} ist grün."
else
  say "HINWEIS: Image-Build steht noch aus (${SHA:0:7} ${STATUS:-?} ${CONCL:-}). Bis er grün ist, fiele ein Neuerstellen auf den alten Stand zurück."
fi
