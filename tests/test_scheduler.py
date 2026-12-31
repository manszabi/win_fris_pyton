"""Task Scheduler: a feladat leirasa, a parancsok es a leallitas."""

from __future__ import annotations

import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from refreshswitcher import scheduler
from refreshswitcher.stopsignal import StopOutcome

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
SID = "S-1-5-21-1004336348-1177238915-682003330-1001"


@pytest.fixture
def captured(monkeypatch):
    """A lefuttatott kulso parancsok, es az atadott feladatleiras."""
    calls: list[list[str]] = []

    def _fake_run(command, **kwargs):
        calls.append(command)
        if command[0] == "whoami":
            return scheduler.CommandResult(0, f'"gep\\felhasznalo","{SID}"\r\n', "")
        if "/xml" in command:
            # A fajl csak a hivas idejere letezik, ezert itt kell elolvasni.
            calls.append(["XML", Path(command[command.index("/xml") + 1]).read_bytes()])
        return scheduler.CommandResult(0, "ok", "")

    monkeypatch.setattr(scheduler, "_run", _fake_run)
    return calls


def _task(captured):
    """A ``schtasks``-nak atadott XML, feldolgozva."""
    raw = next(call[1] for call in captured if call[0] == "XML")
    return ET.fromstring(raw)  # noqa: S314 - a sajat kimenetunk


def _text(task, path):
    element = task.find("/".join(f"t:{part}" for part in path.split("/")), NS)
    return None if element is None else element.text


# --- a feladat letrehozasa ------------------------------------------------------


def test_install_creates_the_task_from_xml(captured):
    assert scheduler.install().ok
    command = next(call for call in captured if call[0] == "schtasks")
    assert command[:2] == ["schtasks", "/create"]
    assert command[command.index("/tn") + 1] == scheduler.TASK_NAME
    assert "/f" in command, "az ujratelepitesnek felul kell irnia a regi feladatot"


def test_task_has_no_time_limit(captured):
    """A ``schtasks`` alapertelmezese 72 ora: harom nap utan "eltunt" a tray ikon."""
    scheduler.install()
    assert _text(_task(captured), "Settings/ExecutionTimeLimit") == "PT0S"


def test_task_survives_unplugging_a_laptop(captured):
    """A ``schtasks`` alapertelmezese szerint akkuval el sem indul, es le is all."""
    scheduler.install()
    task = _task(captured)
    assert _text(task, "Settings/DisallowStartIfOnBatteries") == "false"
    assert _text(task, "Settings/StopIfGoingOnBatteries") == "false"


def test_task_starts_when_the_current_user_logs_on(captured):
    scheduler.install()
    task = _task(captured)
    assert _text(task, "Triggers/LogonTrigger/UserId") == SID
    assert _text(task, "Principals/Principal/UserId") == SID
    # Interaktiv token -> a tray ikon lathato a felhasznaloi munkamenetben.
    assert _text(task, "Principals/Principal/LogonType") == "InteractiveToken"


def test_task_does_not_require_admin_rights_by_default(captured):
    scheduler.install()
    assert _text(_task(captured), "Principals/Principal/RunLevel") == "LeastPrivilege"


def test_elevated_task_runs_with_the_highest_level(captured):
    scheduler.install(elevated=True)
    assert _text(_task(captured), "Principals/Principal/RunLevel") == "HighestAvailable"


def test_task_file_is_utf16_with_a_bom(captured):
    """Ekezetes felhasznalonevnel a kodolas elrontana az utvonalat."""
    scheduler.install()
    raw = next(call[1] for call in captured if call[0] == "XML")
    assert raw[:2] in (b"\xff\xfe", b"\xfe\xff")


def test_install_works_when_the_sid_is_unknown(monkeypatch, captured):
    monkeypatch.setattr(scheduler, "_current_user_sid", lambda: None)
    assert scheduler.install().ok
    task = _task(captured)
    assert _text(task, "Triggers/LogonTrigger/UserId") is None
    assert _text(task, "Triggers/LogonTrigger/Enabled") == "true"


def test_special_characters_in_the_path_are_escaped(monkeypatch, captured, tmp_path):
    exe_path = tmp_path / "Jatek & <Mas> Kovács" / "RefreshSwitcher.exe"
    monkeypatch.setattr(scheduler, "launch_target", lambda: (str(exe_path), '"C:\\a & b\\tray.py"'))
    scheduler.install()
    task = _task(captured)
    assert _text(task, "Actions/Exec/Command") == str(exe_path)
    assert _text(task, "Actions/Exec/Arguments") == '"C:\\a & b\\tray.py"'


def test_very_long_paths_are_not_a_problem(monkeypatch, captured):
    """A ``schtasks /tr`` 261 karakternel levagta a parancsot; az XML-ben nincs korlat."""
    long_path = "C:\\" + "\\".join(["nagyon-hosszu-mappanev"] * 12) + "\\pythonw.exe"
    monkeypatch.setattr(scheduler, "launch_target", lambda: (long_path, ""))
    scheduler.install()
    assert _text(_task(captured), "Actions/Exec/Command") == long_path


def test_temporary_task_file_is_removed(captured):
    scheduler.install()
    command = next(call for call in captured if "/xml" in call)
    assert not Path(command[command.index("/xml") + 1]).parent.exists()


def test_unwritable_temp_folder_is_reported_not_raised(monkeypatch, captured):
    def _fail(*args, **kwargs):
        raise PermissionError("nincs jog")

    monkeypatch.setattr(scheduler.tempfile, "TemporaryDirectory", _fail)
    result = scheduler.install()
    assert not result.ok and "nem irhato" in result.message


def test_remove_deletes_the_task(captured):
    scheduler.remove()
    assert captured[0][:2] == ["schtasks", "/delete"]


# --- mit indit a feladat ----------------------------------------------------------


@pytest.fixture
def interpreter(monkeypatch, tmp_path):
    """Hamis Python-telepites ``python.exe``-vel, opcionalisan ``pythonw.exe``-vel."""

    def _make(folder="Python", *, windowed=True):
        root = tmp_path / folder
        root.mkdir(parents=True)
        (root / "python.exe").touch()
        if windowed:
            (root / "pythonw.exe").touch()
        monkeypatch.setattr(scheduler.sys, "executable", str(root / "python.exe"))
        monkeypatch.setattr(scheduler.sys, "frozen", False, raising=False)
        return root

    return _make


def test_launch_target_uses_pythonw_when_available(interpreter):
    root = interpreter()
    exe, arguments = scheduler.launch_target()
    assert exe == str(root / "pythonw.exe"), "konzolablak nelkul kell indulnia"
    assert arguments.endswith('tray.py"')


def test_launch_target_falls_back_when_pythonw_is_missing(interpreter):
    root = interpreter(windowed=False)
    assert scheduler.launch_target()[0] == str(root / "python.exe")


def test_script_path_is_quoted(interpreter, monkeypatch, tmp_path):
    interpreter()
    program = tmp_path / "Program Files" / "RefreshSwitcher"
    program.mkdir(parents=True)
    (program / "tray.py").touch()
    monkeypatch.setattr(scheduler, "app_dir", lambda: program)
    assert scheduler.launch_target()[1] == f'"{program / "tray.py"}"'


def test_pip_installed_package_is_started_as_a_module(interpreter, monkeypatch, tmp_path):
    """``pip install`` utan nincs ``tray.py``: a feladat nem letezo fajlt inditana."""
    interpreter()
    monkeypatch.setattr(scheduler, "app_dir", lambda: tmp_path / "nincs")
    assert scheduler.launch_target()[1] == "-m refreshswitcher tray"


def test_launch_target_for_frozen_exe(monkeypatch, tmp_path):
    exe_path = tmp_path / "RefreshSwitcher.exe"
    exe_path.touch()
    monkeypatch.setattr(scheduler.sys, "frozen", True, raising=False)
    monkeypatch.setattr(scheduler.sys, "executable", str(exe_path))

    exe, arguments = scheduler.launch_target()
    assert arguments == "", "az exe onmagat inditja, nem a forraskodot"
    assert exe == str(exe_path)


def test_task_points_at_the_venv_interpreter(interpreter):
    """A ``telepites.bat`` a venv Pythonjaval futtatja az ``install``-t.

    Ez a kulcs-tulajdonsag: mivel a feladat cellpontja a ``sys.executable``-bol
    szarmazik, az utemezett feladat automatikusan a venv ``pythonw.exe``-jere
    mutat -- nem a rendszer Pythonjara, aminek nincsenek meg a csomagjai.
    """
    root = interpreter(".venv/Scripts")
    assert scheduler.launch_target()[0] == str(root / "pythonw.exe")


# --- inditas ----------------------------------------------------------------------


def test_start_reports_a_program_that_does_not_come_up(monkeypatch, captured):
    """A ``schtasks /run`` akkor is sikert jelent, ha a program azonnal kilep."""
    monkeypatch.setattr(scheduler.stopsignal, "instance_running", lambda: False)
    monkeypatch.setattr(scheduler.stopsignal, "wait_until_running", lambda timeout: False)
    result = scheduler.start()
    assert not result.ok
    assert captured == [["schtasks", "/run", "/tn", scheduler.TASK_NAME]] * scheduler._START_ATTEMPTS


def test_start_retries_when_the_scheduler_drops_the_first_request(monkeypatch, captured):
    answers = iter([False, True])
    monkeypatch.setattr(scheduler.stopsignal, "instance_running", lambda: False)
    monkeypatch.setattr(scheduler.stopsignal, "wait_until_running", lambda timeout: next(answers))
    assert scheduler.start().ok
    assert len(captured) == 2


def test_start_does_nothing_when_an_instance_is_running(monkeypatch, captured):
    monkeypatch.setattr(scheduler.stopsignal, "instance_running", lambda: True)
    assert scheduler.start().ok
    assert captured == []


def test_start_reports_a_missing_task(monkeypatch):
    monkeypatch.setattr(scheduler, "_run", lambda command: scheduler.CommandResult(1, "", "ERROR: nincs"))
    assert scheduler.start().message == "ERROR: nincs"


# --- leallitas --------------------------------------------------------------------


@pytest.fixture
def outcome(monkeypatch):
    """Beallitja, mit valaszol a futo peldany a leallitasi keresre."""

    def _set(value, *, still_running=False):
        monkeypatch.setattr(scheduler.stopsignal, "request_stop", lambda timeout: value)
        monkeypatch.setattr(scheduler.stopsignal, "instance_running", lambda: still_running)

    return _set


@pytest.mark.parametrize("value", [StopOutcome.STOPPED, StopOutcome.NOT_RUNNING])
def test_a_clean_stop_kills_nothing(outcome, captured, value):
    """A megolt folyamat nem allitja vissza a frekvenciat -- csak vegso esetben."""
    outcome(value)
    assert scheduler.stop().ok
    assert captured == []


def test_unresponsive_instance_is_killed(outcome, captured):
    outcome(StopOutcome.NO_RESPONSE)
    assert scheduler.stop().ok
    assert captured[0][0] == "powershell"


def test_surviving_instance_is_reported(outcome, captured):
    """A regi ``stop`` akkor is sikert jelentett, ha a program tovabb futott."""
    outcome(StopOutcome.NO_RESPONSE, still_running=True)
    result = scheduler.stop()
    assert not result.ok
    assert "tray" in result.message


def test_elevated_instance_asks_for_an_admin_prompt(outcome, captured):
    outcome(StopOutcome.ACCESS_DENIED)
    result = scheduler.stop()
    assert not result.ok and result.access_denied
    assert captured == [], "megolni sem lehetne, es a feladatkezelo sem segitene"


def test_kill_script_uses_cim_not_get_process():
    """A ``Get-Process`` objektumnak nincs CommandLine mezoje -- ez volt a regi hiba."""
    script = scheduler._stop_powershell_script()
    assert "Get-CimInstance Win32_Process" in script
    assert "CommandLine" in script


def test_kill_script_never_kills_its_own_process():
    import os

    script = scheduler._stop_powershell_script()
    # A sajat pid az osok bejarasanak kiindulopontja, es a kihagyasi lista szuri.
    assert f"$cursor = [int]{os.getpid()};" in script
    assert "-not $skip.ContainsKey([int]$_.ProcessId)" in script


def test_kill_script_never_kills_its_ancestors():
    """A venv python.exe atiranyito szuloje ugyanazzal a parancssorral fut."""
    script = scheduler._stop_powershell_script()
    assert "ParentProcessId" in script


def test_kill_script_contains_no_double_quotes():
    """A ``-Command`` utan az idezojel a parancssor-feldolgozasra lenne bizva."""
    assert '"' not in scheduler._stop_powershell_script()


# --- kulso parancsok ----------------------------------------------------------------


def test_sid_is_read_from_whoami(monkeypatch):
    answer = scheduler.CommandResult(0, f'"gep\\kovacs, bela","{SID}"\r\n', "")
    monkeypatch.setattr(scheduler, "_run", lambda command: answer)
    assert scheduler._current_user_sid() == SID


@pytest.mark.parametrize(
    "answer",
    [
        scheduler.CommandResult(127, "", "nincs whoami"),
        scheduler.CommandResult(0, "valami egeszen mas\n", ""),
        scheduler.CommandResult(0, "", ""),
    ],
)
def test_unusable_whoami_output_is_tolerated(monkeypatch, answer):
    monkeypatch.setattr(scheduler, "_run", lambda command: answer)
    assert scheduler._current_user_sid() is None


def test_decode_handles_non_utf8_console_output():
    """Magyar Windows OEM (852) kimenete nem dobhat UnicodeDecodeError-t."""
    assert scheduler._decode("SIKERES".encode("cp852")) == "SIKERES"
    assert isinstance(scheduler._decode(b"\xff\xfe\x00 invalid"), str)


def test_missing_executable_is_reported_not_raised(monkeypatch):
    monkeypatch.setattr(
        scheduler.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError())
    )
    result = scheduler._run(["nincs-ilyen-parancs"])
    assert not result.ok
    assert "nem talalhato" in result.message


def test_timeout_is_reported_not_raised(monkeypatch):
    def _timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="schtasks", timeout=1)

    monkeypatch.setattr(scheduler.subprocess, "run", _timeout)
    result = scheduler._run(["schtasks"])
    assert not result.ok and "idotullepes" in result.message


def test_access_denied_is_detected():
    assert scheduler.CommandResult(1, "", "ERROR: Access is denied.").access_denied
    assert scheduler.CommandResult(1, "", "HIBA: A hozzáférés megtagadva.").access_denied
    assert not scheduler.CommandResult(1, "", "ERROR: egyeb").access_denied
