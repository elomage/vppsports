# gnss — UM982 GNSS reģistrētāja firmware (Raspberry Pi Pico)

Pico firmware, kas ieraksta UM982 bināro plūsmu microSD kartē (vai pārsūta to uz USB) un piefiksē SYNC pogas spiedienus.
Ierakstu apstrāde datorā (BIN → CSV/RINEX/PPK, braucieni, XDK sinhronizācija, fūzija) ir [`../positioning`](../positioning/README.md).

Pārnests no atsevišķā `multi_gps` repozitorija (pēdējais commits `6452322`, 2026-10-29).

## Programmas

| mērķis | fails | lietojums |
|---|---|---|
| `um982_sd_logger` | `src/um982_sd_logger.cpp` | **galvenais**: UM982 → `LOGS/LOGnnnnn.BIN` + SYNC poga → `LOGS/SYNCnnnnn.CSV` |
| `um982_usb_bridge` | `src/um982_usb_bridge.cpp` | UM982 → USB (neapstrādāti baiti), ierakstam ar `positioning/scripts/capture/capture_um982_usb.py`; komandas no PC → UM982 |
| `sd_write_test` | `tests/sd_write_test.cpp` | minimāls SD rakstīšanas/nolasīšanas tests (LED: deg = OK, ātri mirgo = kļūda) |
| `sd_stress_test` | `tests/sd_stress_test.cpp` | SD rakstīšanas ātruma tests (32 KiB bloki) |
| `sd_debug_text_logger` | `tests/sd_debug_text_logger.cpp` | SD diagnostika ar detalizētu USB izvadi |

## Pieslēgums

| Pico | uz | piezīme |
|---|---|---|
| GP0 (UART0 TX) | UM982 RXD | tikai komandām no PC |
| GP1 (UART0 RX) | UM982 TXD | 921600 8N1 |
| GND | UM982 GND | |
| GP16 / GP17 / GP18 / GP19 | SD MISO / CS / SCK / MOSI | SPI0, 12 MHz (`config/hw_config.c`) |
| GP14 (kāja 19) | poga → GND (kāja 18) | SYNC, iekšējais pull-up, 20 ms debounce |
| GP15 (kāja 20) | 330 Ω → sarkana LED → GND | SD kļūda |

LED: deg = fails atvērts, ieraksts gatavs; nodziest uz 150 ms = SYNC spiediens pierakstīts; ātri mirgo (pa 5) + sarkanā LED = SD problēma.

SD kļūda (karte nav, nepiemontējas vai ieraksta laikā pazūd kontakts) logeri neaptur: tas mēģina vēlreiz ik ~1 s,
un, kad karte atkal strādā, turpina **nākamajā** `LOGnnnnn.BIN` + `SYNCnnnnn.CSV` pārī (tur `rx_bytes` sākas no 0).
Iepriekšējā failā paliek dati līdz pēdējam `f_sync` (≤1 s pirms kļūdas); baiti un SYNC spiedieni, kas nebija paspēti
ierakstīt, tiek izmesti (USB izvadē `[WARNING] Dropped ... SYNC press(es)`). Pārstartēt nevajag.
Vienīgais izņēmums ir pilna karte: tad sarkanā LED deg, borta LED mirgo vienmērīgi un ieraksts apstājas.
Viens brauciens tādēļ var būt sadalīts vairākos LOG failos.
**Secība:** vispirms ieslēdz Pico, gaidi, kamēr LED deg, tikai tad ieslēdz GNSS moduli.

SYNC fails: `SYNC,<time_us>,<seq>,<rx_bytes>`. `time_us` ir Pico pulkstenis kopš palaišanas, `rx_bytes` ir baitu nobīde
`LOGnnnnn.BIN` failā. To lasa `positioning/scripts/sync_button.py`.

## UM982 konfigurācija

Komentārā `src/um982_sd_logger.cpp` ir ieteiktā `COM2` konfigurācija (`CONFIG COM2 921600 8 N 1`, `SAVECONFIG`).
Esošajos ierakstos (LOG00005…) ir ziņojumi ar ID 138/139, 2118, 240, 2119, 242, 972 un efemerīdas.

## Kompilēšana

Vajag Pico SDK (pārbaudīts ar 2.0.0), `arm-none-eabi-gcc` un CMake. SDK ceļu norāda ar `-DPICO_SDK_PATH=...` vai
vides mainīgo `PICO_SDK_PATH`; ja neviens nav derīgs, tiek ņemts `C:/pico/pico-sdk-2.0.0`.

```powershell
git submodule update --init src/gnss/lib/no-OS-FatFS-SD-SDIO-SPI-RPi-Pico
cmake -S src/gnss -B src/gnss/build -G "MinGW Makefiles" -DPICO_BOARD=pico2_w
cmake --build src/gnss/build --target um982_sd_logger
```

`PICO_BOARD`: `pico` (noklusējums), `pico_w`, `pico2`, `pico2_w`. SDK 2.0.0 nav `pico2_w` plates, tāpēc tad tiek
izmantots `config/boards/pico2_w.h`. UF2 faili ir `build/` saknē (`.elf` — `build/out/`); UF2 uzkopē uz Pico, kas pieslēgts ar BOOTSEL.

Ja `C:/pico/pioasm-install` un `C:/pico/picotool-2.0.0` eksistē, tiek izmantoti gatavie `pioasm`/`picotool`; citādi SDK
tos kompilē pats, un tam vajag arī datora C/C++ kompilatoru.

FatFS bibliotēka ir git submodule, piesprausta pie `d5e4534` (v3.6.2-16) — tā pati versija, ar ko firmware pārbaudīts
(`src/mote` izmanto citu versiju).
