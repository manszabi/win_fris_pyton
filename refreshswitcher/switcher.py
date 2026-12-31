"""A frissitesi frekvencia figyelo- es valtologika.

Tervezesi dontesek a regi ``monitor_loop``-hoz kepest:

* **Nincs ``game_was_running`` allapotjelzo.** A regi harom-agu logika a
  tenyleges kijelzo-allapottol fuggetlenul vezetett sajat allapotot, ami
  elcsuszhatott (pl. alvas utan a Windows visszaall 60 Hz-re, de a program
  azt hitte, minden rendben). Itt minden korben a *kivant* es a *tenyleges*
  frekvenciat hasonlitjuk ossze -- onmagat javito rendszer.
* **``stop_event.wait()`` a ``time.sleep()`` helyett.** A regi valtozatban a
  kilepes akar egy teljes ``check_interval``-t varakozott (nagy intervallum
  eseten a program "lefagyottnak" latszott).
* **Kilepeskor visszaall az alapertelmezett frekvencia.**
* **Hibaelnyomas es exponencialis ritkitas**: ismetlodo hiba nem irodik ki
  masodpercenkent a logba, es nem terheli feleslegesen a rendszert.
* **Monitor-azonossag kovetese**: ha futas kozben kihuzol egy kijelzot, a
  sorszamok elcsusznak; ilyenkor a program figyelmeztet, es nem allitgatja
  csendben a rossz monitort.
* **Nev szerinti kivalasztas rogzitese**: a Windows egy ebredes vagy
  ujracsatlakozas utan atmenetileg ``Generic PnP Monitor``-kent jelenti a
  kijelzot, ilyenkor a nevre allitott kivalasztas nem talalna semmit. A
  korabban azonositott eszkozt ezert megjegyezzuk, es addig hasznaljuk, amig
  csatlakozik.
* **Kezi frekvencia tisztelete**: ``enforce_default: false`` eseten jatek
  nelkul nem nyulunk a kijelzohoz, de amit egy jatek miatt *mi* allitottunk at,
  azt a jatek bezarasakor visszaallitjuk a jatek elotti ertekre.
* **Ebresztes**: alvas/hibernalas utan (es kijelzovaltaskor) a tray kivulrol
  ``wake()``-el jelez, igy a kovetkezo ellenorzes azonnal lefut, es a
  hibaritkitas is nullazodik -- nem kell akar egy percet varni arra, hogy a
  frekvencia helyrealljon.
* **Visszaolvasas minden valtas utan**: a driver "sikerult" valasza keves. Az
  59,94 Hz-es modot a Windows 59-kent jelenti akkor is, ha 60-at kertunk;
  visszaolvasas nelkul a program minden korben ujra atvaltana.
* **Semmit nem jegyzunk meg orokre**: egy ebredes utani elso elutasitas
  tobbnyire csak annyit jelent, hogy a monitor meg nem allt fel. Az
  elutasitott frekvenciat ritkulo idokozonkent ujraprobaljuk.
* **Nem hadakozunk**: ha egy jatek (vagy mas program) mindig visszaallitja a
  sajat frekvenciajat, nehany probalkozas utan szunetet tartunk. A valtas
  maga is ``WM_DISPLAYCHANGE``-et kuld, tehat a ket program kulonben
  varakozas nelkul, masodpercenkent sokszor villogtatna a kepernyot.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from .config import Config, ConfigWatcher
from .display import (
    DisplayError,
    DisplayMode,
    Monitor,
    RefreshRateCache,
    current_mode,
    describe_monitors,
    nearest_rate,
    resolve_monitor,
    set_refresh_rate,
)
from .games import GameMatch, find_active_game

logger = logging.getLogger(__name__)

#: Kilepeskor legfeljebb ennyi masodpercig erdemes megvarni a figyelociklust
#: (es vele a frekvencia visszaallitasat).
SHUTDOWN_TIMEOUT = 8.0

#: Ennyi egymast koveto sikertelen kor utan ritkitjuk az ujraprobalkozast.
_BACKOFF_AFTER_FAILURES = 3
#: A ritkitott ujraprobalkozas felso hatara masodpercben.
_MAX_BACKOFF_SECONDS = 60.0
#: Ennyi ideig varunk ket kor kozott, ha meg egyaltalan nincs ervenyes config.
_NO_CONFIG_INTERVAL = 5.0
#: Legfeljebb ennyi *kulonbozo* hibauzenetet irunk ki egy hibas idoszakban.
_MAX_REPORTED_FAILURES = 20

#: A sajat modvaltasunk is kijelzovaltas-ertesitest valt ki: az ennyi
#: masodpercen belul erkezo ertesites nem uj helyzet.
_OWN_CHANGE_SECONDS = 5.0

#: Elutasitott frekvencia ujraprobalasa: eloszor ennyi masodperc mulva...
_RETRY_FIRST_SECONDS = 30.0
#: ...majd mindig ketszer annyi ido utan, de legfeljebb ennyi masodpercenkent.
_RETRY_MAX_SECONDS = 900.0

#: Ha valaki ennyiszer allitotta vissza, amit beallitottunk...
_TUG_OF_WAR_LIMIT = 5
#: ...ennyi masodpercen belul...
_TUG_OF_WAR_WINDOW = 60.0
#: ...akkor ennyi masodpercig nem probalkozunk. Utana egyetlen probalkozas jon;
#: ha azt is visszaallitjak, a szunet ketszeresere no...
_TUG_OF_WAR_PAUSE = 300.0
#: ...de legfeljebb ennyi masodpercre.
_TUG_OF_WAR_MAX_PAUSE = 3600.0

#: Egy frekvencia egy konkret kijelzon: ``(eszkoznev, kert Hz)``.
RateKey = tuple[str, int]


@dataclass(frozen=True, slots=True)
class SwitcherState:
    """A felhasznaloi feluletnek (tray) atadott pillanatnyi allapot."""

    #: A monitor *tenyleges* frekvenciaja, nem a kivant.
    refresh_rate: int
    game: GameMatch | None = None
    monitor: Monitor | None = None
    #: Vegzetes hiba (nincs config, nincs monitor) -- a program nem tud dolgozni.
    error: str | None = None
    #: Nem vegzetes problema (pl. a kert Hz nem tamogatott) -- a program fut tovabb.
    warning: str | None = None

    @property
    def game_name(self) -> str | None:
        return self.game.display_name if self.game else None


class StateListener(Protocol):
    """Allapotvaltozas-ertesito (a tray ikon implementalja)."""

    def __call__(self, state: SwitcherState) -> None: ...


@dataclass(frozen=True, slots=True)
class _Hold:
    """Egy (most) nem beallithato frekvencia: miert, es mikor erdemes ujra probalni."""

    message: str
    until: float
    #: Mennyi volt a varakozas; a kovetkezo ketszer ekkora.
    delay: float


class RefreshSwitcher:
    """A figyelociklus. Szalbiztosan leallithato a ``stop`` metodussal."""

    def __init__(
        self,
        watcher: ConfigWatcher,
        listener: StateListener | Callable[[SwitcherState], None] | None = None,
        *,
        follow_log_level: bool = True,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._watcher = watcher
        self._listener = listener
        self._clock = clock
        self._stop_event = threading.Event()
        #: A varakozas megszakitasa: a leallas es az ebresztes is ezt allitja be.
        self._interrupt = threading.Event()
        #: Ebredes utan a kovetkezo korben eldobjuk a gyorsitotarazott dontesteket.
        self._resync = False
        self._rate_cache = RefreshRateCache()
        self._state: SwitcherState | None = None
        self._state_lock = threading.Lock()
        #: Amirol mar tudjuk, hogy (most) nem allithato be. Az uzenetet is
        #: taroljuk, hogy korrol korre ugyanazt jelentsuk (kulonben a tray
        #: allapota feleslegesen valtozna).
        self._rejected: dict[RateKey, _Hold] = {}
        #: Amit mar beallitottunk: ezeknel az 1 Hz elteres csak kerekites.
        self._settled: set[RateKey] = set()
        #: Az elozo korben kert frekvencia.
        self._wanted: RateKey | None = None
        #: Az a frekvencia, amit mar elertunk (es most is kell), es hogy mikor.
        self._reached: RateKey | None = None
        self._reached_at = 0.0
        #: A legutobbi sajat modvaltasunk ideje.
        self._switched_at = float("-inf")
        #: Mikor allitotta vissza valaki mas a mar elert frekvenciat.
        self._reverts: deque[float] = deque(maxlen=_TUG_OF_WAR_LIMIT)
        #: Szunet, ha masik programmal hadakoznank. A lejart bejegyzes marad:
        #: ebbol tudjuk, hogy a kovetkezo visszaallitas ugyanannak a folytatasa.
        self._truce: dict[RateKey, _Hold] = {}
        self._consecutive_failures = 0
        #: Az aktualis hibas idoszakban mar naplozott uzenetek -> hanyszor fordult elo.
        self._reported_failures: dict[str, int] = {}
        #: Az utolso eszkoz, amin valtoztattunk -- ezt allitjuk vissza kilepeskor.
        self._touched_device: str | None = None
        #: Az elozo korben hasznalt config: a visszaallitasnal ez szamit, mert
        #: az uj mar egy masik monitorra vonatkozhat.
        self._applied_config: Config | None = None
        #: (config-generacio, felbontas): valtozasakor ujraertekeljuk az elutasitasokat.
        self._fingerprint: tuple[int, int, int] | None = None
        #: Az elozo korben feloldott monitor azonossaga (kihuzas eszlelesehez).
        self._monitor_identity: tuple[str, str] | None = None
        #: Nev szerinti kivalasztashoz: (a config szovege, a hozza talalt eszkoz).
        self._pinned: tuple[str, str] | None = None
        #: Igaz, ha epp a rogzitett eszkozre esunk vissza (csak egyszer naplozzuk).
        self._pinned_fallback = False
        #: ``enforce_default: false`` eseten: a jatek elotti (kezzel allitott)
        #: frekvencia, amire a jatek bezarasa utan visszaterunk.
        self._pre_game_rate: int | None = None
        #: A legutobbi, jatek nelkuli korben latott frekvencia.
        self._idle_rate: int | None = None
        #: Ha a visszaallas nem sikerult: ezen az erteken maradt a kijelzo.
        self._stuck_rate: int | None = None
        #: A legutobb alkalmazott naploszint (a config menet kozben valtozhat).
        self._applied_log_level: str | None = None
        #: ``False`` eseten a naploszintet kivulrol rogzitettek (pl. ``--verbose``).
        self._follow_log_level = follow_log_level

    # -- vezerles ----------------------------------------------------------

    def stop(self) -> None:
        """Jelzi a ciklusnak, hogy alljon le. Tobbszor is hivhato."""
        self._stop_event.set()
        self._interrupt.set()

    def wake(self, reason: str = "") -> None:
        """Azonnali ujraellenorzest ker (alvas utani ebredes, kijelzovaltas).

        Szalbiztos es nem blokkolo: a hivo -- tipikusan a Windows
        uzenethurokja -- csak jelez, minden munka a figyelociklusban tortenik.
        """
        self._resync = True
        self._interrupt.set()
        if reason:
            logger.debug("Ebresztes: %s", reason)

    @property
    def stopping(self) -> bool:
        return self._stop_event.is_set()

    @property
    def state(self) -> SwitcherState | None:
        with self._state_lock:
            return self._state

    def _publish(self, state: SwitcherState) -> None:
        with self._state_lock:
            if self._state == state:
                return
            self._state = state
        if self._listener is None:
            return
        try:
            self._listener(state)
        except Exception:
            logger.exception("Az allapot-ertesito hibat dobott.")

    # -- fociklus ----------------------------------------------------------

    def run(self) -> None:
        """A figyelociklus. Blokkol, amig a ``stop`` meg nem hivodik."""
        logger.info("Figyelociklus indul (config: %s)", self._watcher.path)
        try:
            while not self._stop_event.is_set():
                interval = self._tick()
                self._interrupt.wait(interval)
                if self._stop_event.is_set():
                    break
                # Az esetleg kozben erkezo ujabb ebresztest nem veszitjuk el:
                # a torles utan azonnal kovetkezik egy teljes ellenorzes.
                self._interrupt.clear()
        finally:
            self._restore_on_exit()
            logger.info("Figyelociklus leallt.")

    def _tick(self) -> float:
        """Egy ellenorzesi kor. A kovetkezo varakozas hosszat adja vissza.

        Semmilyen hibat nem enged ki: egy itt elszallo szal utan a tray ikon
        tovabb mutatna az utolso erteket, mikozben mar semmi nem figyel.
        """
        config = self._watcher.current
        try:
            if self._resync:
                self._apply_resync()
            config = self._watcher.reload_if_changed()
            if config is None:
                # Meg soha nem sikerult ervenyes configot betolteni.
                return self._handle_failure(None, f"Ervenytelen vagy hianyzo config: {self._watcher.path}")
            self._apply_log_level(config)
            return self._apply_config(config)
        except DisplayError as exc:
            return self._handle_failure(config, str(exc))
        except Exception as exc:  # noqa: BLE001 - a hiba (stacktrace-szel) a _log_failure-ben kerul a naploba
            return self._handle_failure(config, str(exc) or type(exc).__name__, unexpected=exc)

    def _apply_log_level(self, config: Config) -> None:
        """A config ``log_level`` beallitasa ujrainditas nelkul is ervenyesul."""
        if not self._follow_log_level or config.log_level == self._applied_log_level:
            return
        if self._applied_log_level is not None:
            logger.warning("Naploszint: %s -> %s", self._applied_log_level, config.log_level)
        self._applied_log_level = config.log_level
        logging.getLogger(__name__.split(".", 1)[0]).setLevel(config.log_level)

    def _apply_resync(self) -> None:
        """Ebredes utani ujrakezdes: a megjegyzett dontesek elavultak.

        Alvas/hibernalas alatt a kijelzo mas modra allhat, es a driver mas
        frekvenciakat kinalhat, ezert a gyorsitotarakat eldobjuk. A
        hibaritkitast is visszavesszuk: egy ebredes uj helyzet, nem a korabbi
        hiba folytatasa.

        A monitor *azonossagat* szandekosan megtartjuk: a kihuzas is
        kijelzovaltas, es ha elfelejtenenk, melyik monitort allitottuk
        eddig, pont a sorszamok elcsuszasat nem vennenk eszre.
        """
        self._resync = False
        self._rate_cache.clear()
        if self._clock() - self._switched_at > _OWN_CHANGE_SECONDS:
            # Kulonben egy "sikerult, de megsem valtott" driver minden
            # probalkozasa azonnal kivaltana a kovetkezot.
            self._rejected.clear()
        self._consecutive_failures = min(self._consecutive_failures, 1)

    def _apply_config(self, config: Config) -> float:
        monitor = self._resolve_monitor(config)
        if monitor is None:
            # Tipikus ok: futas kozben kihuzott kijelzo.
            # Az elerheto monitorok felsorolasa a leghasznosabb resz a
            # felhasznalonak: ebbol latja, mire kell atirnia a configot.
            return self._handle_failure(
                config,
                f"A(z) {config.monitor!r} monitor nem talalhato "
                f"(kihuztad, vagy elaludt a kijelzo?). Elerheto: {describe_monitors()}",
            )

        self._check_monitor_identity(monitor, config)
        self._applied_config = config

        mode = current_mode(monitor.device_name)
        self._invalidate_if_changed(mode.width, mode.height)

        game = find_active_game(config.games)
        desired = self._desired_rate(config, mode, game)
        rate, warning = self._ensure_rate(config, monitor, mode, desired, game)
        if game is None:
            self._note_idle_rate(rate, restored=warning is None)

        if self._consecutive_failures:
            logger.warning("A monitorozas helyreallt (%s).", monitor.friendly_name)
        self._consecutive_failures = 0
        self._reported_failures.clear()

        self._publish(SwitcherState(refresh_rate=rate, game=game, monitor=monitor, warning=warning))
        return config.check_interval

    # -- a kivant frekvencia ------------------------------------------------

    def _desired_rate(self, config: Config, mode: DisplayMode, game: GameMatch | None) -> int:
        """A kivant frekvencia ebben a korben.

        ``enforce_default: false`` eseten jatek nelkul a kezzel allitott
        frekvencia a kivant -- kiveve, ha egy jatek miatt mi allitottuk at:
        akkor a jatek bezarasa utan a jatek elotti ertekre terunk vissza.
        """
        if config.enforce_default:
            self._pre_game_rate = None
            self._stuck_rate = None
            return game.refresh_rate if game else config.default_refresh_rate
        if game is not None:
            if self._pre_game_rate is None:
                # Nem a *mostani* ertek a jatek elotti: a teljes kepernyos
                # jatekok sajat modvaltasa is felebreszt minket, igy ez a kor
                # gyakran mar a jatek altal beallitott frekvenciat latja.
                self._pre_game_rate = self._idle_rate if self._idle_rate is not None else mode.frequency
            self._stuck_rate = None
            return game.refresh_rate
        if self._stuck_rate is not None and mode.frequency != self._stuck_rate:
            # A visszaallas eddig nem sikerult, de kozben a felhasznalo (vagy a
            # Windows) mar atallitotta: innen ismet az o erteke az ervenyes.
            self._pre_game_rate = None
        return self._pre_game_rate if self._pre_game_rate is not None else mode.frequency

    def _note_idle_rate(self, rate: int, *, restored: bool) -> None:
        """Jatek nelkuli kor vege: megjegyzi, mire kell majd visszaterni."""
        if restored:
            self._pre_game_rate = None
            self._stuck_rate = None
            self._idle_rate = rate
        elif self._pre_game_rate is not None:
            # A jatek elotti ertek most nem allithato be; kesobb ujraprobaljuk.
            self._stuck_rate = rate

    # -- a frekvencia beallitasa ---------------------------------------------

    def _ensure_rate(
        self,
        config: Config,
        monitor: Monitor,
        mode: DisplayMode,
        desired: int,
        game: GameMatch | None,
    ) -> tuple[int, str | None]:
        """Beallitja a kivant frekvenciat, ha kell.

        Visszateres: ``(tenyleges_hz, figyelmeztetes)``. A figyelmeztetes nem
        vegzetes -- a program tovabb fut a monitor jelenlegi modjan.
        """
        key = (monitor.device_name, desired)
        if key != self._wanted:
            # Jatek indult vagy allt le: ami eddig tortent, az mar nem szamit.
            self._wanted = key
            self._reverts.clear()
            self._truce.clear()
        if self._is_at(key, mode.frequency):
            self._mark_reached(key)
            return mode.frequency, None

        blocked = self._blocked(key) or self._check_tug_of_war(key, monitor, mode)
        if blocked is not None:
            return mode.frequency, blocked

        retry = key in self._rejected
        if retry:
            # Azota mas modokat is kinalhat a monitor: ne a regi listabol dolgozzunk.
            self._rate_cache.clear()
        supported = self._rate_cache.get(monitor.device_name, mode)
        target = nearest_rate(desired, supported)
        if target is None:
            message = (
                f"A {desired} Hz nem tamogatott a(z) {monitor.friendly_name} monitoron "
                f"{mode.width}x{mode.height} felbontason. "
                f"Tamogatott: {', '.join(f'{rate} Hz' for rate in supported)}"
            )
            return mode.frequency, self._refuse(key, message)
        if mode.frequency == target:
            self._mark_reached(key)
            return mode.frequency, None

        # Ismetelt probalkozas ne irja tele a naplot: az elso alkalom mar benne van.
        level = logging.DEBUG if retry else logging.WARNING
        self._log_change(config, monitor, target, game, level=level)
        return self._switch(key, monitor, mode, target, failure_level=level)

    def _switch(
        self, key: RateKey, monitor: Monitor, mode: DisplayMode, target: int, *, failure_level: int
    ) -> tuple[int, str | None]:
        """Az egyetlen hely, ahol tenylegesen modot valtunk; ellenorzi is az eredmenyt."""
        if not set_refresh_rate(monitor.device_name, target, failure_level=failure_level):
            message = f"A {target} Hz beallitasa nem sikerult (a driver visszautasitotta)."
            return mode.frequency, self._refuse(key, message, logged=True)

        self._touched_device = monitor.device_name
        self._switched_at = self._clock()
        # A "sikerult" valasz keves: olvassuk vissza a tenyleges erteket.
        actual = current_mode(monitor.device_name).frequency
        if abs(actual - key[1]) > 1:
            message = f"A driver elfogadta a {target} Hz-et, de a kijelzo {actual} Hz-en maradt."
            return actual, self._refuse(key, message)

        if key in self._rejected:
            logger.warning("A %d Hz beallitasa most mar sikerult (%s).", target, monitor.friendly_name)
        self._mark_reached(key)
        return actual, None

    def _is_at(self, key: RateKey, frequency: int) -> bool:
        """A kert frekvencian all-e a kijelzo?

        A Windows egesz Hz-ben szamol, az 59,94 Hz-es modot tehat 59-nek es
        60-nak is mondhatja. Az 1 Hz elterest viszont csak akkor fogadjuk el, ha
        mar kiderult, hogy a kert ertekhez ennel kozelebb nem jutunk.
        """
        return frequency == key[1] or (key in self._settled and abs(frequency - key[1]) <= 1)

    def _mark_reached(self, key: RateKey) -> None:
        """A kijelzo a kert frekvencian all."""
        if key != self._reached:
            self._reached = key
            self._reached_at = self._clock()
        self._settled.add(key)
        self._rejected.pop(key, None)

    def _log_change(
        self, config: Config, monitor: Monitor, target: int, game: GameMatch | None, *, level: int
    ) -> None:
        if game is not None:
            logger.log(
                level,
                "Jatek fut: %s -> valtas %d Hz-re (%s)",
                game.display_name,
                target,
                monitor.friendly_name,
            )
        elif config.enforce_default:
            logger.log(level, "Visszaallas alapertelmezettre: %d Hz (%s)", target, monitor.friendly_name)
        else:
            logger.log(level, "Visszaallas a jatek elotti %d Hz-re (%s)", target, monitor.friendly_name)

    def _blocked(self, key: RateKey) -> str | None:
        """Az ervenyes elutasitas vagy szunet oka; ``None``, ha szabad probalkozni."""
        now = self._clock()
        for hold in (self._truce.get(key), self._rejected.get(key)):
            if hold is not None and now < hold.until:
                return hold.message
        return None

    def _refuse(self, key: RateKey, message: str, *, logged: bool = False) -> str:
        """Megjegyzi, hogy a frekvencia most nem allithato be; ritkulva ujraprobaljuk."""
        previous = self._rejected.get(key)
        delay = _RETRY_FIRST_SECONDS if previous is None else min(previous.delay * 2, _RETRY_MAX_SECONDS)
        self._rejected[key] = _Hold(message, self._clock() + delay, delay)
        if not logged and (previous is None or previous.message != message):
            logger.warning("%s", message)
        return message

    def _check_tug_of_war(self, key: RateKey, monitor: Monitor, mode: DisplayMode) -> str | None:
        """Szunetet rendel el, ha valaki mindig visszaallitja, amit mar elertunk.

        Akkor hivjuk, amikor a kijelzo nem a kivant frekvencian all. Ha az elozo
        korben meg jo volt, azota valaki mas allitotta at: ez egyszer-ketszer
        termeszetes (alvas utani visszaallas, a jatek indulasa), sorozatban nem.
        """
        if key != self._reached:
            return None
        now = self._clock()
        self._reverts.append(now)
        self._reached = None  # amig ujra el nem erjuk, ez egyetlen visszaallitas

        previous = self._truce.get(key)
        if previous is not None and now - self._reached_at > _TUG_OF_WAR_WINDOW:
            # A szunet ota rendben volt: ez mar nem ugyanannak a folytatasa.
            del self._truce[key]
            previous = None
        if previous is None:
            repeated = (
                len(self._reverts) >= _TUG_OF_WAR_LIMIT and now - self._reverts[0] <= _TUG_OF_WAR_WINDOW
            )
            if not repeated:
                return None

        self._reverts.clear()
        pause = min(previous.delay * 2, _TUG_OF_WAR_MAX_PAUSE) if previous else _TUG_OF_WAR_PAUSE
        message = (
            f"A jatek vagy egy masik program mindig visszaallitja a kijelzot {mode.frequency} Hz-re "
            f"(a kert {key[1]} Hz helyett). {pause / 60:.0f} perc szunet, hogy ne villogjon a kep."
        )
        self._truce[key] = _Hold(message, now + pause, pause)
        logger.warning("%s (%s)", message, monitor.friendly_name)
        return message

    # -- a monitor kivalasztasa ----------------------------------------------

    def _resolve_monitor(self, config: Config) -> Monitor | None:
        """Feloldja a configban megadott monitort, ebredes utan is.

        Nev szerinti kivalasztasnal megjegyezzuk, melyik eszkoz felelt meg a
        nevnek. A Windows ugyanis egy ebredes vagy ujracsatlakozas utan
        atmenetileg -- neha veglegesen, amig a monitor INF-je be nem tolt --
        ``Generic PnP Monitor``-kent jelenti a kijelzot; ilyenkor a nev nem
        talal, es a program hasznalhatatlanna valna. Ha a korabban azonositott
        eszkoz meg csatlakozik, tovabb hasznaljuk.
        """
        selector = config.monitor if isinstance(config.monitor, str) else None
        monitor = resolve_monitor(config.monitor)

        if monitor is not None:
            if selector is not None:
                if self._pinned_fallback:
                    logger.warning(
                        "A(z) %r monitor ujra a nevevel azonosithato (%s).",
                        selector,
                        monitor.friendly_name,
                    )
                self._pinned = (selector, monitor.device_name)
            self._pinned_fallback = False
            return monitor

        if selector is None or self._pinned is None or self._pinned[0] != selector:
            self._pinned_fallback = False
            return None

        fallback = resolve_monitor(self._pinned[1])
        if fallback is None:
            self._pinned_fallback = False
            return None

        if not self._pinned_fallback:
            self._pinned_fallback = True
            logger.warning(
                "A(z) %r nev most nem talal (a Windows %r nevet jelent), ezert a "
                "korabban hozza azonositott %s eszkozt hasznalom tovabb. Ha ez nem "
                "a kivant kijelzo, ird at a 'monitor' beallitast eszkoznevre.",
                selector,
                fallback.friendly_name,
                fallback.device_name,
            )
        return fallback

    def _check_monitor_identity(self, monitor: Monitor, config: Config) -> None:
        """Figyelmeztet, ha a kivalasztott sorszam mas fizikai kijelzore mutat."""
        identity = (monitor.device_name, monitor.friendly_name)
        previous = self._monitor_identity
        self._monitor_identity = identity
        if previous is None or previous == identity:
            return

        # A regi kijelzore vonatkozo dontesek ervenyuket vesztik.
        self._rejected.clear()
        self._rate_cache.clear()
        if previous[0] == identity[0]:
            # Ugyanaz az eszkoz, mas nevvel: a Windows ebredes vagy
            # driver-betoltes kozben elobb 'Generic PnP Monitor'-t jelent,
            # majd a valodi nevet. Ez nem hiba, es nem is figyelmeztetes --
            # kulonben minden ebredes ket sort irna a naploba.
            logger.info("A(z) %s monitor neve megvaltozott: %s -> %s", identity[0], previous[1], identity[1])
            return

        # Mas eszkoz: a sorszam mashova mutat, mint az elozo korben.
        logger.warning(
            "A kivalasztott monitor megvaltozott: %s -> %s. "
            "Valoszinuleg kijelzot csatlakoztattal vagy huztal ki, vagy atirtad a "
            "'monitor' beallitast (jelenleg: %r). Rogzitett kivalasztashoz add meg a "
            "monitor nevet szovegkent.",
            previous[1],
            monitor.friendly_name,
            config.monitor,
        )
        # Amit az elozo monitoron allitottunk at, azt ott vissza is kell adni:
        # innentol mar nem figyeljuk, tehat orokre a jatek frekvenciajan maradna.
        if config.restore_on_exit:
            self._restore_touched("Masik monitor lett kivalasztva")
        self._touched_device = None
        self._pre_game_rate = None
        self._idle_rate = None
        self._stuck_rate = None

    def _invalidate_if_changed(self, width: int, height: int) -> None:
        """Config- vagy felbontasvaltas utan ujraertekeljuk a "nem tamogatott" dontest."""
        previous = self._fingerprint
        self._fingerprint = (self._watcher.generation, width, height)
        if previous == self._fingerprint:
            return
        self._rejected.clear()
        if previous is None or previous[0] != self._fingerprint[0]:
            # A szunetet csak a config modositasa oldja fel: a felbontast maga a
            # visszaallitgato jatek is valtogathatja.
            self._truce.clear()
            self._reverts.clear()

    # -- hibak ---------------------------------------------------------------

    def _handle_failure(
        self, config: Config | None, message: str, *, unexpected: BaseException | None = None
    ) -> float:
        self._consecutive_failures += 1
        self._log_failure(message, unexpected)

        state = self.state
        self._publish(
            SwitcherState(
                refresh_rate=state.refresh_rate if state else 0,
                game=state.game if state else None,
                monitor=state.monitor if state else None,
                error=message,
            )
        )
        base = config.check_interval if config else _NO_CONFIG_INTERVAL
        if self._consecutive_failures < _BACKOFF_AFTER_FAILURES:
            return base
        # Exponencialis ritkitas, hogy egy tartos hiba ne terhelje a rendszert.
        # A felso hatar nem ervenyes, ha a felhasznalo eleve ritkabban ellenoriz.
        factor = 2 ** min(self._consecutive_failures - _BACKOFF_AFTER_FAILURES, 6)
        return max(base, min(base * factor, _MAX_BACKOFF_SECONDS))

    def _log_failure(self, message: str, unexpected: BaseException | None) -> None:
        """Minden *kulonbozo* hibat naploz, de az azonosakat csak egyszer.

        Ket hiba valtakozhat is (pl. eloszor nincs monitor, aztan a driver
        hibazik); ha csak az elsot irnank ki, a masodik okarol nem maradna nyom.
        """
        count = self._reported_failures.get(message, 0)
        if count == 0 and len(self._reported_failures) >= _MAX_REPORTED_FAILURES:
            return
        self._reported_failures[message] = count + 1
        if count == 0:
            if unexpected is not None:
                logger.error("Varatlan hiba a figyelociklusban: %s", message, exc_info=unexpected)
            else:
                logger.error("%s", message)
        elif count == _BACKOFF_AFTER_FAILURES - 1:
            logger.error("%s (a tovabbi azonos hibak elnyomva)", message)

    # -- visszaallitas ---------------------------------------------------------

    def _restore_on_exit(self) -> None:
        """Kilepeskor visszaallitja az alapertelmezett frekvenciat."""
        config = self._watcher.current
        if config is not None and config.restore_on_exit:
            self._restore_touched("Kilepes")

    def _restore_touched(self, reason: str) -> None:
        """Visszaallitja azt a kijelzot, amelyiken valtoztattunk.

        Kezi modban (``enforce_default: false``) csak addig van mit
        visszaallitani, amig a jatek elotti erteket nem adtuk vissza: utana ami
        a kijelzon van, azt mar a felhasznalo allitotta be.
        """
        device_name, config = self._touched_device, self._applied_config
        if device_name is None or config is None:
            return
        wanted = config.default_refresh_rate if config.enforce_default else self._pre_game_rate
        if wanted is None:
            return
        try:
            if resolve_monitor(device_name) is None:
                logger.info("%s: a(z) %s mar nincs csatlakoztatva.", reason, device_name)
                return
            mode = current_mode(device_name)
            target = nearest_rate(wanted, self._rate_cache.get(device_name, mode))
            if target in (None, mode.frequency) or self._is_at((device_name, wanted), mode.frequency):
                return
            logger.warning("%s -> visszaallas %d Hz-re (%s)", reason, target, device_name)
            set_refresh_rate(device_name, target)
        except Exception:
            logger.exception("Nem sikerult visszaallitani a(z) %s frekvenciajat.", device_name)
