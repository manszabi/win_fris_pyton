# Átnézés – 2026. december 31.

- **Branch:** `claude/atnezes-2026-12-31` (a `main` ebc1930 állapotából). PR nincs, semmi nincs beolvasztva.
- **Verzió:** 2.1 → 2.2
- **Röviden:** a játékfelismerés és a frekvenciaváltás alapesetben jól működött. A legtöbb hiba a program körül volt: a Windows három nap után csendben leállította, a leállításkor nem állt vissza a frekvencia, az eltűnt tálcaikon nem jött vissza. A lenti hibákat előidéztem a régi kódon, javítottam, és teszt is került hozzájuk.

> **Teendő a frissítés után: futtasd újra a `telepites.bat`-ot.** A 72 órás korlát a már létrehozott ütemezett feladatban van, ezért csak az újratelepítés szünteti meg.

A változtatásokat így tudod egyben megnézni:
`https://github.com/manszabi/win_fris_pyton/compare/main...claude/atnezes-2026-12-31`

---

## 1. Javított hibák

### Automatikus indulás és leállítás

| # | Mi volt a baj | Mikor jön elő | Javítás |
|---|---|---|---|
| 1 | **A Windows 72 óra után leállította a programot** | Ha a gép három napnál tovább megy kijelentkezés nélkül. Ez az ütemezett feladatok alapértelmezett korlátja. | A feladat korlát nélkül készül. |
| 2 | Laptopon el sem indult akkumulátorról, és a töltő kihúzásakor leállt | Szintén a feladat alapbeállítása miatt. | Mindkét feltétel kikapcsolva. |
| 3 | **Leállításkor nem állt vissza a frekvencia**, és más program `tray.py` nevű folyamata is leállt | `stop`, `remove` és újratelepítés: a program erővel állította le magát. | A futó példány jelzést kap, visszaállítja a frekvenciát, és magától lép ki. Erővel csak a sajátját állítja le, ha nem válaszol. |
| 4 | Kijelentkezéskor a Windows erővel lőtte le | A program nemmel válaszolt a Windows leállási kérdésére. | Szabályosan kilép, és visszaállítja a frekvenciát. |
| 5 | „Elindult" üzenet, pedig a program azonnal kilépett | Telepítéskor, ha például hibás a csomagtelepítés. | Megnézi, hogy tényleg fut-e. |
| 6 | Rendszergazdaként futó példány mellé elindult egy második; a leállítása hamis sikert jelzett | Vegyes jogokkal indítva. | Felismeri a másik példányt, és megmondja, ha nincs joga leállítani. |
| 7 | Az `.exe`-vel nem lehetett bekapcsolni az automatikus indulást | Az `.exe` minden parancsot figyelmen kívül hagyott. | `RefreshSwitcher.exe install` és `remove`. |

### Tálcaikon

| # | Mi volt a baj | Mikor jön elő | Javítás |
|---|---|---|---|
| 8 | **Az ikon meg sem jelent, a program pedig nem tudott róla** | Bejelentkezéskor, ha a tálca még nem állt készen. A használt könyvtár a Windows elutasítását eldobja. | Percenként ellenőrzi, hogy kint van-e az ikon, és szükség esetén újra kiteszi. |
| 9 | Ha egyszer nem sikerült visszatenni, soha többé nem jött vissza | A Windows Intéző újraindulása után. | Újrapróbálja. |
| 10 | Két szál egyszerre módosította az ikont | Kijelzőváltás pillanatában. | Mindig csak egy szál nyúl hozzá. |
| 11 | „Beállítások szerkesztése" nem csinált semmit | Ha a `.json` fájlokhoz nincs program társítva. | Ilyenkor a Jegyzettömb nyílik meg. |

### Frekvenciaváltás

| # | Mi volt a baj | Mikor jön elő | Javítás |
|---|---|---|---|
| 12 | **Folyamatos villogás** (mérve: két másodperc alatt 101 váltás) | Ha a játék mindig visszaállítja a saját frekvenciáját. | Egy percen belül öt visszaállítás után 5 perc szünet, utána egyre ritkább próba, legfeljebb óránként. |
| 13 | Minden körben újraváltott és naplózott | 60 Hz kérésénél, ha a monitor 59-et jelent vissza (59,94 Hz). | Az 1 Hz-en belüli eltérés ugyanannak számít. |
| 14 | „Nem támogatott", pedig a monitor tudja | Ha 240-et írsz be, a Windows pedig 239-et mutat. | A szomszédos értéket is elfogadja. |
| 15 | Átmeneti elutasítás után többé nem próbálta | Ébredéskor vagy illesztőprogram-frissítéskor. | Ritkulva újrapróbálja (30 mp-től 15 percig). |
| 16 | A kézzel beállított frekvencia helyett az alapértelmezett jött vissza | `enforce_default: false` mellett, játék után kilépve, vagy ha a játék közben váltott. | A játék előtti értéket jegyzi meg, és arra áll vissza. |
| 17 | A korábbi monitor a játék frekvenciáján maradt | Ha játék közben másik monitort választasz a beállításokban. | Azt is visszaállítja. |
| 18 | Álló monitornál a váltás kérése hiányos volt | Ha a kijelzőt 90 fokkal elforgattad: a program az elforgatást nem adta át a Windowsnak. | Azt is átadja. |

### Játékfelismerés, beállítások, napló

| # | Mi volt a baj | Mikor jön elő | Javítás |
|---|---|---|---|
| 19 | Egy játékot nem ismert fel | Ha a Windows egy korábbi folyamat számát osztotta ki neki újra. | A nevet és az indulási időt is nézi. |
| 20 | Egyetlen olvashatatlan folyamat miatt az egész kör kimaradt | Némelyik védett folyamatnál. | Csak az az egy marad ki. |
| 21 | **A figyelés végleg leállt**, az ikon viszont kint maradt | Elrontott `config.json` néhány fajtájánál (több száz jegyű szám, nagyon mély beágyazás). | Hibaüzenetet ad, és a legutóbbi jó beállítással megy tovább. |
| 22 | Csendben az utolsó sor érvényesült | Ha egy játék kétszer szerepel, eltérő frekvenciával. | Szól, és megmondja, melyik névről van szó. |
| 23 | Sosem jött meg az ígért figyelmeztetés | Kijelző kihúzásakor, ha emiatt elcsúszott a sorszámozás. | Most megjön. |
| 24 | A napló csendben elveszett, `config.json` sem készült | Ha a program mappája nem írható. | Mindkettő a `%LOCALAPPDATA%\RefreshSwitcher` mappába kerül. |
| 25 | Hibák maradtak ki a naplóból, mások percenként teljes hibakiírással ismétlődtek | Egymás utáni, különböző hibáknál, illetve tartós hibánál; naplóváltáskor is. | A különböző hibák mind bekerülnek, az ismétlődő csak egyszer részletesen. |

### Telepítő fájlok

| # | Mi volt a baj | Mikor jön elő | Javítás |
|---|---|---|---|
| 26 | **„Ellenőrizd az internetkapcsolatot"**, minden futtatáskor | Ha az első telepítés félbeszakadt, vagy a Pythont frissítetted. Csak a `.venv` kézi törlése segített. | Felismeri, és újraépíti. |
| 27 | Az `eltavolitas.bat` nem távolított el semmit | Ugyanilyen hibás `.venv` mellett. | Ilyenkor is törli a feladatot, és megmondja, ha a program még fut. |
| 28 | „KÉSZ" egy összeomlás után | A `.bat` fájlok a negatív hibakódot sikernek vették. | Minden nem nulla kód hiba. |
| 29 | Zárolt fájlok miatt elakadó frissítés | `telepites.bat frissit`, futó program mellett. | Előbb szabályosan leállítja a programot. |
| 30 | Az elgépelt paramétert csendben kihagyta | Például `telepites.bat firssit`. | Kiírja, miket lehet megadni. |
| 31 | A `build.bat` tiszta gépen hibára futott | Hiányzott belőle a tesztek telepítése. | Mindent telepít, rögzített változattal. |

---

## 2. Viselkedésváltozások – ezekre figyelj

- **A `stop` parancs, az eltávolítás és a kijelentkezés is visszaállítja a frekvenciát**, eddig csak a menü *Kilépés* pontja tette.
- A borostyán ikon új okot is jelenthet: a játék ragaszkodik a saját frekvenciájához, ezért a program szünetet tart. A tooltip megírja. Ilyenkor a játékban is ugyanazt a Hz-et érdemes beállítani.
- A `config.json`-ban a kétszer, eltérő értékkel szereplő játék mostantól hiba, nem csendes felülírás. A te fájlodban nincs ilyen.
- Rendszergazdai jog nem kell a telepítéshez. A rendszergazdaként futó játékokat enélkül is felismeri, ezért a `telepites.bat admin` általában fölösleges.
- Ha a régi telepítés rendszergazdaként készült, az új `telepites.bat`-ot egyszer rendszergazdaként kell futtatni.

## 3. Modernizálás, rendbetétel

- A futó folyamatok listája egyetlen Windows-hívásból jön, a folyamatok megnyitása nélkül.
- GitHub Actions: `checkout@v7`, `setup-python@v7`, `upload-artifact@v7`, csak olvasási joggal. A típusellenőrzés Windowsra és Linuxra is fut. Felkerült a Python 3.15.
- Két új automatikus próba valódi Windowson: a teljes telepítés–frissítés–eltávolítás, és az elkészült `.exe` indítása, leállítása.
- A README a mostani működést írja le.

## 4. Amit nem változtattam meg, de érdemes eldöntened

1. **A monitor neve.** Ébredés után a Windows átmenetileg `Generic PnP Monitor`-nak nevezi a kijelzőt. A program ezt áthidalja, de a gyári azonosítóból kiolvasott név megbízhatóbb lenne.
2. **Az `.exe` parancsainak eredménye** nem látszik a parancssorban, csak a naplóban, mert az `.exe`-nek nincs konzolja.
3. **Az `install` nem viszi tovább a `-c` kapcsolót:** ha más helyen lévő beállításfájllal telepítesz, a feladat az alapértelmezett helyet használja.
4. **Ha a megadott monitornév több kijelzőre is illik**, a program az elsőt választja, figyelmeztetés nélkül.
5. **Az idézőjelbe tett sorszám** (`"monitor": "1"`) névrészletnek számít, nem sorszámnak.
6. **A fejlesztői csomagok listája két helyen van** (`pyproject.toml` és `requirements-dev.txt`), kézzel kell egyformán tartani.

---

## 5. Ellenőrzés

| Mit | Eredmény |
|---|---|
| Teljes tesztkészlet, ruff, szigorú mypy | hibátlan |
| GitHub CI, valódi Windows és Linux, Python 3.11–3.15 | mind a 10 kombináció sikeres (`07ec2c8`) |
| `telepites.bat` → `telepites.bat frissit` futó program mellett → `eltavolitas.bat` | valódi Windowson rendben, utána sem program, sem feladat nem maradt |
| Telepítés rendszergazdai jog nélkül | valódi Windowson, ideiglenes sima felhasználóval kipróbálva |
| Az elkészült `.exe` | valódi Windowson elindul, és a `stop` parancsra szabályosan kilép |
| Szándékosan visszarontott kód | 29 próbából 28-at elkap legalább egy teszt; a kimaradót a kódban egy második feltétel is védi |

**Amit nem tudtam kipróbálni:** valódi monitoron a frekvenciaváltást (az elforgatottat sem), valódi játékot, az alvás utáni ébredést és a több napos futást. A CI gépén nincs igazi kijelző, ezért a váltás logikáját hamis kijelzővel ellenőrzik a tesztek.
