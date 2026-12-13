#!/usr/bin/env bash
# Volles Ausrollen des Web-Images: Image ziehen, Container aus dem dockerMan-
# Template neu erstellen, danach die Pflicht-Prüfungen (Tunnel, Ports, Startlog).
#
# Ein Neuerstellen startet alle Miner-Prozesse neu, und das ist schlecht für die
# Tarnung der Nebenaccounts. Deshalb rollt das Skript nur aus, wenn gerade kein
# Account läuft (Stream-Gate zu). Betrifft die Änderung nur das Quest-Modul oder
# das Frontend, reicht bin/quest-hot.sh: dort läuft alles weiter.
#
#   bin/rollout.sh           ausrollen, wenn kein Account läuft; sonst Abbruch
#   bin/rollout.sh --wait    warten, bis kein Account mehr läuft (höchstens 12 h)
#   bin/rollout.sh --force   auch bei laufenden Accounts ausrollen
#   bin/rollout.sh --check   nur die Prüfungen (z. B. fünf Minuten später noch einmal)
set -euo pipefail
source "$(dirname "$0")/lib.sh"

MODE=${1:-}
IMAGE=ghcr.io/patriqcs/twitch-channel-points-miner-v2:latest
UPDATE=/usr/local/emhttp/plugins/dynamix.docker.manager/scripts/update_container
TEMPLATE=/boot/config/plugins/dockerMan/templates-user/my-$CT.xml
AUTO_UPDATE_CRON=/boot/config/plugins/ca.update.applications/docker_update.cron
# Dieselben Pfade wie im Workflow: nur Änderungen dort lösen einen Build aus.
BUILD_PATHS=(Dockerfile.web docker-entrypoint-web.sh .dockerignore backend frontend
             TwitchChannelPointsMiner miner_runner.py run.py requirements.txt
             ".github/workflows/$WORKFLOW")

checks() {
  local want=${1:-} fail=0 rev ts now
  ok()  { say "  ok     $*"; }
  bad() { say "  FEHLER $*"; fail=1; }

  for _ in $(seq 40); do
    curl -fsS -m 5 "$API/api/health" >/dev/null 2>&1 && break
    sleep 3
  done
  curl -fsS -m 5 "$API/api/health" >/dev/null 2>&1 && ok "API antwortet" || bad "API antwortet nicht"

  if [ "$(on_host "docker inspect $CT --format '{{.State.Running}}'" 2>/dev/null)" != true ]; then
    bad "Container $CT läuft nicht"
    return 1
  fi
  rev=$(image_rev)
  if [ -z "$rev" ] || { [ -n "$want" ] && [ "$rev" != "$want" ]; }; then
    bad "Container läuft mit Image '${rev:0:7}', erwartet '${want:0:7}'"
  else
    ok "Image-Stand ${rev:0:7}"
  fi

  on_host "test -f $TEMPLATE" && ok "Template vorhanden" || bad "Template $TEMPLATE fehlt"
  on_host "docker inspect $CT --format '{{.HostConfig.CapAdd}} {{range .HostConfig.Devices}}{{.PathOnHost}}{{end}}'" \
    | grep -q 'NET_ADMIN.*/dev/net/tun' && ok "NET_ADMIN und /dev/net/tun gesetzt" \
    || bad "NET_ADMIN oder /dev/net/tun fehlt (Template-ExtraParams!)"
  [ -n "$(on_host "docker port $CT")" ] && ok "Ports veröffentlicht" \
    || bad "keine Ports veröffentlicht (Port-Kollision beim Start?)"

  # Der Entrypoint meldet Tunnel-Probleme mit '!!!' am Zeilenanfang.
  if on_host "docker logs $CT 2>&1 | grep -q '^!!!'"; then
    bad "Startlog enthält Warnungen: docker logs $CT | grep '^!!!'"
  else
    ok "Startlog ohne Warnungen"
  fi
  ts=$(on_host "docker exec $CT sh -c 'wg show wg0 latest-handshakes | cut -f2'" 2>/dev/null || echo 0)
  now=$(date +%s)
  [ "${ts:-0}" -gt $((now - 180)) ] && ok "WireGuard-Handshake vor $((now - ts)) s" \
    || bad "kein frischer WireGuard-Handshake"
  on_host "docker exec $CT ping -c1 -W3 10.64.0.1 >/dev/null 2>&1" && ok "Mullvad-Gateway erreichbar" \
    || bad "Mullvad-Gateway 10.64.0.1 nicht erreichbar"

  curl -fsS -m 10 "$API/api/quest/status" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("         Quest-Modul:", (d.get("decision") or {}).get("action"), "|",
      (d.get("decision") or {}).get("reason"), "| Fehler:", d.get("last_error") or "keiner")' 2>/dev/null \
    || bad "Quest-Status nicht lesbar"
  return $fail
}

if [ "$MODE" = "--check" ]; then
  say "Prüfe $CT …"
  checks && say "Alles in Ordnung." || die "Prüfung fehlgeschlagen."
  exit 0
fi

require_pushed

say "Warte auf den Image-Build für ${HEAD_SHA:0:7} …"
BUILD_SHA=""
for _ in $(seq 60); do
  read -r SHA STATUS CONCL < <(last_build) || true
  if [ -n "${SHA:-}" ] && git cat-file -e "$SHA^{commit}" 2>/dev/null \
      && git diff --quiet "$SHA" HEAD -- "${BUILD_PATHS[@]}"; then
    if [ "$STATUS" = completed ]; then
      [ "$CONCL" = success ] || die "Build für ${SHA:0:7} ist fehlgeschlagen ($CONCL)."
      BUILD_SHA=$SHA
      break
    fi
  fi
  sleep 20
done
[ -n "$BUILD_SHA" ] || die "Nach 20 Minuten gibt es keinen fertigen Build für den aktuellen Stand."
say "Build ${BUILD_SHA:0:7} ist fertig."

if [ "$(image_rev)" = "$BUILD_SHA" ]; then
  say "Der Container läuft schon mit diesem Image."
  checks "$BUILD_SHA" && exit 0 || die "Prüfung fehlgeschlagen."
fi

# Unraid erstellt Container mit neuem Image täglich selbst neu (CA-Auto-Update, die
# Uhrzeit steht in docker_update.cron) und stoppt montags 04:00-05:00 Uhr alle für
# das Appdata-Backup: nicht dazwischenfunken.
NOW_MIN=$((10#$(TZ=Europe/Berlin date +%H) * 60 + 10#$(TZ=Europe/Berlin date +%M)))
DOW=$(TZ=Europe/Berlin date +%u)
read -r CRON_M CRON_H _ < <(on_host "grep -v '^#' $AUTO_UPDATE_CRON 2>/dev/null | head -1") || true
if [ "$MODE" != "--force" ]; then
  if [[ "${CRON_M:-}" =~ ^[0-9]+$ && "${CRON_H:-}" =~ ^[0-9]+$ ]]; then
    DIFF=$((NOW_MIN - (10#$CRON_H * 60 + 10#$CRON_M)))
    if [ "$DIFF" -ge -10 ] && [ "$DIFF" -le 15 ]; then
      die "Unraids Auto-Update läuft um $CRON_H:$CRON_M Uhr: etwas später noch einmal."
    fi
  fi
  if [ "$DOW" = 1 ] && [ "$NOW_MIN" -ge 235 ] && [ "$NOW_MIN" -le 305 ]; then
    die "Appdata-Backup-Fenster (Mo 04:00-05:00 Uhr)."
  fi
fi

N=$(running_accounts) || die "API nicht erreichbar: $API"
if [ "$N" -gt 0 ]; then
  case "$MODE" in
    --force) say "ACHTUNG: $N Accounts laufen und werden neu gestartet (--force)." ;;
    --wait)
      say "$N Accounts laufen. Warte, bis das Stream-Gate zu ist …"
      for _ in $(seq 720); do
        sleep 60
        N=$(running_accounts) || continue
        [ "$N" -eq 0 ] && break
      done
      [ "$N" -eq 0 ] || die "Nach 12 Stunden laufen noch $N Accounts."
      ;;
    *) die "$N Accounts laufen. Später noch einmal, mit --wait warten lassen, oder (nur Quest-Modul/Frontend) bin/quest-hot.sh nehmen." ;;
  esac
fi

on_host "test -f $TEMPLATE" || die "Template $TEMPLATE fehlt."
on_host "grep -q -- '--cap-add=NET_ADMIN' $TEMPLATE && grep -q -- '--device=/dev/net/tun' $TEMPLATE" \
  || die "Template ohne NET_ADMIN/tun: erst das Template reparieren (Recreate-Checkliste)."

say "Kein Account läuft. Ziehe das Image und erstelle $CT neu …"
on_host "docker pull -q $IMAGE >/dev/null && php $UPDATE $CT >/dev/null 2>&1" \
  || die "Neuerstellen fehlgeschlagen: Zustand von $CT sofort ansehen."

say "Prüfe $CT …"
checks "$BUILD_SHA" || die "Prüfung fehlgeschlagen: Container läuft womöglich degradiert."
say "Ausgerollt: ${BUILD_SHA:0:7}. In fünf Minuten noch einmal: bin/rollout.sh --check"
