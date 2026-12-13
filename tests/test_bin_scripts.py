# -*- coding: utf-8 -*-
"""bin/quest-hot.sh und bin/rollout.sh gegen Attrappen für ssh, curl, gh, npm, sleep.

Die Skripte laufen echt (bash) in einem kleinen Wegwerf-Repo mit eigenem `origin`.
Geprüft wird, was sie am Container tun würden: welche Befehle über ssh gehen, in
welcher Reihenfolge, und womit sie enden.
"""
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"

SSH_STUB = r'''#!/usr/bin/env bash
# Protokolliert den Befehl und antwortet wie der Docker-Host.
cmd="${*: -1}"
printf '%s\n' "$cmd" | tr '\n' ' ' >> "$STUB/ssh.log"; echo >> "$STUB/ssh.log"
[ -t 0 ] || cat > /dev/null
case "$cmd" in
  *py_compile*)            exit "$(cat "$STUB/compile_rc" 2>/dev/null || echo 0)" ;;
  *State.StartedAt*)       cat "$STUB/started_at" ;;
  *State.Running*)         echo true ;;
  *image.revision*)        cat "$STUB/image_rev" ;;
  *docker_update.cron*)    echo "45 6 * * * /usr/local/emhttp/x >/dev/null 2>&1" ;;
  *HostConfig.CapAdd*)     echo "[CAP_NET_ADMIN] /dev/net/tun" ;;
  *"docker port"*)         echo "8000/tcp -> 0.0.0.0:8844" ;;
  *"docker logs"*)         exit 1 ;;                       # grep -q '^!!!' findet nichts
  *latest-handshakes*)     /bin/date +%s ;;
  *update_container*)      cat "$STUB/next_image_rev" > "$STUB/image_rev" ;;
esac
exit 0
'''

CURL_STUB = r'''#!/usr/bin/env bash
# Antwortet wie die API des Managers.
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
case "$url" in
  */api/quest/runtime) [ -f "$STUB/no_runtime" ] && exit 22; cat "$STUB/runtime.json" ;;
  */api/system/running) cat "$STUB/running.json" ;;
  */api/health) echo '{"status":"ok"}' ;;
  */api/quest/status) echo '{"decision":{"action":"idle","reason":"alles voll"},"last_error":"","runtime":{"hot_rev":"x","loaded_at":"t"}}' ;;
  */api/quest/reload)
    code=$(head -1 "$STUB/reload_codes"); sed -i 1d "$STUB/reload_codes"
    echo '{"detail":"SyntaxError: kaputt"}' > "$out"
    printf '%s' "${code:-200}" ;;
esac
'''

DATE_STUB = r'''#!/usr/bin/env bash
# Feste Uhrzeit (Mittwoch 13:05 Uhr), damit die Sperrfenster nicht vom Testzeitpunkt abhängen.
case "${*: -1}" in
  +%H) echo 13 ;; +%M) echo 05 ;; +%u) echo 3 ;; +%H:%M:%S) echo 13:05:00 ;;
  *) exec /bin/date "$@" ;;
esac
'''


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


class World:
    """Wegwerf-Repo mit origin, Attrappen im PATH und dem Protokoll ihrer Aufrufe."""

    def __init__(self, tmp: Path):
        self.repo, self.stub = tmp / "work", tmp / "stub"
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
            path.write_text("v1\n")
        (self.repo / ".gitignore").write_text("frontend/dist/\n.venv/\n")
        self.base = self.commit("Stand des Images")
        (self.repo / "frontend/dist").mkdir()
        (self.repo / "frontend/dist/index.html").write_text("<html></html>")
        self.fake_python(0)
        for name, body in (("ssh", SSH_STUB), ("curl", CURL_STUB), ("date", DATE_STUB),
                           ("gh", '#!/usr/bin/env bash\ncat "$STUB/gh_out"\n'),
                           ("npm", "#!/usr/bin/env bash\nexit 0\n"),
                           ("sleep", "#!/usr/bin/env bash\nexit 0\n")):
            exe = self.stub / name
            exe.write_text(body)
            exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        self.write("image_rev", self.base)
        self.write("next_image_rev", self.base)
        self.write("started_at", "2026-12-13T00:47:01Z")
        self.write("runtime.json", json.dumps({"hot_rev": "", "image_rev": self.base}))
        self.write("running.json", json.dumps({"running": {}}))
        self.write("reload_codes", "200\n")
        self.write("gh_out", f"{self.base} completed success\n")

    def write(self, name, text):
        (self.stub / name).write_text(text)

    def fake_python(self, rc):
        exe = self.repo / ".venv/bin/python"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text(f"#!/usr/bin/env bash\nexit {rc}\n")
        exe.chmod(0o755)

    def commit(self, message, *changed):
        for rel in changed:
            with open(self.repo / rel, "a") as fh:
                fh.write(message + "\n")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", message)
        _git(self.repo, "push", "-q", "origin", "master")
        return _git(self.repo, "rev-parse", "HEAD")

    def run(self, script, *args):
        env = {**os.environ, "PATH": f"{self.stub}:{os.environ['PATH']}", "STUB": str(self.stub),
               "MINER_API": "http://api.test", "MINER_SSH": "host", "MINER_CONTAINER": "ct"}
        return subprocess.run(["bash", str(self.repo / "bin" / script), *args], cwd=self.repo,
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)

    def ssh(self) -> list:
        log = self.stub / "ssh.log"
        return log.read_text().splitlines() if log.exists() else []

    def posts(self) -> list:
        log = self.stub / "curl.log"
        return [line[2:] for line in (log.read_text().splitlines() if log.exists() else [])
                if line.startswith("1 ")]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def _index(lines, needle):
    return next(i for i, line in enumerate(lines) if needle in line)


# ------------------------------------------------------------------ quest-hot.sh
def test_hot_swap_compiles_in_the_container_then_swaps_then_reloads(world):
    head = world.commit("Quest-Fix", "backend/quest_manager.py")

    res = world.run("quest-hot.sh")

    assert res.returncode == 0, res.stdout + res.stderr
    ssh = world.ssh()
    compile_at, swap_at = _index(ssh, "py_compile"), _index(ssh, "cp -p $f $f.hotprev")
    assert compile_at < swap_at
    assert f"echo {head} > /app/HOT_REV" in ssh[swap_at]
    assert world.posts() == ["http://api.test/api/quest/reload"]
    assert "Container nicht neu gestartet" in res.stdout


def test_hot_swap_refuses_when_another_backend_file_changed(world):
    world.commit("Modell geändert", "backend/models.py", "backend/quest.py")

    res = world.run("quest-hot.sh")

    assert res.returncode == 1
    assert "backend/models.py" in res.stderr and "bin/rollout.sh" in res.stderr
    assert not any("docker exec" in line for line in world.ssh())
    assert world.posts() == []


def test_hot_swap_changes_nothing_when_the_container_cannot_compile_the_code(world):
    world.commit("Quest-Fix", "backend/quest.py")
    world.write("compile_rc", "1")

    res = world.run("quest-hot.sh")

    assert res.returncode == 1
    assert not any("hotprev" in line for line in world.ssh())
    assert world.posts() == []


def test_hot_swap_puts_the_old_files_back_when_the_new_code_does_not_load(world):
    world.commit("Quest-Fix", "backend/quest.py")
    world.write("reload_codes", "500\n")

    res = world.run("quest-hot.sh")

    assert res.returncode == 1
    assert "Alter Code läuft weiter" in res.stderr and "SyntaxError: kaputt" in res.stderr
    ssh = world.ssh()
    swap_at = _index(ssh, "cp -p $f $f.hotprev")
    restore_at = _index(ssh, "cp -p $f.hotprev $f")
    assert swap_at < restore_at
    assert "rm -f /app/HOT_REV" in ssh[restore_at]      # vorher gab es keinen Hot-Stand


def test_hot_swap_retries_while_the_old_manager_has_not_stopped(world):
    world.commit("Quest-Fix", "backend/quest.py")
    world.write("reload_codes", "409\n409\n200\n")

    res = world.run("quest-hot.sh")

    assert res.returncode == 0, res.stdout + res.stderr
    assert len(world.posts()) == 3
    assert not any("cp -p $f.hotprev $f" in line for line in world.ssh())


def test_hot_swap_of_frontend_only_copies_files_without_reloading(world):
    head = world.commit("Anzeige", "frontend/src/app.ts")

    res = world.run("quest-hot.sh")

    assert res.returncode == 0, res.stdout + res.stderr
    ssh = world.ssh()
    assert any("tar -C /app/frontend/dist -xf -" in line for line in ssh)
    assert any(f"echo {head} > /app/HOT_REV" in line for line in ssh)
    assert not any("py_compile" in line for line in ssh)
    assert world.posts() == []


def test_hot_swap_needs_a_pushed_and_tested_state(world):
    world.commit("Quest-Fix", "backend/quest.py")
    (world.repo / "backend/quest.py").write_text("nicht committet\n")
    assert world.run("quest-hot.sh").returncode == 1
    assert world.ssh() == []

    _git(world.repo, "checkout", "--", "backend/quest.py")
    world.fake_python(1)                                  # Tests schlagen fehl
    res = world.run("quest-hot.sh")
    assert res.returncode == 1 and "Tests schlagen fehl" in res.stderr
    assert not any("docker exec" in line for line in world.ssh())


def test_hot_swap_with_docs_only_changes_does_nothing(world):
    world.commit("Doku", "STAND.md")

    res = world.run("quest-hot.sh")

    assert res.returncode == 0 and "nichts geändert" in res.stdout
    assert not any("docker exec" in line for line in world.ssh())


# ------------------------------------------------------------------ rollout.sh
def test_rollout_recreates_the_container_when_no_account_is_running(world):
    head = world.commit("Neues Feature", "backend/models.py")
    world.write("gh_out", f"{head} completed success\n")
    world.write("next_image_rev", head)

    res = world.run("rollout.sh")

    assert res.returncode == 0, res.stdout + res.stderr
    ssh = world.ssh()
    assert sum("update_container ct" in line for line in ssh) == 1
    assert f"Ausgerollt: {head[:7]}" in res.stdout


def test_rollout_refuses_while_accounts_are_running(world):
    head = world.commit("Neues Feature", "backend/models.py")
    world.write("gh_out", f"{head} completed success\n")
    world.write("running.json", json.dumps({"running": {"a": True, "b": True, "c": False}}))

    res = world.run("rollout.sh")

    assert res.returncode == 1 and "2 Accounts laufen" in res.stderr
    assert not any("update_container" in line for line in world.ssh())


def test_rollout_does_not_touch_the_container_when_the_build_failed(world):
    head = world.commit("Neues Feature", "backend/models.py")
    world.write("gh_out", f"{head} completed failure\n")

    res = world.run("rollout.sh")

    assert res.returncode == 1 and "fehlgeschlagen" in res.stderr
    assert not any("update_container" in line for line in world.ssh())


def test_rollout_reports_a_container_that_came_up_with_the_wrong_image(world):
    head = world.commit("Neues Feature", "backend/models.py")
    world.write("gh_out", f"{head} completed success\n")
    # next_image_rev bleibt der alte Stand: das Neuerstellen hat das Image nicht gewechselt.

    res = world.run("rollout.sh")

    assert res.returncode == 1 and "Prüfung fehlgeschlagen" in res.stderr
    assert "erwartet" in res.stdout
