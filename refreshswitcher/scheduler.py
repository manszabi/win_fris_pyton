"""Windows Task Scheduler integracio (automatikus inditas bejelentkezeskor).

Javitott hibak a korabbi valtozatokhoz kepest:

* **A feladatot a Feladatutemezo 72 ora utan leallitotta**, laptopon pedig
  akkor is, amikor kihuztad a toltot. Ezek a ``schtasks /create``
  alapertelmezesei, es a parancsnak nincs is kapcsoloja hozzajuk -- a program
  "csak ugy eltunt" a talcarol, nyom nelkul. A feladat ezert most egy teljes
  XML-leirasbol keszul, amiben egyik korlat sincs benne.
* **A ``stop`` eddig megolte a futo peldanyt**, igy a kijelzo a jatek
  frekvenciajan maradt. Most szabalyos kilepest ker (lasd ``stopsignal.py``),
  es csak a nem reagalo -- vagy regi -- peldanyt allitja le erovel.
* A kenyszeritett leallitas minden olyan Python-folyamatot megolt, aminek a
  parancssoraban ``tray.py`` szerepelt: mas programet is. Most ellenorzi, hogy
  a ``tray.py`` mellett tenyleg ez a csomag van-e.
* A ``schtasks`` kimenete **nem UTF-8**: magyar Windowson OEM kodlapot (852)
  hasznal, es a ``text=True`` dekodolas ``UnicodeDecodeError``-t dobhatott.
* PyInstaller-rel keszult exe eseten a regi valtozat a *forraskodot* probalta
  volna inditani, ami az exe mellett nem letezik.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from . import stopsignal
from .paths import app_dir
from .stopsignal import StopOutcome

logger = logging.getLogger(__name__)

TASK_NAME = "DisplayRefreshRateSwitcher"

#: Ennyi ideig varunk egy szabalyos kilepesre. A tray maga legfeljebb
#: ``SHUTDOWN_TIMEOUT`` (8 mp) ideig fejezi be a munkat.
STOP_TIMEOUT = 15.0
#: Ennyi ideig varunk, hogy a frissen inditott program jelentkezzen, mielott
#: ujra kerjuk az inditast (ha megis epp indul, az utemezo eldobja a kerest)...
START_TIMEOUT = 10.0
#: ...osszesen ennyiszer. Az onallo exe minden inditaskor kicsomagolja magat,
#: ami lassu gepen fel percig is eltarthat.
_START_ATTEMPTS = 3

_ERROR_ACCESS_DENIED = 5
_ACCESS_DENIED_HINTS = ("access is denied", "hozzaferes megtagadva", "hozzáférés megtagadva")


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Egy lefuttatott kulso parancs eredmenye."""

    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def message(self) -> str:
        return (self.stderr.strip() or self.stdout.strip()) or f"hibakod: {self.returncode}"

    @property
    def access_denied(self) -> bool:
        blob = f"{self.stdout}\n{self.stderr}".lower()
        return self.returncode == _ERROR_ACCESS_DENIED or any(hint in blob for hint in _ACCESS_DENIED_HINTS)


def _decode(raw: bytes) -> str:
    """Konzolos kimenet dekodolasa: OEM kodlap -> ANSI -> UTF-8, veszteseg nelkul."""
    for encoding in ("oem", "mbcs", "utf-8"):
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _run(command: list[str], *, timeout: float = 60.0) -> CommandResult:
    """Kulso parancs futtatasa konzolablak es kodolasi hiba nelkul."""
    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(  # noqa: S603 - fix, nem felhasznaloi parancs
            command,
            capture_output=True,
            timeout=timeout,
            check=False,
            creationflags=creationflags,
        )
    except FileNotFoundError:
        return CommandResult(127, "", f"A(z) {command[0]!r} parancs nem talalhato.")
    except subprocess.TimeoutExpired:
        return CommandResult(124, "", f"A(z) {command[0]!r} parancs idotullepes miatt megszakadt.")
    return CommandResult(completed.returncode, _decode(completed.stdout), _decode(completed.stderr))


# -- a feladat leirasa -------------------------------------------------------


def launch_target() -> tuple[str, str]:
    """A bejelentkezeskor inditando program: ``(exe, argumentumok)``.

    Frozen (PyInstaller) modban maga az exe indul. Egyebkent a ``pythonw.exe``
    -- konzolablak nelkul -- a ``tray.py`` inditoval, vagy, ha az nincs meg
    (``pip install`` utan), magaval a csomaggal.
    """
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve()), ""

    # Nincs resolve(): a venv Pythonja szimbolikus hivatkozas is lehet, es a
    # feloldott cel mar a rendszer Pythonja volna, a csomagjaink nelkul.
    interpreter = Path(os.path.abspath(sys.executable))
    # Csak a fajlnevet csereljuk, nem az egesz utvonalban keresunk.
    pythonw = interpreter.with_name(interpreter.name.replace("python", "pythonw", 1))
    if not pythonw.is_file():
        pythonw = interpreter
    script = app_dir() / "tray.py"
    return str(pythonw), f'"{script}"' if script.is_file() else "-m refreshswitcher tray"


def _current_user_sid() -> str | None:
    """A bejelentkezett felhasznalo azonositoja (SID), vagy ``None``.

    A nev helyett azert ez kell, mert a nevet a Windows a gep, a tartomany es
    a Microsoft-fiok szerint maskepp-maskepp irja.
    """
    result = _run(["whoami", "/user", "/fo", "csv", "/nh"])
    # Az utolso talalat kell: elotte a gep- es a felhasznalonev all.
    found = re.findall(r"\bS-1-\d+(?:-\d+)+\b", result.stdout)
    if result.ok and found:
        return str(found[-1])
    logger.info("A felhasznalo SID-je nem allapithato meg: %s", result.message)
    return None


_TASK_XML = """\
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>A kijelzo frissitesi frekvenciajat valtja jatekokhoz (RefreshSwitcher).</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>{user}
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">{user}
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>{run_level}</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>{arguments}
    </Exec>
  </Actions>
</Task>
"""


def _task_xml(*, elevated: bool, user_sid: str | None) -> str:
    """A feladat teljes leirasa.

    ``ExecutionTimeLimit PT0S`` = nincs idokorlat; az akkumulatoros feltetelek
    kikapcsolva. ``InteractiveToken`` -> a tray ikon a bejelentkezett
    felhasznalo munkameneteben lathato.
    """
    command, arguments = launch_target()
    return _TASK_XML.format(
        user=f"\n      <UserId>{escape(user_sid)}</UserId>" if user_sid else "",
        # Emelt szint csak akkor kell, ha a program mas felhasznalo
        # folyamatait is figyelne; kulonben felesleges kockazat.
        run_level="HighestAvailable" if elevated else "LeastPrivilege",
        command=escape(command),
        arguments=f"\n      <Arguments>{escape(arguments)}</Arguments>" if arguments else "",
    )


# -- muveletek ----------------------------------------------------------------


def install(*, elevated: bool = False) -> CommandResult:
    """Letrehozza (vagy felulirja) a bejelentkezeskori inditasi feladatot."""
    xml = _task_xml(elevated=elevated, user_sid=_current_user_sid())
    try:
        with tempfile.TemporaryDirectory(prefix="refreshswitcher-") as folder:
            path = Path(folder) / "task.xml"
            path.write_text(xml, encoding="utf-16")  # BOM-mal: a schtasks ezt varja
            return _run(["schtasks", "/create", "/tn", TASK_NAME, "/xml", str(path), "/f"])
    except OSError as exc:
        return CommandResult(1, "", f"A feladat leirasa nem irhato ki: {exc}")


def remove() -> CommandResult:
    """Torli a feladatot. A futo peldanyt nem allitja le: arra a ``stop`` valo."""
    return _run(["schtasks", "/delete", "/tn", TASK_NAME, "/f"])


def start() -> CommandResult:
    """Elinditja a feladatot, es megvarja, hogy a program tenyleg elinduljon.

    A ``schtasks /run`` akkor is sikert jelent, ha a program azonnal hibaval
    kilep; ilyenkor eddig a telepito is azt irta ki, hogy "fut". Kozvetlenul
    egy leallitas utan pedig az utemezo meg futonak hiheti az elozo peldanyt,
    es szo nelkul eldobja a kerest -- ezert probaljuk tobbszor.
    """
    if stopsignal.instance_running():
        return CommandResult(0, "Mar fut egy peldany.", "")
    for _attempt in range(_START_ATTEMPTS):
        result = _run(["schtasks", "/run", "/tn", TASK_NAME])
        if not result.ok or stopsignal.wait_until_running(START_TIMEOUT) is not False:
            return result
    return CommandResult(
        1, "", "A feladat elindult, de a program nem jelentkezett be, vagy azonnal kilepett."
    )


def query() -> CommandResult:
    """Lekerdezi a feladat allapotat."""
    return _run(["schtasks", "/query", "/tn", TASK_NAME, "/v", "/fo", "list"])


def _stop_powershell_script() -> str:
    """A nem reagalo peldanyokat kenyszeritve leallito PowerShell script.

    ``Win32_Process`` (CIM) hasznalata, mert a ``Get-Process`` altal visszaadott
    ``System.Diagnostics.Process`` objektumnak nincs ``CommandLine`` mezoje.

    Csak azt allitja le, ami biztosan a mienk es a sajat munkamenetunkben fut:
    a ``RefreshSwitcher.exe``-t, a csomagot futtato Pythont, es azt a
    ``tray.py``-t, ami mellett tenyleg ott a ``refreshswitcher`` csomag.

    Nem csak a sajat folyamatot, hanem az **osszes oset** is kihagyjuk. A venv
    ``Scripts\\python.exe``-je ugyanis csak egy atiranyito, ami gyerek-
    folyamatkent inditja a valodi interpretert, ugyanazzal a parancssorral --
    a szulo tehat ugyanugy "refreshswitcher" folyamatnak latszik. Ha azt
    leloennenk, a job object miatt a sajat folyamatunk is vele halna: a
    ``remove`` igy a feladat torlese elott szakadna meg.
    """
    own_pid = os.getpid()
    # \x22 = idezojel: igy a script egyetlen idezojelet sem tartalmaz, es nem
    # fugg attol, hogyan ertelmezi azokat a parancssor.
    return (
        "$ErrorActionPreference = 'SilentlyContinue';"
        "$module = '\\s-m\\s+\\x22?refreshswitcher(\\x22|\\s|$)';"
        "$starter = '\\s(?:\\x22([^\\x22]+\\\\tray\\.py)\\x22|(\\S+\\\\tray\\.py))(\\s|$)';"
        "$all = @(Get-CimInstance Win32_Process);"
        "$skip = @{};"
        f"$cursor = [int]{own_pid};"
        "while ($cursor -and -not $skip.ContainsKey($cursor)) {"
        "  $skip[$cursor] = $true;"
        "  $parent = $all | Where-Object { [int]$_.ProcessId -eq $cursor } | Select-Object -First 1;"
        "  $cursor = if ($parent) { [int]$parent.ParentProcessId } else { 0 }"
        "};"
        f"$self = $all | Where-Object {{ [int]$_.ProcessId -eq {own_pid} }} | Select-Object -First 1;"
        "$targets = @($all | Where-Object {"
        "  $ours = $false;"
        "  if ($_.SessionId -ne $self.SessionId) { }"
        "  elseif ($_.Name -match '^refreshswitcher(-tray)?\\.exe$') { $ours = $true }"
        "  elseif ($_.Name -match '^pythonw?[\\d.]*\\.exe$') {"
        "    if ($_.CommandLine -match $module) { $ours = $true }"
        "    elseif ($_.CommandLine -match $starter) {"
        "      $script = if ($Matches[1]) { $Matches[1] } else { $Matches[2] };"
        "      $package = Join-Path (Split-Path -Parent $script) 'refreshswitcher\\__init__.py';"
        "      $ours = Test-Path -LiteralPath $package"
        "    }"
        "  };"
        "  $ours -and -not $skip.ContainsKey([int]$_.ProcessId)"
        "});"
        "if ($targets.Count -eq 0) { Write-Output 'Nem talalhato a futo peldany folyamata.'; exit 1 };"
        "$targets | ForEach-Object { Stop-Process -Id $_.ProcessId -Force };"
        "$targets | ForEach-Object { Wait-Process -Id $_.ProcessId -Timeout 5 };"
        "$left = @($targets | Where-Object { Get-Process -Id $_.ProcessId });"
        "if ($left.Count -gt 0) { Write-Output ('Nem allithato le ' + $left.Count + ' folyamat.'); exit 1 };"
        "Write-Output ('Kenyszeritve leallitva: ' + $targets.Count + ' folyamat.')"
    )


def _kill() -> CommandResult:
    """Vegso eszkoz: a futo peldany folyamatainak kenyszeritett leallitasa."""
    result = _run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            _stop_powershell_script(),
        ],
        timeout=90.0,
    )
    if result.ok and not stopsignal.instance_running():
        return result
    return CommandResult(
        result.returncode or 1,
        "",
        f"A futo peldanyt nem sikerult leallitani ({result.message}) "
        "Lepj ki a tray ikon menujebol, majd probald ujra.",
    )


def stop() -> CommandResult:
    """Leallitja a futo peldanyt: szabalyosan, es csak vegso esetben erovel."""
    outcome = stopsignal.request_stop(STOP_TIMEOUT)
    if outcome is StopOutcome.NOT_RUNNING:
        return CommandResult(0, "Nem futott peldany.", "")
    if outcome is StopOutcome.STOPPED:
        return CommandResult(0, "A futo peldany leallt.", "")
    if outcome is StopOutcome.ACCESS_DENIED:
        return CommandResult(_ERROR_ACCESS_DENIED, "", "A futo peldany rendszergazdai joggal fut.")
    return _kill()
