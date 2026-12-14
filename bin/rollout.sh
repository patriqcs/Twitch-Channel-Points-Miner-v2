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
case "$MODE" in
  ""|--wait|--force|--check) [ $# -le 1 ] || die "Nur ein Argument: --wait, --force oder --check." ;;
  -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) die "Unbekanntes Argument '$MODE'. Erlaubt: --wait, --force, --check (oder keins)." ;;
esac
IMAGE=ghcr.io/patriqcs/twitch-channel-points-miner-v2:latest
UPDATE=/usr/local/emhttp/plugins/dynamix.docker.manager/scripts/update_container
TEMPLATE=${MINER_TEMPLATE:-/boot/config/plugins/dockerMan/templates-user/my-$CT.xml}
AUTO_UPDATE_CRON=${MINER_AUTO_UPDATE_CRON:-/boot/config/plugins/ca.update.applications/docker_update.cron}
BACKUP_CRON=${MINER_BACKUP_CRON:-/boot/config/plugins/appdata.backup/appdata_backup.cron}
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
# das Appdata-Backup: nicht dazwischenfunken. Gilt auch nach dem Warten mit --wait.
# Trifft das Wochentags-Feld einer Cron-Zeile ("*", "1", "1,4", "1-5"; Sonntag ist
# 0 oder 7) den Wochentag $2 (1-7, Montag = 1)? Unlesbares gilt als Treffer.
cron_day_matches() {
  local field=$1 day=$2 part lo hi
  local -a parts
  [ "$field" != "*" ] || return 0
  IFS=, read -ra parts <<< "$field"
  for part in "${parts[@]}"; do
    [[ "$part" =~ ^([0-7])(-([0-7]))?$ ]] || return 0
    lo=${BASH_REMATCH[1]}; hi=${BASH_REMATCH[3]:-$lo}
    if [ "$day" -ge "$lo" ] && [ "$day" -le "$hi" ]; then return 0; fi
    if [ "$day" = 7 ] && [ "$lo" = 0 ]; then return 0; fi
  done
  return 1
}

refuse_in_window() {
  [ "$MODE" != "--force" ] || return 0
  local now_min dow cron_m cron_h diff b_m b_h b_dow
  now_min=$((10#$(TZ=Europe/Berlin date +%H) * 60 + 10#$(TZ=Europe/Berlin date +%M)))
  dow=$(TZ=Europe/Berlin date +%u)
  read -r cron_m cron_h _ < <(on_host "grep -v '^#' $AUTO_UPDATE_CRON 2>/dev/null | head -1") || true
  if [[ "${cron_m:-}" =~ ^[0-9]+$ && "${cron_h:-}" =~ ^[0-9]+$ ]]; then
    diff=$((now_min - (10#$cron_h * 60 + 10#$cron_m)))
    if [ "$diff" -ge -10 ] && [ "$diff" -le 15 ]; then
      die "Unraids Auto-Update läuft um $cron_h:$cron_m Uhr: etwas später noch einmal."
    fi
  fi
  # Das Appdata-Backup hält jeden Container kurz an. Wann es beginnt, steht auf dem
  # Host; wie lange es läuft, schwankt, deshalb zählt danach der Prozess selbst.
  read -r b_m b_h _ _ b_dow _ < <(on_host "grep -v '^#' $BACKUP_CRON 2>/dev/null | head -1") || true
  if [[ "${b_m:-}" =~ ^[0-9]+$ && "${b_h:-}" =~ ^[0-9]+$ ]] && cron_day_matches "${b_dow:-*}" "$dow"; then
    diff=$((now_min - (10#$b_h * 60 + 10#$b_m)))
    if [ "$diff" -ge -10 ] && [ "$diff" -le 15 ]; then
      die "Das Appdata-Backup beginnt um $(printf '%d:%02d' "$((10#$b_h))" "$((10#$b_m))") Uhr und hält den Container an: etwas später noch einmal."
    fi
  fi
  if on_host "pgrep -f 'appdata.backup/scripts/[b]ackup.php' >/dev/null"; then
    die "Das Appdata-Backup läuft gerade und hält Container an: nach seinem Ende noch einmal."
  fi
}
refuse_in_window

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

refuse_in_window      # nach --wait können Stunden vergangen sein
on_host "test -f $TEMPLATE" || die "Template $TEMPLATE fehlt."
on_host "grep -q -- '--cap-add=NET_ADMIN' $TEMPLATE && grep -q -- '--device=/dev/net/tun' $TEMPLATE" \
  || die "Template ohne NET_ADMIN/tun: erst das Template reparieren (Recreate-Checkliste)."

say "Kein Account läuft. Ziehe das Image und erstelle $CT neu …"
on_host "docker pull -q $IMAGE >/dev/null && php $UPDATE $CT >/dev/null 2>&1" \
  || die "Neuerstellen fehlgeschlagen: Zustand von $CT sofort ansehen."

say "Prüfe $CT …"
checks "$BUILD_SHA" || die "Prüfung fehlgeschlagen: Container läuft womöglich degradiert."
say "Ausgerollt: ${BUILD_SHA:0:7}. In fünf Minuten noch einmal: bin/rollout.sh --check"
