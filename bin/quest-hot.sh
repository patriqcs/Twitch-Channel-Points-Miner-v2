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
# Der neue Stand wird erst vermerkt, wenn er wirklich geladen ist. Bricht ein
# Lauf mittendrin ab, holt der nächste Lauf alles nach.
#
#   bin/quest-hot.sh
set -euo pipefail
source "$(dirname "$0")/lib.sh"

[ $# -eq 0 ] || die "Dieses Skript kennt keine Argumente."

APP=${MINER_APP_DIR:-/app}
STAGE=${MINER_STAGE_DIR:-/tmp/quest-hot}
HOT=(quest.py quest_manager.py)
RESP=$(mktemp)
trap 'rm -f "$RESP"' EXIT

require_pushed

runtime() { curl -fsS -m 10 "$API/api/quest/runtime"; }
field() { python3 -c 'import json,sys; print(json.load(sys.stdin).get(sys.argv[1]) or "")' "$1"; }

RUNTIME=$(runtime) || die "Der Container kennt das Neuladen noch nicht: einmal bin/rollout.sh."
IMAGE=$(printf '%s' "$RUNTIME" | field image_rev)
[ -n "$IMAGE" ] || IMAGE=$(image_rev)
# DISK: wozu die Dateien im Container gehören. LOADED: was im Speicher läuft
# (ältere Images melden das nicht, dort gilt die Datei).
DISK=$(printf '%s' "$RUNTIME" | field hot_rev)
[ -n "$DISK" ] || DISK=$IMAGE
LOADED=$(printf '%s' "$RUNTIME" | field loaded_rev)
[ -n "$LOADED" ] || LOADED=$DISK
for rev in "$LOADED" "$DISK"; do
  git cat-file -e "$rev^{commit}" 2>/dev/null || die "Laufender Stand $rev ist hier unbekannt."
  git merge-base --is-ancestor "$rev" HEAD || die "Laufender Stand ${rev:0:7} ist kein Vorgänger von HEAD."
done

BACKEND=0
while IFS= read -r f; do
  case "$f" in
    backend/quest.py|backend/quest_manager.py) BACKEND=1 ;;
    frontend/*|tests/*|bin/*|*.md) ;;
    *) die "$f hat sich seit ${LOADED:0:7} geändert: das braucht bin/rollout.sh." ;;
  esac
done < <(git diff --name-only "$LOADED" HEAD)
FRONTEND=0
git diff --quiet "$DISK" HEAD -- frontend || FRONTEND=1
if [ "$BACKEND" = 0 ] && [ "$FRONTEND" = 0 ]; then
  say "Der Container läuft schon mit dem Code von ${HEAD_SHA:0:7}: nichts zu tun."
  exit 0
fi

say "Tests …"
.venv/bin/python -m pytest tests -q -p no:cacheprovider >/dev/null \
  || die "Tests schlagen fehl: .venv/bin/python -m pytest tests"
if [ "$FRONTEND" = 1 ]; then
  say "Frontend bauen …"
  (cd frontend && npm run build >/dev/null) || die "Frontend-Build fehlgeschlagen."
fi

BEFORE=$(running_accounts) || BEFORE="?"
STARTED=$(on_host "docker inspect $CT --format '{{.State.StartedAt}}'")

if [ "$BACKEND" = 1 ]; then
  # Erst mit dem Python des Containers übersetzen, dann tauschen.
  say "Code in den Container legen und dort übersetzen …"
  tar -C backend -cf - "${HOT[@]}" | on_host "docker exec -i $CT sh -c '
    rm -rf $STAGE && mkdir -p $STAGE && tar -C $STAGE -xf - &&
    python -m py_compile $STAGE/quest.py $STAGE/quest_manager.py'" \
    || die "Der Code lässt sich im Container nicht übersetzen. Nichts geändert."
  # *.good sind die Dateien, die gerade im Speicher laufen. Nur anlegen, wenn es sie
  # noch nicht gibt: nach einem abgebrochenen Lauf liegen am Platz schon die neuen.
  on_host "docker exec $CT sh -c '
    cd $APP/backend || exit 1
    for f in ${HOT[*]}; do [ -f \$f.good ] || cp -p \$f \$f.good || exit 1; done
    for f in ${HOT[*]}; do cp $STAGE/\$f \$f || exit 1; done'" \
    || die "Dateien nicht getauscht: Zustand von $APP/backend im Container prüfen."

  say "Quest-Modul neu laden …"
  CODE=000
  for _ in $(seq 20); do
    CODE=$(curl -s -m 120 -o "$RESP" -w '%{http_code}' -X POST "$API/api/quest/reload?rev=$HEAD_SHA") || CODE=000
    [ "$CODE" = 409 ] || break
    say "Der alte Manager hält noch nicht an. Neuer Versuch in 15 s …"
    sleep 15
  done
  if [ "$CODE" != 200 ] && [ "$(runtime 2>/dev/null | field loaded_rev 2>/dev/null)" = "$HEAD_SHA" ]; then
    CODE=200      # die Antwort ging verloren, geladen ist der neue Stand trotzdem
  fi
  case "$CODE" in
    200)
      # Der neue Stand läuft: als „gut" merken und vermerken, falls das Image das
      # noch nicht selbst tut.
      on_host "docker exec $CT sh -c '
        cd $APP/backend && for f in ${HOT[*]}; do cp -p \$f \$f.good || exit 1; done
        grep -qx $HEAD_SHA $APP/HOT_REV 2>/dev/null || echo $HEAD_SHA > $APP/HOT_REV'" \
        || say "HINWEIS: Stand im Container nicht vermerkt; der nächste Lauf holt das nach."
      ;;
    409)
      die "Der alte Manager hält nicht an; gerade läuft KEIN Quest-Manager. Dieses Skript noch einmal starten."
      ;;
    500)
      DETAIL=$(cat "$RESP" 2>/dev/null || true)
      if on_host "docker exec $CT sh -c 'cd $APP/backend && for f in ${HOT[*]}; do cp -p \$f.good \$f || exit 1; done'"; then
        die "Neuer Code lädt nicht: $DETAIL. Alter Code läuft weiter, alte Dateien sind zurück."
      fi
      die "Neuer Code lädt nicht: $DETAIL. Alter Code läuft weiter, aber die alten Dateien ließen sich NICHT zurückspielen: $APP/backend im Container prüfen."
      ;;
    *)
      die "Ausgang des Neuladens unklar (Antwort $CODE). Nichts zurückgespielt; dieses Skript noch einmal starten."
      ;;
  esac
fi

if [ "$FRONTEND" = 1 ]; then
  say "Frontend in den Container legen …"
  tar -C frontend/dist -cf - . | on_host "docker exec -i $CT tar -C $APP/frontend/dist -xf -" \
    || die "Frontend nicht kopiert. Das Quest-Modul ist schon auf dem neuen Stand; dieses Skript noch einmal starten."
  on_host "docker exec $CT sh -c 'echo $HEAD_SHA > $APP/HOT_REV'" \
    || say "HINWEIS: Stand im Container nicht vermerkt; der nächste Lauf kopiert das Frontend noch einmal."
fi

[ "$BACKEND" = 0 ] || sleep 20
curl -fsS -m 10 "$API/api/quest/status" 2>/dev/null | python3 -c '
import json, sys
d = json.load(sys.stdin)
r = d.get("runtime") or {}
print("         Stand:", (r.get("loaded_rev") or r.get("hot_rev") or "")[:7], "| neu geladen:", r.get("loaded_at"),
      "| Fehler:", d.get("last_error") or "keiner")
print("         Quest-Modul:", (d.get("decision") or {}).get("action"), "|",
      (d.get("decision") or {}).get("reason"))' 2>/dev/null || say "HINWEIS: Quest-Status gerade nicht lesbar."
AFTER=$(running_accounts) || AFTER="?"
[ "$(on_host "docker inspect $CT --format '{{.State.StartedAt}}'")" = "$STARTED" ] \
  || die "Der Container ist zwischendurch neu gestartet!"
say "Fertig: ${HEAD_SHA:0:7} läuft. Accounts vorher/nachher: $BEFORE/$AFTER, Container nicht neu gestartet."

read -r SHA STATUS CONCL < <(last_build) || true
if [ "${SHA:-}" = "$HEAD_SHA" ] && [ "${STATUS:-}" = completed ] && [ "${CONCL:-}" = success ]; then
  say "Image-Build für ${HEAD_SHA:0:7} ist grün."
else
  say "HINWEIS: Image-Build steht noch aus (${SHA:0:7} ${STATUS:-?} ${CONCL:-}). Bis er grün ist, fiele ein Neuerstellen auf den alten Stand zurück."
fi
