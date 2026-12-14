# -*- coding: utf-8 -*-
"""bin/quest-hot.sh und bin/rollout.sh gegen einen nachgestellten Docker-Host.

Die Skripte laufen echt (bash) in einem kleinen Wegwerf-Repo mit eigenem `origin`.
`ssh` führt den Fernbefehl lokal aus; `docker exec … sh -c` läuft dabei wirklich,
nur in einem Wegwerf-Verzeichnis statt im Container. Geprüft wird deshalb, was am
Ende in den Dateien des „Containers" steht, nicht der Wortlaut der Befehle.
"""
import contextlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"

STUBS = {
    "ssh": r'''#!/usr/bin/env bash
# Fernbefehl protokollieren und lokal ausführen (docker, php, wg sind Attrappen).
cmd="${*: -1}"
printf '%s\n' "$cmd" | tr '\n' ' ' >> "$STUB/ssh.log"; echo >> "$STUB/ssh.log"
exec bash -c "$cmd"
''',
    "docker": r'''#!/usr/bin/env bash
sub="$1"; shift
case "$sub" in
  exec)
    [ "$1" = "-i" ] && shift
    shift                                   # Container-Name
    case "$1" in
      sh)   shift 2; exec sh -c "$1" ;;     # sh -c '<Skript>' läuft wirklich
      tar)  exec "$@" ;;
      ping) exit 0 ;;
    esac ;;
  inspect)
    case "$*" in
      *State.StartedAt*)    cat "$STUB/started_at" ;;
      *State.Running*)      echo true ;;
      *image.revision*)     cat "$STUB/image_rev" ;;
      *HostConfig.CapAdd*)  echo "[CAP_NET_ADMIN] /dev/net/tun" ;;
    esac ;;
  port) echo "8000/tcp -> 0.0.0.0:8844" ;;
  logs) echo ">>> WireGuard up." ;;
  pull) exit 0 ;;
esac
''',
    "php": r'''#!/usr/bin/env bash
# update_container: der Container läuft danach mit dem Image aus next_image_rev.
echo "$*" >> "$STUB/php.log"
cat "$STUB/next_image_rev" > "$STUB/image_rev"
''',
    "wg": '#!/usr/bin/env bash\nprintf "schluessel\\t%s\\n" "$(/bin/date +%s)"\n',
    "python": '#!/usr/bin/env bash\nexec python3 "$@"\n',
    "gh": '#!/usr/bin/env bash\ncat "$STUB/gh_out"\n',
    "npm": "#!/usr/bin/env bash\nexit 0\n",
    "sleep": r'''#!/usr/bin/env bash
# Nicht wirklich warten. Optional: nach N Aufrufen ändert sich die Welt
# (Datei after_sleeps: "<N>", dann wird after_sleeps.sh ausgeführt).
n=$(( $(cat "$STUB/sleeps" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$STUB/sleeps"
[ -f "$STUB/after_sleeps" ] && [ "$n" -ge "$(cat "$STUB/after_sleeps")" ] && bash "$STUB/after_sleeps.sh"
exit 0
''',
    "date": r'''#!/usr/bin/env bash
# Feste Uhrzeit aus der Datei now ("HH MM Wochentag"), damit die Sperrfenster nicht
# vom Testzeitpunkt abhängen.
read -r H M U < "$STUB/now"
case "${*: -1}" in
  +%H) echo "$H" ;; +%M) echo "$M" ;; +%u) echo "$U" ;; +%H:%M:%S) echo "$H:$M:00" ;;
  *) exec /bin/date "$@" ;;
esac
''',
    "curl": r'''#!/usr/bin/env bash
# Die API des Managers. Zustand: loaded_rev (Datei) und HOT_REV im „Container".
out="" url="" post=0
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift ;;
    -X) [ "$2" = POST ] && post=1; shift ;;
    -m|-w) shift ;;
    http*) url="$1" ;;
  esac
  shift
done
echo "$post $url" >> "$STUB/curl.log"
hot=$(cat "$ROOT/app/HOT_REV" 2>/dev/null || true)
case "$url" in
  */api/quest/runtime)
    [ -f "$STUB/no_runtime" ] && exit 22
    if [ -f "$STUB/old_backend" ]; then
      printf '{"image_rev": "%s", "hot_rev": "%s"}' "$(cat "$STUB/image_rev")" "$hot"
    else
      printf '{"image_rev": "%s", "hot_rev": "%s", "loaded_rev": "%s"}' \
        "$(cat "$STUB/image_rev")" "$hot" "$(cat "$STUB/loaded_rev" 2>/dev/null)"
    fi ;;
  */api/system/running) cat "$STUB/running.json" ;;
  */api/health) echo '{"status":"ok"}' ;;
  */api/quest/status) echo '{"decision":{"action":"idle","reason":"alles voll"},"last_error":"","runtime":{}}' ;;
  */api/quest/reload*)
    code=$(head -1 "$STUB/reload_codes"); sed -i 1d "$STUB/reload_codes"; code=${code:-200}
    rev="${url##*rev=}"
    if [ "$code" = 200 ] || [ "$code" = lost ]; then
      # Ein Image mit loaded_rev vermerkt den Stand selbst, ein älteres nicht.
      [ -f "$STUB/old_backend" ] || { echo "$rev" > "$STUB/loaded_rev"; echo "$rev" > "$ROOT/app/HOT_REV"; }
    fi
    [ "$code" = lost ] && exit 28              # Antwort kommt nie an
    echo '{"detail":"SyntaxError: kaputt"}' > "$out"
    printf '%s' "$code" ;;
esac
''',
}


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


class World:
    """Wegwerf-Repo mit origin, „Container"-Verzeichnis und Attrappen im PATH."""

    def __init__(self, tmp: Path):
        self.repo, self.stub, self.root = tmp / "work", tmp / "stub", tmp / "container"
        origin = tmp / "origin.git"
        self.stub.mkdir()
        _git(tmp, "init", "-q", "--bare", "-b", "master", str(origin))
        _git(tmp, "clone", "-q", str(origin), str(self.repo))
        _git(self.repo, "config", "user.email", "test@example.invalid")
        _git(self.repo, "config", "user.name", "Test")
        shutil.copytree(BIN, self.repo / "bin")
        for rel in ("backend/quest.py", "backend/quest_manager.py", "backend/models.py",
                    "frontend/src/app.ts", "tests/test_x.py", "STAND.md"):
            path = self.repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("stand = 1\n")
        (self.repo / ".gitignore").write_text("frontend/dist/\n.venv/\n")
        self.base = self.commit("Stand des Images")
        (self.repo / "frontend/dist").mkdir()
        (self.repo / "frontend/dist/index.html").write_text("neues Frontend")
        self.fake_python(0)
        # Der „Container": Code und Frontend aus dem Image
        (self.root / "app/backend").mkdir(parents=True)
        (self.root / "app/frontend/dist").mkdir(parents=True)
        for name in ("quest.py", "quest_manager.py"):
            (self.root / "app/backend" / name).write_text("stand = 1\n")
        (self.root / "app/frontend/dist/index.html").write_text("altes Frontend")
        (self.root / "template.xml").write_text(
            "<ExtraParams>--cap-add=NET_ADMIN --device=/dev/net/tun</ExtraParams>\n")
        (self.root / "cron").write_text("# Kommentar\n45 6 * * * /usr/local/emhttp/x >/dev/null\n")
        (self.root / "backup.cron").write_text(
            "# Appdata.Backup cron settings\n30 7 * * 1 php /usr/local/emhttp/plugins/"
            "appdata.backup/scripts/backup.php scheduled > /dev/null 2>&1\n")
        for name, body in STUBS.items():
            exe = self.stub / name
            exe.write_text(body)
            exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        self.write("image_rev", self.base)
        self.write("next_image_rev", self.base)
        self.write("loaded_rev", "")
        self.write("started_at", "2026-12-13T00:47:01Z")
        self.write("running.json", json.dumps({"running": {}}))
        self.write("reload_codes", "200\n")
        self.write("gh_out", f"{self.base} completed success\n")
        self.write("now", "13 05 3\n")                     # Mittwoch, 13:05 Uhr

    def write(self, name, text):
        (self.stub / name).write_text(text)

    def fake_python(self, rc):
        exe = self.repo / ".venv/bin/python"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text(f"#!/usr/bin/env bash\nexit {rc}\n")
        exe.chmod(0o755)

    def commit(self, message, *changed, content=None):
        for rel in changed:
            with open(self.repo / rel, "a") as fh:
                fh.write(content if content is not None else f"# {message}\n")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", message)
        _git(self.repo, "push", "-q", "origin", "master")
        return _git(self.repo, "rev-parse", "HEAD")

    def run(self, script, *args):
        env = {**os.environ, "PATH": f"{self.stub}:{os.environ['PATH']}", "STUB": str(self.stub),
               "ROOT": str(self.root), "MINER_API": "http://api.test", "MINER_SSH": "host",
               "MINER_CONTAINER": "ct", "MINER_APP_DIR": str(self.root / "app"),
               "MINER_STAGE_DIR": str(self.root / "stage"),
               "MINER_TEMPLATE": str(self.root / "template.xml"),
               "MINER_AUTO_UPDATE_CRON": str(self.root / "cron"),
               "MINER_BACKUP_CRON": str(self.root / "backup.cron")}
        return subprocess.run(["bash", str(self.repo / "bin" / script), *args], cwd=self.repo,
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)

    # ---- was am Ende im „Container" steht
    def code(self, name="quest.py") -> str:
        return (self.root / "app/backend" / name).read_text()

    def repo_code(self, name="quest.py") -> str:
        return (self.repo / "backend" / name).read_text()

    def hot_rev(self) -> str:
        f = self.root / "app/HOT_REV"
        return f.read_text().strip() if f.exists() else ""

    def frontend(self) -> str:
        return (self.root / "app/frontend/dist/index.html").read_text()

    def posts(self) -> list:
        log = self.stub / "curl.log"
        return [line[2:] for line in (log.read_text().splitlines() if log.exists() else [])
                if line.startswith("1 ")]

    def recreated(self) -> int:
        log = self.stub / "php.log"
        return len(log.read_text().splitlines()) if log.exists() else 0

    def ssh_calls(self) -> int:
        log = self.stub / "ssh.log"
        return len(log.read_text().splitlines()) if log.exists() else 0


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


OLD = "stand = 1\n"


# ------------------------------------------------------------------ quest-hot.sh
def test_hot_swap_puts_the_new_code_in_place_and_records_the_revision(world):
    head = world.commit("Quest-Fix", "backend/quest_manager.py")

    res = world.run("quest-hot.sh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert world.code("quest_manager.py") == world.repo_code("quest_manager.py") != OLD
    assert world.hot_rev() == head
    assert world.posts() == [f"http://api.test/api/quest/reload?rev={head}"]
    assert "Container nicht neu gestartet" in res.stdout


def test_hot_swap_records_the_revision_itself_on_an_image_that_does_not(world):
    head = world.commit("Quest-Fix", "backend/quest.py")
    world.write("old_backend", "")

    res = world.run("quest-hot.sh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert world.code() == world.repo_code() and world.hot_rev() == head


def test_hot_swap_refuses_when_another_backend_file_changed(world):
    world.commit("Modell geändert", "backend/models.py", "backend/quest.py")

    res = world.run("quest-hot.sh")

    assert res.returncode == 1
    assert "backend/models.py" in res.stderr and "bin/rollout.sh" in res.stderr
    assert world.code() == OLD and world.posts() == []


def test_hot_swap_changes_nothing_when_the_container_cannot_compile_the_code(world):
    world.commit("kaputt", "backend/quest.py", content="def (:\n")

    res = world.run("quest-hot.sh")

    assert res.returncode == 1 and "nicht übersetzen" in res.stderr
    assert world.code() == OLD and world.hot_rev() == "" and world.posts() == []


def test_hot_swap_puts_the_old_files_back_when_the_new_code_does_not_load(world):
    world.commit("Quest-Fix", "backend/quest.py", "frontend/src/app.ts")
    world.write("reload_codes", "500\n")

    res = world.run("quest-hot.sh")

    assert res.returncode == 1
    assert "Alter Code läuft weiter" in res.stderr and "SyntaxError: kaputt" in res.stderr
    assert world.code() == OLD and world.hot_rev() == ""
    assert world.frontend() == "altes Frontend"       # erst nach geglücktem Laden kopieren


def test_hot_swap_retries_while_the_old_manager_has_not_stopped(world):
    head = world.commit("Quest-Fix", "backend/quest.py")
    world.write("reload_codes", "409\n409\n200\n")

    res = world.run("quest-hot.sh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert len(world.posts()) == 3 and world.hot_rev() == head


def test_interrupted_hot_swap_is_completed_by_the_next_run(world):
    head = world.commit("Quest-Fix", "backend/quest.py")
    world.write("reload_codes", "409\n" * 20)

    first = world.run("quest-hot.sh")

    # Die neuen Dateien liegen schon am Platz, geladen ist nichts: der Stand darf
    # noch nicht als erreicht gelten.
    assert first.returncode == 1 and "KEIN Quest-Manager" in first.stderr
    assert world.code() != OLD and world.hot_rev() == ""

    second = world.run("quest-hot.sh")

    assert second.returncode == 0, second.stdout + second.stderr
    assert world.hot_rev() == head and len(world.posts()) == 21


def test_failed_reload_after_an_interrupted_run_restores_the_loaded_code(world):
    world.commit("Quest-Fix", "backend/quest.py")
    world.write("reload_codes", "409\n" * 20 + "500\n")
    assert world.run("quest-hot.sh").returncode == 1      # abgebrochen, neue Dateien am Platz

    res = world.run("quest-hot.sh")

    # Zurück kommt der Code, der im Speicher läuft (Stand 1), nicht der halb getauschte.
    assert res.returncode == 1 and "alte Dateien sind zurück" in res.stderr
    assert world.code() == OLD


def test_hot_swap_counts_as_done_when_only_the_answer_got_lost(world):
    head = world.commit("Quest-Fix", "backend/quest.py")
    world.write("reload_codes", "lost\n")

    res = world.run("quest-hot.sh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert world.code() == world.repo_code() and world.hot_rev() == head


def test_hot_swap_with_an_unclear_outcome_restores_nothing(world):
    world.commit("Quest-Fix", "backend/quest.py")
    world.write("reload_codes", "lost\n")
    world.write("old_backend", "")       # dieses Image kann nicht sagen, was geladen ist

    res = world.run("quest-hot.sh")

    assert res.returncode == 1 and "unklar" in res.stderr
    assert world.code() == world.repo_code()


def test_hot_swap_of_frontend_only_copies_files_without_reloading(world):
    head = world.commit("Anzeige", "frontend/src/app.ts")

    res = world.run("quest-hot.sh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert world.frontend() == "neues Frontend" and world.hot_rev() == head
    assert world.code() == OLD and world.posts() == []

    again = world.run("quest-hot.sh")
    assert again.returncode == 0 and "nichts zu tun" in again.stdout


def test_hot_swap_needs_a_pushed_and_tested_state(world):
    world.commit("Quest-Fix", "backend/quest.py")
    (world.repo / "backend/quest.py").write_text("nicht_committet = 1\n")
    assert world.run("quest-hot.sh").returncode == 1
    assert world.ssh_calls() == 0

    _git(world.repo, "checkout", "--", "backend/quest.py")
    world.fake_python(1)                                  # Tests schlagen fehl
    res = world.run("quest-hot.sh")
    assert res.returncode == 1 and "Tests schlagen fehl" in res.stderr
    assert world.code() == OLD and world.posts() == []


def test_hot_swap_with_docs_only_changes_does_nothing(world):
    world.commit("Doku", "STAND.md")

    res = world.run("quest-hot.sh")

    assert res.returncode == 0 and "nichts zu tun" in res.stdout
    assert world.ssh_calls() == 0


# ------------------------------------------------------------------ rollout.sh
def _built(world):
    head = world.commit("Neues Feature", "backend/models.py")
    world.write("gh_out", f"{head} completed success\n")
    world.write("next_image_rev", head)
    return head


def test_rollout_recreates_the_container_when_no_account_is_running(world):
    head = _built(world)

    res = world.run("rollout.sh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert world.recreated() == 1
    assert f"Ausgerollt: {head[:7]}" in res.stdout


def test_rollout_refuses_while_accounts_are_running(world):
    _built(world)
    world.write("running.json", json.dumps({"running": {"a": True, "b": True, "c": False}}))

    res = world.run("rollout.sh")

    assert res.returncode == 1 and "2 Accounts laufen" in res.stderr
    assert world.recreated() == 0


def test_rollout_does_not_touch_the_container_when_the_build_failed(world):
    head = world.commit("Neues Feature", "backend/models.py")
    world.write("gh_out", f"{head} completed failure\n")

    res = world.run("rollout.sh")

    assert res.returncode == 1 and "fehlgeschlagen" in res.stderr
    assert world.recreated() == 0


def test_rollout_reports_a_container_that_came_up_with_the_wrong_image(world):
    _built(world)
    world.write("next_image_rev", world.base)     # das Neuerstellen wechselt das Image nicht

    res = world.run("rollout.sh")

    assert res.returncode == 1 and "Prüfung fehlgeschlagen" in res.stderr
    assert "erwartet" in res.stdout


@pytest.mark.parametrize("now, reason", [
    ("06 40 3", "Auto-Update"),          # Unraid erstellt um 06:45 Uhr selbst neu
    ("06 58 3", "Auto-Update"),
    ("07 22 1", "Appdata-Backup"),       # das Backup hält montags um 07:30 Uhr die Container an
    ("07 41 1", "Appdata-Backup"),
])
def test_rollout_keeps_out_of_unraids_own_maintenance_windows(world, now, reason):
    _built(world)
    world.write("now", now + "\n")

    res = world.run("rollout.sh")

    assert res.returncode == 1 and reason in res.stderr
    assert world.recreated() == 0


@pytest.mark.parametrize("now", [
    "04 10 1",      # hier lag das Fenster, solange es fest im Skript stand
    "07 25 2",      # dienstags läuft kein Backup
    "08 30 1",      # montags, das Backup ist aber schon fertig
])
def test_rollout_takes_the_backup_time_from_the_host_not_from_a_fixed_window(world, now):
    head = _built(world)
    world.write("now", now + "\n")

    res = world.run("rollout.sh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert world.recreated() == 1 and f"Ausgerollt: {head[:7]}" in res.stdout


@pytest.mark.parametrize("cron, now, refused", [
    ("30 7 * * 1,4", "07 25 4", True),      # mehrere Tage
    ("30 7 * * 1-5", "07 25 3", True),      # Bereich
    ("30 7 * * 1-5", "07 25 6", False),
    ("0 3 * * 0", "03 05 7", True),         # Sonntag heißt in cron 0 …
    ("0 3 * * 7", "03 05 7", True),         # … oder 7
    ("30 7 * * *", "07 25 6", True),        # täglich
    ("30 7 * * mon", "07 25 6", True),      # unlesbarer Tag: lieber einmal zu oft warten
])
def test_rollout_understands_the_days_of_the_backup_schedule(world, cron, now, refused):
    _built(world)
    (world.root / "backup.cron").write_text(f"{cron} php backup.php scheduled > /dev/null 2>&1\n")
    world.write("now", now + "\n")

    res = world.run("rollout.sh")

    assert world.recreated() == (0 if refused else 1), res.stdout + res.stderr
    assert ("Appdata-Backup" in res.stderr) == refused


@contextlib.contextmanager
def _backup_running():
    """Ein echter Prozess mit der Befehlszeile, mit der cron das Backup-Plugin startet."""
    proc = subprocess.Popen(
        ["bash", "-c", 'exec -a "php /usr/local/emhttp/plugins/appdata.backup/scripts/backup.php '
                       'scheduled" /bin/sleep 120'])
    try:
        yield
    finally:
        proc.kill()
        proc.wait()


def test_rollout_stays_away_while_the_backup_is_still_running(world):
    _built(world)
    world.write("now", "08 10 1\n")          # das Startfenster ist vorbei, das Backup läuft noch

    with _backup_running():
        res = world.run("rollout.sh")

    assert res.returncode == 1 and "Appdata-Backup" in res.stderr, res.stdout + res.stderr
    assert world.recreated() == 0


def test_rollout_checks_the_maintenance_window_again_after_waiting(world):
    _built(world)
    world.write("now", "05 30 3\n")
    world.write("running.json", json.dumps({"running": {"a": True}}))
    # Nach drei Warte-Runden ist kein Account mehr da, inzwischen ist es aber 06:44 Uhr.
    world.write("after_sleeps", "3")
    world.write("after_sleeps.sh",
                'echo \'{"running": {}}\' > "$STUB/running.json"; echo "06 44 3" > "$STUB/now"\n')

    res = world.run("rollout.sh", "--wait")

    assert res.returncode == 1 and "Auto-Update" in res.stderr, res.stdout + res.stderr
    assert world.recreated() == 0


def test_rollout_waits_for_the_accounts_to_stop_when_asked_to(world):
    head = _built(world)
    world.write("running.json", json.dumps({"running": {"a": True}}))
    world.write("after_sleeps", "2")
    world.write("after_sleeps.sh", 'echo \'{"running": {}}\' > "$STUB/running.json"\n')

    res = world.run("rollout.sh", "--wait")

    assert res.returncode == 0, res.stdout + res.stderr
    assert world.recreated() == 1 and f"Ausgerollt: {head[:7]}" in res.stdout


@pytest.mark.parametrize("args", [("check",), ("--chek",), ("--wait", "--force")])
def test_rollout_refuses_arguments_it_does_not_know(world, args):
    _built(world)

    res = world.run("rollout.sh", *args)

    assert res.returncode == 1
    assert world.recreated() == 0 and world.ssh_calls() == 0


def test_rollout_check_mode_only_looks(world):
    res = world.run("rollout.sh", "--check")

    assert res.returncode == 0 and "Alles in Ordnung" in res.stdout
    assert world.recreated() == 0
