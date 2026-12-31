"""Jatek-felismeres: az *eloszor elinditott* jatek beallitasa nyer."""

from __future__ import annotations

import os
import sys

import psutil
import pytest

import refreshswitcher.games as games_module
from refreshswitcher.games import find_active_game, iter_running_games

GAMES = {"a.exe": 240, "b.exe": 360, "c.exe": 144}


def test_no_games_configured_returns_none(fake_processes):
    fake_processes.append((1, "a.exe", 100.0))
    assert find_active_game({}) is None


def test_no_matching_process_returns_none(fake_processes):
    fake_processes.append((1, "explorer.exe", 100.0))
    assert find_active_game(GAMES) is None


def test_single_game_is_matched(fake_processes):
    fake_processes.append((1, "a.exe", 100.0))
    match = find_active_game(GAMES)
    assert match is not None
    assert match.refresh_rate == 240
    assert match.display_name == "a"


def test_process_names_are_case_insensitive(fake_processes):
    fake_processes.append((1, "A.EXE", 100.0))
    assert find_active_game(GAMES).process_name == "a.exe"


def test_first_launched_game_wins_not_the_highest_hz(fake_processes):
    """1. forgatokonyv: a masodikkent inditott jatek beallitasa nem ervenyesul."""
    fake_processes.append((1, "a.exe", 100.0))  # eloszor indult, 240 Hz
    fake_processes.append((2, "b.exe", 200.0))  # kesobb indult, 360 Hz
    match = find_active_game(GAMES)
    assert match is not None
    assert match.process_name == "a.exe"
    assert match.refresh_rate == 240


def test_detection_order_does_not_matter(fake_processes):
    """A processzek bejarasi sorrendje nem befolyasolja az eredmenyt."""
    fake_processes.append((2, "b.exe", 200.0))
    fake_processes.append((1, "a.exe", 100.0))
    assert find_active_game(GAMES).process_name == "a.exe"


def test_second_game_takes_over_when_first_exits(fake_processes):
    fake_processes.extend([(1, "a.exe", 100.0), (2, "b.exe", 200.0), (3, "c.exe", 300.0)])
    assert find_active_game(GAMES).process_name == "a.exe"

    fake_processes.remove((1, "a.exe", 100.0))
    assert find_active_game(GAMES).process_name == "b.exe"

    fake_processes.remove((2, "b.exe", 200.0))
    assert find_active_game(GAMES).process_name == "c.exe"

    fake_processes.clear()
    assert find_active_game(GAMES) is None


def test_two_instances_of_the_same_game(fake_processes):
    fake_processes.extend([(5, "a.exe", 100.0), (6, "a.exe", 150.0)])
    match = find_active_game(GAMES)
    assert match is not None and match.pid == 5


def test_unknown_start_time_sorts_last(fake_processes):
    fake_processes.append((1, "b.exe", None))  # AccessDenied eset: nincs inditasi ido
    fake_processes.append((2, "a.exe", 500.0))
    assert find_active_game(GAMES).process_name == "a.exe"


def test_iter_running_games_is_sorted_by_start_time(fake_processes):
    fake_processes.extend([(3, "c.exe", 300.0), (1, "a.exe", 100.0), (2, "b.exe", 200.0)])
    assert [m.process_name for m in iter_running_games(GAMES)] == ["a.exe", "b.exe", "c.exe"]


def test_reused_pid_does_not_inherit_the_old_name(fake_processes):
    """Ugyanaz a pid mas processze lett: a regi nevnek nyoma sem maradhat."""
    fake_processes.append((7, "a.exe", 100.0))
    assert find_active_game(GAMES).process_name == "a.exe"

    fake_processes[:] = [(7, "explorer.exe", 200.0)]
    assert find_active_game(GAMES) is None

    fake_processes[:] = [(7, "b.exe", 300.0)]
    match = find_active_game(GAMES)
    assert (match.process_name, match.started_at) == ("b.exe", 300.0)


def test_game_that_exits_during_the_check_is_skipped(monkeypatch):
    monkeypatch.setattr(games_module, "list_processes", lambda: [(1, "a.exe"), (2, "b.exe")])
    monkeypatch.setattr(games_module, "process_start_time", lambda pid: None if pid == 1 else 5.0)
    assert [m.process_name for m in iter_running_games(GAMES)] == ["b.exe"]


def test_start_time_is_queried_only_for_games(monkeypatch):
    """Az inditasi idohoz meg kell nyitni a processzt -- csak ahol tenyleg kell."""
    asked: list[int] = []
    monkeypatch.setattr(
        games_module, "list_processes", lambda: [(pid, "mas.exe") for pid in range(300)] + [(999, "a.exe")]
    )
    monkeypatch.setattr(games_module, "process_start_time", lambda pid: asked.append(pid) or 1.0)
    assert find_active_game(GAMES).pid == 999
    assert asked == [999]


class TestProcessList:
    """A processzlista forrasa: Toolhelp-pillanatkep, tartalekkent a psutil."""

    class _Process:
        def __init__(self, pid, name):
            self.pid = pid
            self._name = name

        def name(self):
            if isinstance(self._name, Exception):
                raise self._name
            return self._name

    def test_one_failing_process_does_not_hide_the_others(self, monkeypatch):
        """Egyetlen varatlan ``OSError`` miatt korabban *egy* jatekot sem ismertunk fel."""
        monkeypatch.setattr(
            games_module.psutil,
            "process_iter",
            lambda *args, **kwargs: [
                self._Process(1, OSError("varatlan rendszerhiba")),
                self._Process(2, psutil.AccessDenied(2)),
                self._Process(3, psutil.NoSuchProcess(3)),
                self._Process(4, "a.exe"),
            ],
        )
        assert games_module._psutil_processes() == [(4, "a.exe")]

    def test_snapshot_failure_falls_back_to_psutil(self, monkeypatch):
        def _fail():
            raise OSError("nincs pillanatkep")

        monkeypatch.setattr(games_module.sys, "platform", "win32")
        monkeypatch.setattr(games_module, "_snapshot_processes", _fail)
        monkeypatch.setattr(games_module, "_psutil_processes", lambda: [(4, "a.exe")])
        assert games_module.list_processes() == [(4, "a.exe")]

    def test_own_process_is_listed_with_its_start_time(self):
        """Valodi lekerdezes, hamisitas nelkul -- Windowson a Toolhelp-pillanatkepbol."""
        names = dict(games_module.list_processes())
        assert names[os.getpid()].lower() == psutil.Process().name().lower()
        assert games_module.process_start_time(os.getpid()) == psutil.Process().create_time()

    def test_start_time_of_a_dead_process_is_none(self, monkeypatch):
        def _gone(pid):
            raise psutil.NoSuchProcess(pid)

        monkeypatch.setattr(games_module.psutil, "Process", _gone)
        assert games_module.process_start_time(1) is None

    def test_inaccessible_start_time_is_unknown_not_missing(self, monkeypatch):
        """Az emelt joggal futo jatek inditasi ideje nem olvashato, de a jatek fut."""

        def _denied(pid):
            raise psutil.AccessDenied(pid)

        monkeypatch.setattr(games_module.psutil, "Process", _denied)
        assert games_module.process_start_time(1) == games_module._UNKNOWN_START

    @pytest.mark.skipif(sys.platform != "win32", reason="a Toolhelp API csak Windowson letezik")
    def test_snapshot_agrees_with_psutil(self):
        snapshot = dict(games_module._snapshot_processes())
        assert len(snapshot) > 5
        common = [proc for proc in psutil.process_iter() if proc.pid in snapshot and proc.pid > 4]
        assert len(common) > 5
        for proc in common[:20]:
            try:
                name = proc.name()
            except psutil.Error:
                continue
            # A vedett rendszerfolyamatok ("Secure System") nevet a psutil uresen adja.
            assert name.lower() in ("", snapshot[proc.pid].lower())
