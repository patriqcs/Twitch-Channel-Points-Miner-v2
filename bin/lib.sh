# Gemeinsame Einstellungen und Helfer für bin/rollout.sh und bin/quest-hot.sh.
# Wird per `source` eingebunden. Ziele lassen sich über die Umgebung umstellen.

HOST=${MINER_SSH:-unraid}                       # SSH-Alias des Docker-Hosts
CT=${MINER_CONTAINER:-twitch-miner-multi}
API=${MINER_API:-http://192.168.178.60:8844}
REPO=${MINER_REPO:-patriqcs/Twitch-Channel-Points-Miner-v2}
WORKFLOW=deploy-web-ghcr.yml

say() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*"; }
die() { say "ABBRUCH: $*" >&2; exit 1; }
on_host() { ssh -o BatchMode=yes -o ConnectTimeout=10 "$HOST" "$@"; }

# Zahl der gerade laufenden Miner-Prozesse (0 = Stream-Gate zu).
running_accounts() {
  curl -fsS -m 10 "$API/api/system/running" \
    | python3 -c 'import json,sys; print(sum(1 for v in json.load(sys.stdin)["running"].values() if v))'
}

# Nur committete und gepushte Stände: sonst baut GitHub ein anderes Image, als
# hier getestet wurde. Wechselt ins Repo und setzt HEAD_SHA.
require_pushed() {
  cd "$(git rev-parse --show-toplevel)"
  git diff --quiet HEAD -- || die "Es gibt ungespeicherte Änderungen: erst committen."
  git fetch -q origin master
  HEAD_SHA=$(git rev-parse HEAD)
  [ "$HEAD_SHA" = "$(git rev-parse origin/master)" ] \
    || die "HEAD ist nicht origin/master: erst pushen."
}

# Letzter Image-Build auf master: "<commit> <status> <ergebnis>".
last_build() {
  gh run list -R "$REPO" --workflow="$WORKFLOW" --branch master --limit 1 \
    --json headSha,status,conclusion --jq '.[0] | "\(.headSha) \(.status) \(.conclusion)"'
}

# Commit, aus dem das Image des laufenden Containers gebaut wurde.
image_rev() {
  on_host "docker inspect $CT --format '{{index .Config.Labels \"org.opencontainers.image.revision\"}}'"
}
