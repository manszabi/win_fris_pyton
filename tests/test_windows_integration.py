"""Vegponttol vegpontig, valodi Windowson: a feladatutemezo, a tray es a leallitas.

A tobbi teszt hamis Windows-reteggel dolgozik, tehat csak azt ellenorzi, hogy a
program azt kuldi-e, amit *gondolunk*. Itt a Windows maga mondja meg, elfogadja-e.

A kijelzohoz egyik teszt sem nyul (``enforce_default: false``, jatekok nelkul).
Ami a gepen mast is modosithatna (idegen folyamat leallitasa, ideiglenes
felhasznalo), az csak a CI eldobhato gepen fut le.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import subprocess
import sys
import textwrap
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import psutil
import pytest

from refreshswitcher import scheduler, single_instance, stopsignal
from refreshswitcher.stopsignal import StopOutcome
from refreshswitcher.syswake import WM_ENDSESSION, WM_QUERYENDSESSION

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="valodi Windows kell hozza")

only_in_ci = pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") != "true", reason="a gep mas programjait is erinthetne"
)

ROOT = Path(__file__).resolve().parent.parent
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


def _wait_for(condition, timeout: float = 30.0):
    """Megvarja, hogy a feltetel igaz legyen; az erteket adja vissza."""
    deadline = time.monotonic() + timeout
    while not (value := condition()) and time.monotonic() < deadline:
        time.sleep(0.1)
    return value


# --- a tray, kulon folyamatban ------------------------------------------------------


class _Tray:
    """Egy valodi peldany, sajat mutex- es esemenynevvel, naploval es configgal."""

    # A nevek a szulo tesztbol jonnek: a gepen esetleg futo programot nem erinti.
    CODE = """
        import sys
        from refreshswitcher import single_instance, stopsignal
        single_instance.MUTEX_NAME, stopsignal.STOP_EVENT_NAME = sys.argv[1:3]
        from refreshswitcher.cli import main
        sys.exit(main(["tray"]))
    """

    def __init__(self, folder: Path) -> None:
        self.log = folder / "app.log"
        config = folder / "config.json"
        config.write_text('{"enforce_default": false, "log_level": "DEBUG"}', encoding="utf-8")
        self._env = {
            **os.environ,
            "PYSTRAY_BACKEND": "win32",  # a tobbi teszt a hamis hatteret allitja be
            "REFRESHSWITCHER_CONFIG": str(config),
            "REFRESHSWITCHER_LOG": str(self.log),
        }
        self._processes: list[subprocess.Popen] = []

    def start(self) -> subprocess.Popen:
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                textwrap.dedent(self.CODE),
                single_instance.MUTEX_NAME,
                stopsignal.STOP_EVENT_NAME,
            ],
            cwd=ROOT,
            env=self._env,
        )
        self._processes.append(process)
        return process

    def windows(self) -> list[int]:
        """A pystray ablakai. (A venv Pythonja gyerekfolyamatot indit, ezert az osoket is nezzuk.)"""
        import win32gui
        import win32process

        pids = set()
        for process in self._processes:
            with contextlib.suppress(psutil.Error):
                pids |= {process.pid, *(p.pid for p in psutil.Process(process.pid).children(recursive=True))}
        found: list[int] = []

        def _collect(handle, _context):
            if win32process.GetWindowThreadProcessId(handle)[
                1
            ] in pids and "SystemTrayIcon" in win32gui.GetClassName(handle):
                found.append(handle)
            return True

        win32gui.EnumWindows(_collect, None)
        return found

    def text(self) -> str:
        return self.log.read_text(encoding="utf-8") if self.log.exists() else "(nincs naplo)"

    def close(self) -> None:
        for process in self._processes:
            if process.poll() is None:
                process.kill()
            process.wait(10)


@pytest.fixture
def running_tray(tmp_path):
    """Elinditott tray, aminek mar a figyelociklusa is fut."""
    tray = _Tray(tmp_path)
    tray.process = tray.start()
    try:
        ready = _wait_for(lambda: "Figyelociklus indul" in tray.text() or tray.process.poll() is not None)
        assert ready and tray.process.poll() is None, tray.text()
        yield tray
    finally:
        tray.close()


def test_stop_command_ends_the_real_program(running_tray):
    assert stopsignal.instance_running() is True
    assert stopsignal.request_stop(20.0) is StopOutcome.STOPPED
    assert running_tray.process.wait(10) == 0, running_tray.text()
    assert stopsignal.instance_running() is False
    assert "Figyelociklus leallt" in running_tray.text(), "a szabalyos kilepes elmaradt"
    assert "Traceback" not in running_tray.text(), running_tray.text()


def test_second_instance_exits_at_once(running_tray):
    assert running_tray.start().wait(30) == 3
    assert running_tray.process.poll() is None, "az elsonek tovabb kell futnia"


def test_logoff_ends_the_program_properly(running_tray):
    """A regi valtozat 0-t ("ne allj le") valaszolt, es nem is lepett ki."""
    import win32gui

    windows = running_tray.windows()
    assert windows, "a tray ablaka nem talalhato"
    for handle in windows:
        # A valasz also 32 bitje szamit (BOOL).
        assert win32gui.SendMessage(handle, WM_QUERYENDSESSION, 0, 0) & 0xFFFFFFFF == 1
    assert running_tray.process.poll() is None, "a kerdes meg nem kilepes: masik program meg lemondhatja"

    for handle in windows:
        with contextlib.suppress(win32gui.error):  # az elso uzenet utan mar kilephetett
            win32gui.SendMessage(handle, WM_ENDSESSION, 1, 0)
    assert running_tray.process.wait(15) == 0, running_tray.text()
    assert "munkamenet veget er" in running_tray.text()
    assert "Figyelociklus leallt" in running_tray.text()


# --- a feladatutemezo -----------------------------------------------------------------


@pytest.fixture
def own_task(monkeypatch):
    """Egyedi feladatnev, hogy a telepitett valodi feladat erintetlen maradjon."""
    monkeypatch.setattr(scheduler, "TASK_NAME", f"RefreshSwitcher-teszt-{uuid.uuid4().hex}")
    yield scheduler.TASK_NAME
    scheduler._run(["schtasks", "/delete", "/tn", scheduler.TASK_NAME, "/f"])


def _stored_task() -> ET.Element:
    """A feladat ugy, ahogy a Windows eltarolta."""
    result = scheduler._run(["schtasks", "/query", "/tn", scheduler.TASK_NAME, "/xml"])
    assert result.ok, result.message
    # Az elso sor UTF-16-ot allit, a konzolra viszont mas kodolassal irja ki.
    return ET.fromstring(result.stdout[result.stdout.index("<Task") :])  # noqa: S314


def test_windows_accepts_the_task(own_task):
    result = scheduler.install()
    assert result.ok, result.message

    def _setting(path: str) -> str | None:
        element = _stored_task().find("/".join(f"t:{part}" for part in path.split("/")), NS)
        return None if element is None else element.text

    assert _setting("Settings/ExecutionTimeLimit") == "PT0S"
    assert _setting("Settings/DisallowStartIfOnBatteries") == "false"
    assert _setting("Settings/StopIfGoingOnBatteries") == "false"
    assert _setting("Principals/Principal/LogonType") == "InteractiveToken"
    assert _setting("Triggers/LogonTrigger/UserId"), "barki bejelentkezesekor elindulna"
    assert _setting("Actions/Exec/Command") == scheduler.launch_target()[0]

    assert scheduler.query().ok
    assert scheduler.remove().ok
    assert not scheduler.query().ok


def test_reinstalling_overwrites_the_old_style_task(own_task):
    """A regi, 72 oras korlatos feladatbol az ujratelepites csinal rendeset."""
    old = scheduler._run(
        ["schtasks", "/create", "/tn", own_task, "/tr", "cmd /c exit", "/sc", "onlogon", "/it", "/f"]
    )
    if old.access_denied:
        pytest.skip("a regi forma rendszergazdai jogot kivan")
    assert _stored_task().findtext("t:Settings/t:ExecutionTimeLimit", namespaces=NS) != "PT0S"
    assert _stored_task().findtext("t:Settings/t:StopIfGoingOnBatteries", "true", NS) == "true"

    assert scheduler.install().ok
    assert _stored_task().findtext("t:Settings/t:ExecutionTimeLimit", namespaces=NS) == "PT0S"


# --- csak a CI eldobhato gepen --------------------------------------------------------


@only_in_ci
def test_kill_script_spares_other_programs(tmp_path):
    """A vegso eszkoz csak a sajat programunkat olheti meg, mas ``tray.py``-jat nem."""
    sleeper = "import time; time.sleep(120)"
    foreign, ours = tmp_path / "mas program", tmp_path / "a mienk"
    for folder in (foreign, ours):
        folder.mkdir()
        (folder / "tray.py").write_text(sleeper, encoding="utf-8")
    (ours / "refreshswitcher").mkdir()
    (ours / "refreshswitcher" / "__init__.py").touch()

    processes = {
        folder.name: subprocess.Popen([sys.executable, str(folder / "tray.py")]) for folder in (foreign, ours)
    }
    try:
        time.sleep(1)
        result = scheduler._kill()
        assert result.ok, result.message
        assert processes["a mienk"].wait(10) != 0
        assert processes["mas program"].poll() is None, "idegen programot olt meg"
    finally:
        for process in processes.values():
            process.kill()
            process.wait(10)


# Egy sima (nem rendszergazda) felhasznalo neveben fut; az eredmenyt JSON-ban adja vissza.
_AS_PLAIN_USER = """
    import ctypes, json, sys
    root, output, admin_pid = sys.argv[1], sys.argv[2], int(sys.argv[3])
    sys.path.insert(0, root)
    from refreshswitcher import games, scheduler

    scheduler.TASK_NAME = "RefreshSwitcher-teszt-sima-felhasznalo"
    old_style = scheduler._run(["schtasks", "/create", "/tn", scheduler.TASK_NAME + "-regi",
                                "/tr", "cmd /c exit", "/sc", "onlogon", "/it", "/f"])
    installed = scheduler.install()
    reinstalled = scheduler.install()
    removed = scheduler.remove()
    report = {
        "admin": bool(ctypes.windll.shell32.IsUserAnAdmin()),
        "old_style": [old_style.returncode, old_style.message],
        "installed": [installed.returncode, installed.message],
        "reinstalled": [reinstalled.returncode, reinstalled.message],
        "removed": [removed.returncode, removed.message],
        "admin_process_name": dict(games.list_processes()).get(admin_pid),
        "admin_process_start": games.process_start_time(admin_pid),
    }
    with open(output, "w", encoding="utf-8") as stream:
        json.dump(report, stream)
"""


@pytest.fixture(scope="module")
def plain_user_report():
    """Ideiglenes helyi felhasznalo letrehozasa, a fenti szkript futtatasa a neveben, majd torles."""
    name = f"rs{secrets.token_hex(4)}"
    password = f"Aa1!{secrets.token_urlsafe(16)}"
    shared = Path(os.environ["PUBLIC"]) / name  # az uj felhasznalo ide irhat
    shared.mkdir()
    script, output = shared / "proba.py", shared / "eredmeny.json"
    script.write_text(textwrap.dedent(_AS_PLAIN_USER), encoding="utf-8")
    arguments = f'"{script}" "{ROOT}" "{output}" {os.getpid()}'
    command = f"""
        $ErrorActionPreference = 'Stop'
        $password = ConvertTo-SecureString $env:RS_PASSWORD -AsPlainText -Force
        New-LocalUser -Name '{name}' -Password $password | Out-Null
        Add-LocalGroupMember -SID 'S-1-5-32-545' -Member '{name}'
        $credential = New-Object System.Management.Automation.PSCredential('.\\{name}', $password)
        Start-Process -FilePath '{sys.executable}' -ArgumentList '{arguments}' -Credential $credential `
            -WorkingDirectory '{shared}' -WindowStyle Hidden -Wait
    """
    # A PowerShell 7 modulmappait orokolve a Windows sajat PowerShellje nem talalja a moduljait.
    environment = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", textwrap.dedent(command)],  # noqa: S607
            env={**environment, "RS_PASSWORD": password},
            capture_output=True,
            timeout=120,
            check=False,
        )
        assert output.is_file(), scheduler._decode(done.stdout + done.stderr)
        report = json.loads(output.read_text(encoding="utf-8"))
    finally:
        scheduler._run(["net", "user", name, "/delete"])
    assert report["admin"] is False, "a proba rendszergazdakent futott, nem bizonyit semmit"
    return report


@only_in_ci
def test_installing_needs_no_admin_rights(plain_user_report):
    """A README ezt igeri: sima felhasznalokent is telepitheto, frissitheto, eltavolithato."""
    for step in ("installed", "reinstalled", "removed"):
        assert plain_user_report[step][0] == 0, plain_user_report


@only_in_ci
def test_old_style_task_needed_admin_rights(plain_user_report):
    """Ez az XML masik oka: a ``schtasks /sc onlogon`` *barki* bejelentkezesere szol."""
    assert plain_user_report["old_style"][0] != 0, plain_user_report


@only_in_ci
def test_admin_processes_are_visible_without_admin_rights(plain_user_report):
    """Rendszergazdakent futo jatekhoz sem kell emelt jogu feladat."""
    assert plain_user_report["admin_process_name"].lower().startswith("python"), plain_user_report
    assert abs(plain_user_report["admin_process_start"] - psutil.Process().create_time()) < 1, (
        plain_user_report
    )
