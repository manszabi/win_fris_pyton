"""Naplozas, egypeldany-vedelem, utvonalak es CLI."""

from __future__ import annotations

import json
import logging
import logging.handlers
import signal
import threading
import time

import pytest


@pytest.fixture(autouse=True)
def isolated_logging(tmp_path, monkeypatch):
    """Minden teszt sajat log fajlt es friss modul-allapotot kap."""
    import importlib

    from refreshswitcher import logging_setup

    monkeypatch.setenv("REFRESHSWITCHER_LOG", str(tmp_path / "log" / "app.log"))
    module = importlib.reload(logging_setup)
    yield module
    # A kulso csomagok naplozoi is a mi kezeloinket kapjak meg -- ha ott
    # maradnanak, a kovetkezo teszt egy mar lezart fajlba irna.
    for name in ("refreshswitcher", *module._THIRD_PARTY_LOGGERS):
        logger = logging.getLogger(name)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()


def test_log_file_is_created_and_written(isolated_logging, tmp_path):
    path = isolated_logging.setup_logging(logging.INFO)
    assert path == tmp_path / "log" / "app.log"

    logging.getLogger("refreshswitcher.test").info("proba uzenet")
    for handler in logging.getLogger("refreshswitcher").handlers:
        handler.flush()
    assert "proba uzenet" in path.read_text(encoding="utf-8")


def test_third_party_errors_land_in_the_log(isolated_logging, tmp_path):
    """A pystray a sajat naplozojara irja az uzenethurok hibait.

    Enelkul a "eltunt a tray ikon, es semmi nincs a naploban" hibat nem lehet
    kivizsgalni.
    """
    path = isolated_logging.setup_logging(logging.WARNING)
    logging.getLogger("pystray._win32").error("An error occurred in the main loop")
    for handler in logging.getLogger("pystray").handlers:
        handler.flush()
    assert "An error occurred in the main loop" in path.read_text(encoding="utf-8")


def test_third_party_loggers_do_not_reach_the_root_logger(isolated_logging):
    isolated_logging.setup_logging(logging.WARNING)
    assert logging.getLogger("pystray").propagate is False


def test_logger_does_not_propagate_to_root(isolated_logging):
    isolated_logging.setup_logging(logging.INFO)
    assert logging.getLogger("refreshswitcher").propagate is False


def test_falls_back_to_user_dir_when_the_log_cannot_be_opened(isolated_logging, tmp_path, monkeypatch):
    """C:\\Program Files alol futva a naplo a felhasznalo sajat mappajaba kerul.

    A mappa maga ott letezik, csak a fajl nem nyithato meg. Korabban a megnyitas
    az elso bejegyzesig varatott magara: a program ervenyes naplofajlt jelentett,
    a bejegyzesek pedig nyomtalanul elvesztek.
    """
    unwritable = tmp_path / "app.log"
    unwritable.mkdir()  # mappat irasra megnyitni sehol nem lehet, rendszergazdakent sem
    monkeypatch.setenv("REFRESHSWITCHER_LOG", str(unwritable))
    monkeypatch.setattr(isolated_logging, "user_data_dir", lambda: tmp_path / "userdata")

    path = isolated_logging.setup_logging(logging.INFO)
    assert path == tmp_path / "userdata" / isolated_logging.LOG_FILENAME
    logging.getLogger("refreshswitcher.test").warning("ez nem veszhet el")
    assert "ez nem veszhet el" in path.read_text(encoding="utf-8")


def test_no_writable_location_at_all(isolated_logging, tmp_path, monkeypatch):
    blocker = tmp_path / "fajl"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setenv("REFRESHSWITCHER_LOG", str(blocker / "app.log"))
    monkeypatch.setattr(isolated_logging, "user_data_dir", lambda: blocker)
    assert isolated_logging.setup_logging(logging.INFO) is None
    assert isolated_logging.current_log_file() is None
    logging.getLogger("refreshswitcher.test").warning("nem dobhat hibat")


class TestRotation:
    """Forgataskor sem veszhet el bejegyzes."""

    @pytest.fixture
    def small_log(self, isolated_logging, monkeypatch):
        monkeypatch.setattr(isolated_logging, "MAX_LOG_BYTES", 300)
        return isolated_logging.setup_logging(logging.INFO)

    def test_old_entries_move_to_a_backup(self, small_log):
        for index in range(10):
            logging.getLogger("refreshswitcher.test").warning("bejegyzes %d", index)
        assert "bejegyzes 9" in small_log.read_text(encoding="utf-8")
        assert small_log.with_name("app.log.1").is_file()

    def test_entries_survive_a_failed_rotation(self, small_log, monkeypatch, capsys):
        """Windowson a mas folyamat altal is megnyitott naplo nem nevezheto at."""
        import sys

        def _locked(source, target):
            raise PermissionError(32, "a fajlt masik folyamat hasznalja")

        other_reader = None
        if sys.platform == "win32":
            other_reader = small_log.open(encoding="utf-8")  # a valodi helyzet
        else:
            monkeypatch.setattr(logging.handlers.os, "rename", _locked)
        try:
            for index in range(20):
                logging.getLogger("refreshswitcher.test").warning("bejegyzes %d", index)
        finally:
            if other_reader is not None:
                other_reader.close()
        content = small_log.read_text(encoding="utf-8")
        assert all(f"bejegyzes {index}\n" in content for index in range(20))
        assert "Logging error" not in capsys.readouterr().err


def test_setup_is_idempotent(isolated_logging):
    isolated_logging.setup_logging(logging.INFO)
    count = len(logging.getLogger("refreshswitcher").handlers)
    isolated_logging.setup_logging(logging.DEBUG)
    assert len(logging.getLogger("refreshswitcher").handlers) == count


def test_no_stream_handler_without_stderr(isolated_logging, monkeypatch):
    """pythonw.exe alatt a sys.stderr None -- nem szabad StreamHandlert felvenni."""
    monkeypatch.setattr(isolated_logging.sys, "stderr", None)
    isolated_logging.setup_logging(logging.INFO, console=True)
    handlers = logging.getLogger("refreshswitcher").handlers
    assert not any(type(h) is logging.StreamHandler for h in handlers)


def test_worker_thread_crash_is_logged(isolated_logging, tmp_path):
    """Kezeletlen szal-kivetel nem tunhet el nyomtalanul."""
    path = isolated_logging.setup_logging(logging.INFO)

    def _boom():
        raise ValueError("szal-hiba")

    thread = threading.Thread(target=_boom)
    thread.start()
    thread.join()
    for handler in logging.getLogger("refreshswitcher").handlers:
        handler.flush()

    content = path.read_text(encoding="utf-8")
    assert "szal-hiba" in content and "Kezeletlen kivetel" in content


def test_single_instance_is_reentrant_off_windows():
    from refreshswitcher.single_instance import SingleInstance

    with SingleInstance() as guard:
        assert guard.acquired


class TestSingleInstance:
    """Hamis ``pywin32`` modulokkal: mit jelent a mutex letrehozasanak eredmenye?"""

    @pytest.fixture
    def create_mutex(self, monkeypatch):
        import sys
        import types

        def _set(result, last_error=0):
            def _create(_security, _owner, _name):
                if isinstance(result, Exception):
                    raise result
                return result

            monkeypatch.setitem(
                sys.modules,
                "win32event",
                types.SimpleNamespace(CreateMutex=_create, ReleaseMutex=lambda handle: None),
            )
            monkeypatch.setitem(
                sys.modules,
                "win32api",
                types.SimpleNamespace(GetLastError=lambda: last_error, CloseHandle=lambda handle: None),
            )
            monkeypatch.setitem(sys.modules, "winerror", types.SimpleNamespace(ERROR_ALREADY_EXISTS=183))

        return _set

    @staticmethod
    def _acquired() -> bool:
        from refreshswitcher.single_instance import SingleInstance

        with SingleInstance() as guard:
            return guard.acquired

    def test_first_instance(self, create_mutex):
        create_mutex(1)
        assert self._acquired()

    def test_second_instance(self, create_mutex):
        create_mutex(1, last_error=183)
        assert not self._acquired()

    def test_an_elevated_instance_also_counts(self, create_mutex, caplog):
        """A rendszergazdai peldany mutexet nem nyithatjuk meg -- de attol meg fut.

        Korabban ilyenkor a masodik peldany is elindult, es a ketto felvaltva
        allitgatta a kijelzot.
        """
        denied = OSError("hozzaferes megtagadva")
        denied.winerror = 5
        create_mutex(denied)
        with caplog.at_level("WARNING", logger="refreshswitcher.single_instance"):
            assert not self._acquired()
        assert any("rendszergazdai" in record.message for record in caplog.records)

    def test_an_unexpected_error_does_not_prevent_starting(self, create_mutex):
        create_mutex(OSError("valami mas"))
        assert self._acquired()


def test_config_path_env_override(tmp_path, monkeypatch):
    from refreshswitcher.paths import config_path

    target = tmp_path / "sajat.json"
    monkeypatch.setenv("REFRESHSWITCHER_CONFIG", str(target))
    assert config_path() == target


def test_config_in_the_user_folder_is_used_when_there_is_none_next_to_the_program(tmp_path, monkeypatch):
    """Ide kerul az alapertelmezett config, ha a program mappaja nem irhato."""
    from refreshswitcher import paths

    monkeypatch.delenv("REFRESHSWITCHER_CONFIG", raising=False)
    monkeypatch.setattr(paths, "app_dir", lambda: tmp_path / "program")
    monkeypatch.setattr(paths, "user_data_dir", lambda: tmp_path / "felhasznalo")
    primary, fallback = tmp_path / "program" / "config.json", tmp_path / "felhasznalo" / "config.json"
    assert paths.config_path() == primary

    fallback.parent.mkdir()
    fallback.write_text("{}", encoding="utf-8")
    assert paths.config_path() == fallback

    primary.parent.mkdir()
    primary.write_text("{}", encoding="utf-8")
    assert paths.config_path() == primary, "a program melletti az elso"


@pytest.mark.parametrize("folder", ["site-packages", "Site-Packages", "dist-packages"])
def test_pip_installed_package_keeps_its_files_in_the_user_folder(tmp_path, monkeypatch, folder):
    """A pip mappajaba nem valo beallitas es naplo: egy frissites torolhetne."""
    from refreshswitcher import paths

    monkeypatch.setattr(paths, "__file__", str(tmp_path / folder / "refreshswitcher" / "paths.py"))
    monkeypatch.setattr(paths, "user_data_dir", lambda: tmp_path / "felhasznalo")
    assert paths.app_dir() == tmp_path / "felhasznalo"


def test_frozen_app_dir_is_next_to_the_exe(tmp_path, monkeypatch):
    """A felhasznalo az exe mellett szerkeszti a configot -- oda kell nezni."""
    from refreshswitcher import paths

    exe = tmp_path / "dist" / "RefreshSwitcher.exe"
    exe.parent.mkdir()
    exe.touch()
    monkeypatch.setattr(paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(paths.sys, "executable", str(exe))
    assert paths.app_dir() == exe.parent


class TestCli:
    def test_check_accepts_a_valid_config(self, tmp_path, capsys):
        from refreshswitcher.cli import main

        path = tmp_path / "config.json"
        path.write_text(json.dumps({"default_refresh_rate": 144, "games": {"cs2": 240}}), encoding="utf-8")
        assert main(["--config", str(path), "check"]) == 0
        assert "ervenyes" in capsys.readouterr().out

    def test_check_rejects_an_invalid_config(self, tmp_path, capsys):
        from refreshswitcher.cli import main

        path = tmp_path / "config.json"
        path.write_text('{"default_refresh_rate": 5}', encoding="utf-8")
        assert main(["--config", str(path), "check"]) == 2
        assert "HIBA" in capsys.readouterr().err

    def test_check_reports_a_missing_config(self, tmp_path):
        from refreshswitcher.cli import main

        assert main(["--config", str(tmp_path / "nincs.json"), "check"]) == 2

    def test_version_flag(self, capsys):
        from refreshswitcher.cli import main

        with pytest.raises(SystemExit) as exc:
            main(["--version"])
        assert exc.value.code == 0
        assert "RefreshSwitcher" in capsys.readouterr().out

    def test_every_subcommand_is_wired_up(self):
        from refreshswitcher.cli import build_parser

        parser = build_parser()
        for command in (
            "tray",
            "run",
            "status",
            "check",
            "install",
            "remove",
            "start",
            "stop",
            "task-status",
        ):
            assert hasattr(parser.parse_args([command]), "func")

    def test_no_command_defaults_to_tray(self):
        from refreshswitcher.cli import build_parser, cmd_tray

        assert build_parser().parse_args([]).func is cmd_tray


class TestDefaultConfig:
    """Elso inditas: hova kerul az alapertelmezett config?"""

    @pytest.fixture
    def folders(self, tmp_path, monkeypatch):
        from refreshswitcher import paths

        monkeypatch.delenv("REFRESHSWITCHER_CONFIG", raising=False)
        monkeypatch.setattr(paths, "app_dir", lambda: tmp_path / "program")
        monkeypatch.setattr(paths, "user_data_dir", lambda: tmp_path / "felhasznalo")
        return tmp_path / "program", tmp_path / "felhasznalo"

    def test_next_to_the_program(self, folders):
        from refreshswitcher.cli import _prepare_config

        program, _ = folders
        program.mkdir()
        assert _prepare_config(None) == program / "config.json"
        assert (program / "config.json").is_file()

    def test_in_the_user_folder_when_the_program_folder_is_read_only(self, folders):
        """Korabban ilyenkor nem keszult config, es az ikon vegleg piros maradt."""
        from refreshswitcher.cli import _prepare_config
        from refreshswitcher.config import Config
        from refreshswitcher.paths import config_path

        program, user = folders
        program.write_text("itt nem lehet mappa", encoding="utf-8")
        assert _prepare_config(None) == user / "config.json"
        Config.load(user / "config.json")
        assert config_path() == user / "config.json", "a kovetkezo indulas is ezt talalja meg"

    def test_an_explicit_path_is_never_replaced(self, folders, tmp_path):
        from refreshswitcher.cli import _prepare_config

        folders[0].write_text("", encoding="utf-8")
        requested = folders[0] / "sajat.json"  # nem hozhato letre
        assert _prepare_config(requested) == requested


class TestTaskCommands:
    """Az ``install`` / ``remove`` / ``start`` / ``stop`` parancsok kilepesi kodja es uzenete."""

    @pytest.fixture
    def scheduler(self, monkeypatch):
        """A muveletek naplozzak magukat; az eredmenyuk tesztenkent felulirhato."""
        from refreshswitcher import scheduler

        class _Recorder:
            def __init__(self):
                self.calls: list[str] = []

            def set(self, name, returncode=0, stdout="", stderr=""):
                def _operation(**_kwargs):
                    self.calls.append(name)
                    return scheduler.CommandResult(returncode, stdout, stderr)

                monkeypatch.setattr(scheduler, name, _operation)

        recorder = _Recorder()
        for name in ("install", "remove", "start", "query"):
            recorder.set(name)
        recorder.set("stop", stdout="Nem futott peldany.")
        return recorder

    def test_install_replaces_the_running_instance(self, scheduler, capsys):
        from refreshswitcher.cli import main

        assert main(["install"]) == 0
        assert scheduler.calls == ["install", "stop", "start"]
        assert "A program fut." in capsys.readouterr().out

    def test_install_does_not_claim_success_while_the_old_instance_runs(self, scheduler, capsys):
        """A regi peldany mellett az uj azonnal kilepne, a telepito megis KESZ-t irt."""
        from refreshswitcher.cli import main

        scheduler.set("stop", returncode=5, stderr="A futo peldany rendszergazdai joggal fut.")
        assert main(["install"]) == 1
        assert "start" not in scheduler.calls
        err = capsys.readouterr().err
        assert "rendszergazdai parancssor" in err
        assert "meg a regi peldany fut" in err

    def test_failed_start_points_to_the_log(self, scheduler, capsys):
        from refreshswitcher.cli import main

        scheduler.set("start", returncode=1, stderr="a program azonnal kilepett")
        assert main(["install"]) == 1
        captured = capsys.readouterr()
        assert "A program fut." not in captured.out
        assert "app.log" in captured.err

    def test_failed_install_stops_there(self, scheduler, capsys):
        from refreshswitcher.cli import main

        scheduler.set("install", returncode=1, stderr="ERROR: Access is denied.")
        assert main(["install"]) == 1
        assert scheduler.calls == ["install"], "a futo peldanyt ilyenkor nem allitjuk le"
        assert "rendszergazdai parancssor" in capsys.readouterr().err

    def test_remove_stops_and_deletes(self, scheduler, capsys):
        from refreshswitcher.cli import main

        assert main(["remove"]) == 0
        assert scheduler.calls == ["stop", "query", "remove"]
        assert "torolve" in capsys.readouterr().out

    def test_remove_without_an_installed_task_is_not_an_error(self, scheduler, capsys):
        from refreshswitcher.cli import main

        scheduler.set("query", returncode=1, stderr="ERROR: The system cannot find the file specified.")
        assert main(["remove"]) == 0
        assert "remove" not in scheduler.calls
        assert "nem volt telepitve" in capsys.readouterr().out

    def test_remove_deletes_the_task_even_if_the_program_cannot_be_stopped(self, scheduler):
        from refreshswitcher.cli import main

        scheduler.set("stop", returncode=1, stderr="nem reagal")
        assert main(["remove"]) == 1, "a hibat jeleznie kell"
        assert "remove" in scheduler.calls, "de a feladatnak el kell tunnie"

    def test_exe_without_a_console_reports_in_the_log(self, scheduler, monkeypatch, isolated_logging):
        """Az onallo exe ablakos program: a kiirt uzenet nyomtalanul elveszne."""
        from refreshswitcher import cli

        monkeypatch.setattr(cli.sys, "stdout", None)
        monkeypatch.setattr(cli.sys, "stderr", None)
        assert cli.main(["install"]) == 0
        content = isolated_logging.current_log_file().read_text(encoding="utf-8")
        assert "letrehozva" in content and "A program fut." in content

    def test_stop_reports_what_happened(self, scheduler, capsys):
        from refreshswitcher.cli import main

        assert main(["stop"]) == 0
        assert capsys.readouterr().out.strip() == "Nem futott peldany."

    def test_task_status_shows_the_reason(self, scheduler, capsys):
        from refreshswitcher.cli import main

        scheduler.set("query", returncode=1, stderr="ERROR: Access is denied.")
        assert main(["task-status"]) == 1
        assert "Access is denied" in capsys.readouterr().out


class TestConsoleRun:
    """A ``run`` parancs: konzolos futtatas, szabalyos kilepessel."""

    @pytest.fixture
    def console(self, win32, displays, tmp_path, monkeypatch):
        """Ritkan ellenorzo config es kezzel kivalthato leallitasi keres."""
        from refreshswitcher import cli

        monkeypatch.setattr(cli, "missing_packages", lambda required: [])
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"default_refresh_rate": 240, "check_interval": 3600}), encoding="utf-8")

        def _run(trigger):
            """``trigger(on_stop)`` a figyeles indulasa utan, kulon szalon fut."""

            class _Listener:
                def __init__(self, on_stop):
                    self._timer = threading.Timer(0.3, trigger, args=(on_stop,))

                def start(self):
                    self._timer.start()

            monkeypatch.setattr(cli, "StopListener", _Listener)
            return cli.main(["--config", str(path), "run"])

        return _run

    @pytest.fixture
    def displays(self):
        from tests.conftest import FakeDisplay

        return [FakeDisplay(r"\\.\DISPLAY1", frequency=60)]

    def test_stop_command_ends_it(self, console, displays):
        started = time.monotonic()
        assert console(lambda on_stop: on_stop()) == 0
        assert time.monotonic() - started < 10, "nem varhatja ki az egyoras ellenorzesi idot"
        assert displays[0].frequency == 240

    def test_ctrl_c_ends_it(self, console, capsys):
        """Windowson a foszal hosszu varakozasat a Ctrl+C nem szakitja meg."""
        started = time.monotonic()
        assert console(lambda on_stop: signal.raise_signal(signal.SIGINT)) == 0
        assert time.monotonic() - started < 10
        assert "Kilepes" in capsys.readouterr().out


class TestCompatibilityShims:
    """A regi inditoszkriptek tovabbra is mukodjenek, es *irjanak is ki* valamit.

    Ezek a tesztek azert vannak, mert egy `ruff --fix --unsafe-fixes` futas
    korabban csendben eltavolitotta az `install_task.py` hasznalati uzenetet:
    a szkript szo nelkul lepett ki 1-es koddal.
    """

    @staticmethod
    def _load(name: str):
        import importlib.util
        import sys
        from pathlib import Path

        path = Path(__file__).resolve().parent.parent / name
        assert path.is_file(), f"hianyzo inditoszkript: {path}"
        spec = importlib.util.spec_from_file_location(f"_shim_{name.replace('.', '_')}", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module

    def test_install_task_prints_usage_without_arguments(self, capsys):
        module = self._load("install_task.py")
        assert module.run([]) == 1
        assert "Hasznalat" in capsys.readouterr().err

    def test_install_task_prints_usage_for_an_unknown_command(self, capsys):
        module = self._load("install_task.py")
        assert module.run(["nincs-ilyen"]) == 1
        assert "install" in capsys.readouterr().err

    def test_install_task_forwards_known_commands(self, monkeypatch):
        module = self._load("install_task.py")
        seen: list[list[str]] = []
        monkeypatch.setattr(module, "main", lambda argv: seen.append(argv) or 0)
        assert module.run(["INSTALL"]) == 0
        assert seen == [["install"]]

    @pytest.mark.parametrize(
        ("arguments", "command"),
        [([], "cmd_tray"), (["tray"], "cmd_tray"), (["install"], "cmd_install"), (["-c", "x"], "cmd_tray")],
    )
    def test_tray_starter_understands_every_command(self, monkeypatch, arguments, command):
        """Az onallo exe is ez a szkript: az ``install`` parancsa korabban nema hiba volt."""
        import runpy
        import sys
        from pathlib import Path

        from refreshswitcher import cli

        called: list[str] = []
        monkeypatch.setattr(cli, command, lambda args: called.append(command) or 0)
        path = Path(__file__).resolve().parent.parent / "tray.py"
        monkeypatch.setattr(sys, "argv", [str(path), *arguments])
        with pytest.raises(SystemExit) as exc:
            runpy.run_path(str(path), run_name="__main__")
        assert exc.value.code == 0
        assert called == [command]

    def test_every_shim_exposes_the_cli_entry_point(self):
        for name in ("tray.py", "install_task.py", "refresh_switcher.py"):
            assert callable(self._load(name).main), name


class TestMissingDependencies:
    """Venv hasznalata mellett a leggyakoribb hiba a rossz Python valasztasa.

    Ilyenkor a felhasznalonak ertheto uzenetet kell kapnia, nem stacktrace-t.
    """

    def test_missing_packages_reports_pip_names(self):
        from refreshswitcher.cli import missing_packages

        assert missing_packages({"json": "json"}) == []
        assert missing_packages({"nincs_ilyen_modul": "valami-csomag"}) == ["valami-csomag"]

    def test_windows_commands_fail_cleanly_without_pywin32(self, monkeypatch, capsys, tmp_path):
        from refreshswitcher import cli

        monkeypatch.setattr(cli, "missing_packages", lambda required: ["pywin32"])
        path = tmp_path / "config.json"
        path.write_text("{}", encoding="utf-8")

        for command in ("status", "run", "tray"):
            assert cli.main(["--config", str(path), command]) == cli.EXIT_MISSING_DEPENDENCY
            err = capsys.readouterr().err
            assert "pywin32" in err, command
            assert "telepites.bat" in err, command
            assert "Traceback" not in err, command

    def test_config_only_commands_work_without_the_extra_packages(self, tmp_path):
        """A `check` es az eltavolitas nem igenyel kulso csomagot."""
        from refreshswitcher.cli import main

        path = tmp_path / "config.json"
        path.write_text('{"default_refresh_rate": 120}', encoding="utf-8")
        assert main(["--config", str(path), "check"]) == 0

    def test_describe_interpreter_flags_a_virtualenv(self, monkeypatch):
        from refreshswitcher.cli import describe_interpreter

        monkeypatch.setattr("sys.prefix", "/proj/.venv")
        monkeypatch.setattr("sys.base_prefix", "/usr")
        assert "virtualis kornyezet" in describe_interpreter()

        monkeypatch.setattr("sys.prefix", "/usr")
        assert "virtualis kornyezet" not in describe_interpreter()


class TestSilentStartupFailures:
    """pythonw.exe alatt nincs konzol -- az indulasi hiba nem veszhet el.

    A `print` ilyenkor csendben eldobja az uzenetet (a CPython no-opol, ha a
    stream None), ezert a naplo az egyetlen nyom. Korabban a fuggoseg-ellenorzes
    a naplozas beallitasa ELOTT futott, igy a hiba semmilyen nyomot nem hagyott.
    """

    def test_dependency_failure_is_logged_even_without_a_console(
        self, isolated_logging, tmp_path, monkeypatch
    ):
        import logging as _logging

        from refreshswitcher import cli

        monkeypatch.setattr(cli, "missing_packages", lambda required: ["pywin32"])
        monkeypatch.setattr(cli.sys, "stdout", None)
        monkeypatch.setattr(cli.sys, "stderr", None)

        config = tmp_path / "config.json"
        config.write_text('{"default_refresh_rate": 120}', encoding="utf-8")

        assert cli.main(["--config", str(config), "tray"]) == cli.EXIT_MISSING_DEPENDENCY

        for handler in _logging.getLogger("refreshswitcher").handlers:
            handler.flush()
        log = isolated_logging.current_log_file()
        assert log is not None and log.exists(), "nem keletkezett naplofajl"
        content = log.read_text(encoding="utf-8")
        assert "pywin32" in content, "a hianyzo csomag nem kerult a naploba"

    def test_startup_error_path_never_blocks(self, isolated_logging, tmp_path, monkeypatch):
        """Az indulasi hibajelzes nem varhat felhasznaloi interakciora.

        Egy modalis ablak (MessageBox) itt hatarozatlan ideig blokkolna, ha
        nincs, aki elfogadja -- nem interaktiv munkamenetben ez a program
        lathatatlan lefagyasa. Ez a teszt Windowson valosagosan kifogja: a CI
        korabban pontosan ezen akadt meg, mindharom Windows jobon.
        """
        import time

        from refreshswitcher import cli

        monkeypatch.setattr(cli, "missing_packages", lambda required: ["pywin32"])
        monkeypatch.setattr(cli.sys, "stdout", None)
        monkeypatch.setattr(cli.sys, "stderr", None)
        monkeypatch.setattr(cli.sys, "platform", "win32")  # a blokkolo ag felt

        config = tmp_path / "config.json"
        config.write_text("{}", encoding="utf-8")

        started = time.monotonic()
        assert cli.main(["--config", str(config), "tray"]) == cli.EXIT_MISSING_DEPENDENCY
        assert time.monotonic() - started < 5.0, "az indulasi hibajelzes blokkolt"

    def test_print_to_a_none_stream_does_not_raise(self, monkeypatch):
        """A CPython print no-opol None stream eseten -- erre epitunk."""
        from refreshswitcher import cli

        monkeypatch.setattr(cli.sys, "stdout", None)
        monkeypatch.setattr(cli.sys, "stderr", None)
        cli.report_error("proba")  # nem dobhat

    def test_missing_packages_treats_any_import_failure_as_missing(self, monkeypatch):
        """A pywin32 telepitve is lehet ugy, hogy a DLL-jei nem toltodnek be.

        Az ilyen import nem ``ImportError``-t dob; ha nem kapnank el, a
        kivetel a hasznalhato hibauzenet helyett kiszallna a programbol.
        """
        from refreshswitcher import cli

        def _explode(name):
            raise RuntimeError("DLL load failed")

        monkeypatch.setattr(cli.importlib, "import_module", _explode)
        assert cli.missing_packages({"win32api": "pywin32"}) == ["pywin32"]
