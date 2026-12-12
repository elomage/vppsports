#include <stdio.h>
#include <string.h>
#include <stdint.h>

#include "pico/stdlib.h"
#include "pico/stdio_usb.h"
#ifdef CYW43_WL_GPIO_LED_PIN
#include "pico/cyw43_arch.h"
#endif
#include "hardware/gpio.h"
#include "hardware/irq.h"
#include "hardware/sync.h"
#include "hardware/uart.h"

#include "ff.h"
#include "f_util.h"
#include "hw_config.h"
#include "sd_card.h"

// ======================================================
// UM982 -> Raspberry Pi Pico microSD binary logger
//
// Wiring:
//   Pico GP0  -> UM982 RXD   optional, only needed for passthrough commands
//   Pico GP1  <- UM982 TXD
//   Pico GND  -> UM982 GND
//
// Recommended UM982 saved config:
//   UNLOG COM2
//   RANGECMPB COM2 0.05
//   GPSEPHB COM2 ONCHANGED
//   GLOEPHB COM2 ONCHANGED
//   BDSEPHB COM2 ONCHANGED
//   GALEPHB COM2 ONCHANGED
//   BESTNAVXYZB COM2 0.5
//   CONFIG COM2 921600 8 N 1
//   SAVECONFIG
//
// SYNC button (for aligning with Bosch XDK110 recordings):
//   Pico GP14 (pin 19) -> button -> GND (pin 18), internal pull-up.
//   Each press (falling edge, debounced 20 ms) is timestamped in the GPIO IRQ
//   and written by the main loop to LOGS/SYNCnnnnn.CSV (same number as LOGnnnnn.BIN):
//       SYNC,<time_us>,<seq>,<rx_bytes>
//   time_us  = time_us_64() at the edge (monotonic, since boot)
//   rx_bytes = UART bytes received so far = byte offset in LOGnnnnn.BIN
//   The LED goes OFF for 150 ms on every press as visual feedback.
//   SD problem (no card / mount or write failure): red LED on GP15 (pin 20) ON + onboard LED blinks fast
//   (bursts of 5). The logger keeps retrying; once the card works again it continues in the NEXT
//   LOGnnnnn.BIN + SYNCnnnnn.CSV pair (rx_bytes restarts at 0 there). No reboot needed.
//   Card full: red LED ON + steady fast blink, logging stops for good.
//   The raw UM982 binary stream is NOT modified.
//
// Important:
//   Turn Pico/logger on first.
//   Wait until LED is ON.
//   Then power the GNSS module.
// ======================================================

#define UART_ID  uart0
#define UART_IRQ UART0_IRQ

static constexpr uint UART_TX_PIN = 0;
static constexpr uint UART_RX_PIN = 1;
static constexpr int  UART_BAUD   = 921600;

static constexpr uint32_t STATUS_INTERVAL_MS = 5000;
static constexpr uint32_t SYNC_INTERVAL_MS   = 1000;

// 128 KiB ring buffer.
// At 921600 baud, real data rate is roughly 92 kB/s,
// so this gives a little over 1 second of buffering.
static constexpr size_t RING_SIZE = 131072;
static_assert((RING_SIZE & (RING_SIZE - 1)) == 0, "RING_SIZE must be power of 2");

static constexpr size_t WRITE_CHUNK_SIZE = 4096;

alignas(4) static uint8_t g_ring[RING_SIZE];
alignas(4) static uint8_t g_write_chunk[WRITE_CHUNK_SIZE];

static volatile uint32_t g_ring_head = 0;
static volatile uint32_t g_ring_tail = 0;

static volatile uint64_t g_total_rx_bytes = 0;
static volatile uint64_t g_dropped_rx_bytes = 0;

static FIL  g_log_file;
static bool g_log_file_open = false;
static char g_log_path[64] = {0};

static uint64_t g_total_file_bytes = 0;
static unsigned g_log_index = 0;

// Set when f_write accepted fewer bytes than asked with FR_OK: the card is full.
// Re-mounting would not help, so this is the one SD error that stops logging for good.
static bool g_disk_full = false;

static sd_card_t *g_sd = NULL;

// --------------------------
// SYNC button
// --------------------------
static constexpr uint     SYNC_BTN_PIN      = 14;
static constexpr uint32_t SYNC_DEBOUNCE_US  = 20000;
static constexpr uint32_t SYNC_LED_OFF_US   = 150000;
static constexpr size_t   SYNC_QUEUE_SIZE   = 32; // power of 2
static_assert((SYNC_QUEUE_SIZE & (SYNC_QUEUE_SIZE - 1)) == 0, "SYNC_QUEUE_SIZE must be power of 2");

struct SyncEvent {
    uint64_t time_us;
    uint64_t rx_bytes;
    uint32_t seq;
};

static SyncEvent g_sync_queue[SYNC_QUEUE_SIZE];
static volatile uint32_t g_sync_head = 0; // written by IRQ
static volatile uint32_t g_sync_tail = 0; // written by main loop
static volatile uint32_t g_sync_count = 0;
static volatile uint64_t g_btn_last_edge_us = 0;

static FIL  g_sync_file;
static bool g_sync_file_open = false;
static char g_sync_path[64] = {0};

// --------------------------
// LED helper
// --------------------------
static void led_init_safe() {
#ifdef CYW43_WL_GPIO_LED_PIN
    // Pico W / Pico 2 W: LED is wired to the CYW43 chip, not to an RP GPIO.
    if (cyw43_arch_init() == 0) {
        cyw43_arch_gpio_put(CYW43_WL_GPIO_LED_PIN, 0);
    }
#elif defined(PICO_DEFAULT_LED_PIN)
    gpio_init(PICO_DEFAULT_LED_PIN);
    gpio_set_dir(PICO_DEFAULT_LED_PIN, GPIO_OUT);
    gpio_put(PICO_DEFAULT_LED_PIN, 0);
#endif
}

static void led_set(bool on) {
#ifdef CYW43_WL_GPIO_LED_PIN
    cyw43_arch_gpio_put(CYW43_WL_GPIO_LED_PIN, on ? 1 : 0);
#elif defined(PICO_DEFAULT_LED_PIN)
    gpio_put(PICO_DEFAULT_LED_PIN, on ? 1 : 0);
#else
    (void)on;
#endif
}

// --------------------------
// Ring buffer helpers
// --------------------------
static size_t ring_used_nolock(uint32_t head, uint32_t tail) {
    if (head >= tail) {
        return head - tail;
    }
    return RING_SIZE - tail + head;
}

static void snapshot_counters(uint64_t &total_rx, uint64_t &dropped_rx, size_t &used) {
    uint32_t head, tail;

    uint32_t irq_state = save_and_disable_interrupts();
    total_rx   = g_total_rx_bytes;
    dropped_rx = g_dropped_rx_bytes;
    head       = g_ring_head;
    tail       = g_ring_tail;
    restore_interrupts(irq_state);

    used = ring_used_nolock(head, tail);
}

// Copy bytes out of ring buffer into dst.
// Interrupts are disabled during copy so ISR cannot modify head/tail.
// WRITE_CHUNK_SIZE is small enough that this should be safe at 921600 baud.
static size_t pop_from_ring(uint8_t *dst, size_t max_len) {
    uint32_t irq_state = save_and_disable_interrupts();

    uint32_t head = g_ring_head;
    uint32_t tail = g_ring_tail;
    size_t available = ring_used_nolock(head, tail);

    if (available == 0) {
        restore_interrupts(irq_state);
        return 0;
    }

    size_t n = (available > max_len) ? max_len : available;
    size_t first = n;

    if (tail + n > RING_SIZE) {
        first = RING_SIZE - tail;
    }

    memcpy(dst, &g_ring[tail], first);

    if (n > first) {
        memcpy(dst + first, &g_ring[0], n - first);
    }

    g_ring_tail = (tail + (uint32_t)n) & (RING_SIZE - 1);

    restore_interrupts(irq_state);
    return n;
}

// --------------------------
// UART RX interrupt
// --------------------------
static void on_uart_rx() {
    while (uart_is_readable(UART_ID)) {
        uint8_t c = uart_getc(UART_ID);

        uint32_t head = g_ring_head;
        uint32_t next_head = (head + 1) & (RING_SIZE - 1);

        if (next_head == g_ring_tail) {
            // Buffer full. Byte is lost.
            g_dropped_rx_bytes++;
        } else {
            g_ring[head] = c;
            g_ring_head = next_head;
            g_total_rx_bytes++;
        }
    }
}

// --------------------------
// SYNC button IRQ (timestamp only, no SD access here)
// --------------------------
static void on_sync_button(uint gpio, uint32_t events) {
    if (gpio != SYNC_BTN_PIN) {
        return;
    }

    uint64_t now = time_us_64();
    uint64_t prev_edge = g_btn_last_edge_us;
    g_btn_last_edge_us = now; // every edge (incl. bounce) restarts the debounce window

    if (!(events & GPIO_IRQ_EDGE_FALL)) {
        return;
    }

    // Accept only if the line was stable (released) for >= debounce time.
    if ((now - prev_edge) < SYNC_DEBOUNCE_US) {
        return;
    }

    uint32_t head = g_sync_head;
    uint32_t next = (head + 1) & (SYNC_QUEUE_SIZE - 1);
    if (next == g_sync_tail) {
        return; // queue full, drop
    }

    g_sync_count++;
    g_sync_queue[head].time_us  = now;
    g_sync_queue[head].rx_bytes = g_total_rx_bytes;
    g_sync_queue[head].seq      = g_sync_count;
    g_sync_head = next;
}

static void init_sync_button() {
    gpio_init(SYNC_BTN_PIN);
    gpio_set_dir(SYNC_BTN_PIN, GPIO_IN);
    gpio_pull_up(SYNC_BTN_PIN);
    g_btn_last_edge_us = time_us_64();
    gpio_set_irq_enabled_with_callback(SYNC_BTN_PIN,
                                       GPIO_IRQ_EDGE_FALL | GPIO_IRQ_EDGE_RISE,
                                       true, &on_sync_button);
}

static void init_uart_immediately() {
    uart_init(UART_ID, UART_BAUD);

    gpio_set_function(UART_TX_PIN, GPIO_FUNC_UART);
    gpio_set_function(UART_RX_PIN, GPIO_FUNC_UART);

    // UART idle is HIGH. This helps avoid garbage bytes while GNSS TX is unpowered/floating.
    gpio_pull_up(UART_RX_PIN);

    uart_set_hw_flow(UART_ID, false, false);
    uart_set_format(UART_ID, 8, 1, UART_PARITY_NONE);
    uart_set_fifo_enabled(UART_ID, true);

    // Clear any stale bytes already in FIFO.
    while (uart_is_readable(UART_ID)) {
        (void)uart_getc(UART_ID);
    }

    irq_set_exclusive_handler(UART_IRQ, on_uart_rx);
    irq_set_enabled(UART_IRQ, true);
    uart_set_irq_enables(UART_ID, true, false); // RX interrupt only
}

// --------------------------
// Optional USB wait AFTER UART is already running
// Not used by default.
// --------------------------
static void optional_wait_for_usb(uint32_t max_ms) {
    absolute_time_t deadline = make_timeout_time_ms(max_ms);

    while (!stdio_usb_connected() &&
           absolute_time_diff_us(get_absolute_time(), deadline) > 0) {
        sleep_ms(50);
    }
}

// --------------------------
// SD / FatFs helpers
// --------------------------
static bool mount_sd_card(sd_card_t **out_sd) {
    if (!sd_init_driver()) {
        printf("ERROR: sd_init_driver() failed.\n");
        return false;
    }

    sd_card_t *sd = sd_get_by_num(0);
    if (!sd) {
        printf("ERROR: No SD card interface configured.\n");
        return false;
    }

    g_sd = sd;
    const char *drive = sd_get_drive_prefix(sd);

    // Force the full SPI card init on every attempt. After a write failure the driver may
    // still think the card is initialized, and would then skip the init the card now needs
    // (e.g. it was reseated or lost power for a moment).
    sd->state.m_Status |= STA_NOINIT;

    FRESULT fr = f_mount(&sd->state.fatfs, drive, 1);

    if (fr != FR_OK) {
        printf("ERROR: f_mount(%s) failed: %s (%d)\n", drive, FRESULT_str(fr), fr);
        printf("Tip: format the card on a PC and use a normal single-partition SDHC/SDXC card.\n");
        return false;
    }

    sd->state.mounted = true;
    *out_sd = sd;
    return true;
}

static bool ensure_logs_dir(const char *drive_prefix) {
    char path[32];

    int n = snprintf(path, sizeof(path), "%s/LOGS", drive_prefix);
    if (n <= 0 || n >= (int)sizeof(path)) {
        printf("ERROR: LOGS path too long.\n");
        return false;
    }

    FRESULT fr = f_mkdir(path);
    if (fr != FR_OK && fr != FR_EXIST) {
        printf("ERROR: f_mkdir(%s) failed: %s (%d)\n", path, FRESULT_str(fr), fr);
        return false;
    }

    return true;
}

static bool open_next_log_file(const char *drive_prefix) {
    if (!ensure_logs_dir(drive_prefix)) {
        return false;
    }

    FILINFO fno;

    for (unsigned i = 1; i <= 99999; ++i) {
        int n = snprintf(g_log_path, sizeof(g_log_path),
                         "%s/LOGS/LOG%05u.BIN", drive_prefix, i);

        if (n <= 0 || n >= (int)sizeof(g_log_path)) {
            printf("ERROR: Log path too long.\n");
            return false;
        }

        FRESULT fr = f_stat(g_log_path, &fno);

        if (fr == FR_NO_FILE) {
            fr = f_open(&g_log_file, g_log_path, FA_CREATE_NEW | FA_WRITE);

            if (fr != FR_OK) {
                printf("ERROR: f_open(%s) failed: %s (%d)\n",
                       g_log_path, FRESULT_str(fr), fr);
                return false;
            }

            g_log_file_open = true;
            g_total_file_bytes = 0;
            g_log_index = i;
            return true;
        }

        if (fr != FR_OK) {
            printf("ERROR: f_stat(%s) failed: %s (%d)\n",
                   g_log_path, FRESULT_str(fr), fr);
            return false;
        }
    }

    printf("ERROR: No free log file name available.\n");
    return false;
}

static bool write_bytes_to_file(const uint8_t *data, size_t len) {
    if (!g_log_file_open) {
        return false;
    }

    UINT bw = 0;
    FRESULT fr = f_write(&g_log_file, data, (UINT)len, &bw);

    if (fr != FR_OK || bw != len) {
        printf("ERROR: f_write failed: %s (%d), wrote %u of %u bytes\n",
               FRESULT_str(fr), fr, bw, (unsigned)len);
        if (fr == FR_OK) {
            printf("ERROR: SD card is full.\n");
            g_disk_full = true;
        }
        return false;
    }

    g_total_file_bytes += bw;
    return true;
}

static bool drain_ring_to_sd_once() {
    size_t n = pop_from_ring(g_write_chunk, sizeof(g_write_chunk));

    if (n == 0) {
        return true;
    }

    return write_bytes_to_file(g_write_chunk, n);
}

static bool drain_ring_to_sd_fully() {
    while (true) {
        size_t n = pop_from_ring(g_write_chunk, sizeof(g_write_chunk));

        if (n == 0) {
            return true;
        }

        if (!write_bytes_to_file(g_write_chunk, n)) {
            return false;
        }
    }
}

static bool sync_log_file() {
    if (!g_log_file_open) {
        return false;
    }

    FRESULT fr = f_sync(&g_log_file);

    if (fr != FR_OK) {
        printf("ERROR: f_sync failed: %s (%d)\n", FRESULT_str(fr), fr);
        return false;
    }

    return true;
}

// --------------------------
// SYNC file helpers
// --------------------------
static bool open_sync_file(const char *drive_prefix) {
    int n = snprintf(g_sync_path, sizeof(g_sync_path),
                     "%s/LOGS/SYNC%05u.CSV", drive_prefix, g_log_index);
    if (n <= 0 || n >= (int)sizeof(g_sync_path)) {
        printf("ERROR: Sync path too long.\n");
        return false;
    }

    FRESULT fr = f_open(&g_sync_file, g_sync_path, FA_CREATE_ALWAYS | FA_WRITE);
    if (fr != FR_OK) {
        printf("ERROR: f_open(%s) failed: %s (%d)\n", g_sync_path, FRESULT_str(fr), fr);
        return false;
    }
    g_sync_file_open = true;

    char line[96];
    int len = snprintf(line, sizeof(line), "# type,time_us,seq,rx_bytes\r\n# log=%s\r\n", g_log_path);
    UINT bw = 0;
    fr = f_write(&g_sync_file, line, (UINT)len, &bw);
    if (fr != FR_OK || bw != (UINT)len || f_sync(&g_sync_file) != FR_OK) {
        printf("ERROR: writing sync header failed.\n");
        return false;
    }
    return true;
}

// Writes queued SYNC events to SD and syncs immediately so a press is never lost.
// Returns number of events written, or -1 on error.
static int flush_sync_events() {
    int written = 0;

    while (g_sync_tail != g_sync_head) {
        SyncEvent ev = g_sync_queue[g_sync_tail];
        g_sync_tail = (g_sync_tail + 1) & (SYNC_QUEUE_SIZE - 1);

        char line[96];
        int len = snprintf(line, sizeof(line), "SYNC,%llu,%lu,%llu\r\n",
                           (unsigned long long)ev.time_us,
                           (unsigned long)ev.seq,
                           (unsigned long long)ev.rx_bytes);

        UINT bw = 0;
        FRESULT fr = f_write(&g_sync_file, line, (UINT)len, &bw);
        if (fr != FR_OK || bw != (UINT)len) {
            printf("ERROR: sync f_write failed: %s (%d)\n", FRESULT_str(fr), fr);
            return -1;
        }

        printf("[SYNC] #%lu t=%llu us rx_bytes=%llu\n",
               (unsigned long)ev.seq,
               (unsigned long long)ev.time_us,
               (unsigned long long)ev.rx_bytes);
        written++;
    }

    if (written > 0) {
        FRESULT fr = f_sync(&g_sync_file);
        if (fr != FR_OK) {
            printf("ERROR: sync f_sync failed: %s (%d)\n", FRESULT_str(fr), fr);
            return -1;
        }
    }
    return written;
}

// --------------------------
// SD error indication and recovery
// --------------------------
// SD problem indicator:
//   - external red LED on ERROR_LED_PIN is ON (set to -1 to disable it)
//   - onboard LED blinks fast: bursts of 5 while retrying, steady 150 ms when the card is full
// The Pico 2 W has no red LED of its own, so wire one: GP15 (pin 20) -> 330 ohm -> LED -> GND.
static constexpr int ERROR_LED_PIN = 15;

static void error_led_init() {
    if (ERROR_LED_PIN >= 0) {
        gpio_init(ERROR_LED_PIN);
        gpio_set_dir(ERROR_LED_PIN, GPIO_OUT);
        gpio_put(ERROR_LED_PIN, 0);
    }
}

static void error_led_set(bool on) {
    if (ERROR_LED_PIN >= 0) {
        gpio_put(ERROR_LED_PIN, on ? 1 : 0);
    }
}

// Only for a full card: nothing else can be done, so stop with a steady pattern.
static void fatal_blink_loop() {
    error_led_set(true);
    while (true) {
        led_set(true);
        sleep_ms(150);
        led_set(false);
        sleep_ms(150);
    }
}

// SD problem pattern while retrying: red LED ON, 5 fast onboard blinks (~1 s).
static void sd_retry_blinks() {
    error_led_set(true);
    for (int i = 0; i < 5; ++i) {
        led_set(true);
        sleep_ms(100);
        led_set(false);
        sleep_ms(100);
    }
}

// Throw away buffered UART bytes and queued SYNC presses, and restart the byte counter.
// The counter must stay equal to the byte offset in the current LOGnnnnn.BIN, because SYNC
// events store it as rx_bytes, so it can only restart together with a new, empty file.
// Presses still queued point into the previous counter, so they are dropped with it.
static void reset_stream_for_new_file() {
    uint32_t irq_state = save_and_disable_interrupts();
    g_ring_tail = g_ring_head;
    g_total_rx_bytes = 0;
    uint32_t dropped_presses = (g_sync_head - g_sync_tail) & (SYNC_QUEUE_SIZE - 1);
    g_sync_tail = g_sync_head;
    restore_interrupts(irq_state);

    if (dropped_presses > 0) {
        printf("[WARNING] Dropped %lu SYNC press(es) that could not be written before the SD failure.\n",
               (unsigned long)dropped_presses);
    }
}

// Close both files and unmount, ignoring errors: the card may already be gone.
static void close_files_and_unmount() {
    if (g_log_file_open)  { f_close(&g_log_file);  g_log_file_open = false; }
    if (g_sync_file_open) { f_close(&g_sync_file); g_sync_file_open = false; }
    if (g_sd) {
        f_unmount(sd_get_drive_prefix(g_sd));
        g_sd->state.mounted = false;
    }
}

// Keep trying to mount the card and open the log + sync files until it works,
// so inserting/reseating the card does not need a reboot. Red LED is ON meanwhile.
// discard_pending=false keeps bytes buffered since boot (first start: GNSS data received
// before the card was ready still lands at the start of the first file).
static const char *wait_for_sd_and_files(bool discard_pending) {
    while (true) {
        sd_card_t *sd = NULL;

        // Reset before the attempt, not after the files are open: bytes and presses that
        // arrive while the files are being opened then belong to the new file and counter.
        if (discard_pending) {
            reset_stream_for_new_file();
        }
        discard_pending = true;

        if (mount_sd_card(&sd)) {
            const char *drive_prefix = sd_get_drive_prefix(sd);

            if (open_next_log_file(drive_prefix) && open_sync_file(drive_prefix)) {
                error_led_set(false);
                return drive_prefix;
            }

            // Partial failure: close whatever got opened, then retry.
            if (g_log_file_open)  { f_close(&g_log_file);  g_log_file_open = false; }
            if (g_sync_file_open) { f_close(&g_sync_file); g_sync_file_open = false; }
        }

        printf("SD not ready. Check card and wiring. Retrying...\n");
        sd_retry_blinks();
    }
}

// Called when writing to the open files fails during logging (card lost contact, power dip,
// card reseated). Instead of stopping for good, close everything and wait for the card again,
// then continue in the next LOGnnnnn.BIN / SYNCnnnnn.CSV pair. Data up to the last f_sync
// (at most SYNC_INTERVAL_MS old) stays in the previous file.
static void recover_sd_after_failure(const char *what) {
    if (g_disk_full) {
        printf("Logging stopped: SD card is full (%s).\n", what);
        close_files_and_unmount();
        fatal_blink_loop();
    }

    printf("[ERROR] %s failed. Closed %s, re-mounting the SD card...\n", what, g_log_path);
    close_files_and_unmount();

    // One retry pattern first: a card that just lost contact often needs a moment,
    // and it keeps a card that mounts but cannot write from creating files in a tight loop.
    sd_retry_blinks();

    const char *drive_prefix = wait_for_sd_and_files(true);

    printf("Recovered. Mounted: %s\n", drive_prefix);
    printf("Logging continues in: %s\n", g_log_path);
    printf("Sync events: %s\n\n", g_sync_path);
    led_set(true);
}

// --------------------------
// Main
// --------------------------
int main() {
    stdio_init_all();
    setvbuf(stdout, NULL, _IONBF, 0);

    // CRITICAL:
    // Start UART before USB wait, SD mount, printing, or anything slow.
    // This lets the Pico buffer GNSS bytes as early as possible.
    init_uart_immediately();

    // After UART: on Pico W boards this brings up the CYW43 chip (LED), which is slow.
    led_init_safe();
    error_led_init();

    // Do not wait for USB by default.
    // If you really want a short debug wait, uncomment this:
    // optional_wait_for_usb(1500);

    printf("\n=== UM982 -> microSD binary logger ===\n");
    printf("UART started immediately: uart0 TX=GP%u RX=GP%u BAUD=%d\n",
           UART_TX_PIN, UART_RX_PIN, UART_BAUD);
    printf("Now mounting SD and opening log file...\n");

    const char *drive_prefix = wait_for_sd_and_files(false);

    // Enable the button only once the sync file exists.
    init_sync_button();

    printf("Mounted: %s\n", drive_prefix);
    printf("Logging to: %s\n", g_log_path);
    printf("Sync events: %s (button GP%u -> GND)\n", g_sync_path, SYNC_BTN_PIN);
    printf("LED ON = log file is open and recorder is ready.\n");
    printf("You can now power the GNSS module.\n\n");

    // LED ON means recorder is ready.
    led_set(true);

    uint64_t last_status_ms = to_ms_since_boot(get_absolute_time());
    uint64_t last_sync_ms   = last_status_ms;
    uint64_t last_total_rx  = 0;
    uint64_t last_dropped   = 0;
    uint64_t led_off_until_us = 0;

    while (true) {
        // Optional USB terminal -> UM982 passthrough.
        // This lets you type commands into the USB serial terminal and send them to UM982.
        // It is optional; normal recording does not depend on it.
        int in = getchar_timeout_us(0);
        if (in != PICO_ERROR_TIMEOUT) {
            uart_putc_raw(UART_ID, (char)in);
        }

        // Drain received bytes to SD.
        // One chunk per loop keeps latency low and avoids spending too long in one call.
        if (!drain_ring_to_sd_once()) {
            recover_sd_after_failure("SD write");
            last_total_rx = 0;      // byte counter restarted with the new file
            led_off_until_us = 0;
            last_sync_ms = to_ms_since_boot(get_absolute_time());
            continue;
        }

        // SYNC button events -> sync CSV, LED blink as feedback.
        int sync_written = flush_sync_events();
        if (sync_written < 0) {
            recover_sd_after_failure("SYNC file write");
            last_total_rx = 0;
            led_off_until_us = 0;
            last_sync_ms = to_ms_since_boot(get_absolute_time());
            continue;
        }
        if (sync_written > 0) {
            led_set(false);
            led_off_until_us = time_us_64() + SYNC_LED_OFF_US;
        }
        if (led_off_until_us != 0 && time_us_64() >= led_off_until_us) {
            led_set(true);
            led_off_until_us = 0;
        }

        uint64_t now_ms = to_ms_since_boot(get_absolute_time());

        if ((now_ms - last_sync_ms) >= SYNC_INTERVAL_MS) {
            if (!drain_ring_to_sd_fully() || !sync_log_file()) {
                recover_sd_after_failure("SD sync");
                last_total_rx = 0;
                led_off_until_us = 0;
                last_sync_ms = to_ms_since_boot(get_absolute_time());
                continue;
            }

            last_sync_ms = now_ms;
        }

        if ((now_ms - last_status_ms) >= STATUS_INTERVAL_MS) {
            uint64_t total_rx = 0;
            uint64_t dropped  = 0;
            size_t used       = 0;

            snapshot_counters(total_rx, dropped, used);

            uint64_t interval_rx = total_rx - last_total_rx;
            uint64_t interval_dropped = dropped - last_dropped;

            printf("[STATUS] file=%s total_logged=%llu total_rx=%llu ring_used=%u dropped=%llu\n",
                   g_log_path,
                   (unsigned long long)g_total_file_bytes,
                   (unsigned long long)total_rx,
                   (unsigned)used,
                   (unsigned long long)dropped);

            if (interval_rx == 0) {
                printf("[STATUS] No UART data received in the last %u ms.\n",
                       STATUS_INTERVAL_MS);
            }

            if (interval_dropped > 0) {
                printf("[WARNING] Dropped %llu UART bytes in the last %u ms. "
                       "This means SD writes or syncs are too slow for the incoming data rate.\n",
                       (unsigned long long)interval_dropped,
                       STATUS_INTERVAL_MS);
            }

            last_total_rx = total_rx;
            last_dropped  = dropped;
            last_status_ms = now_ms;
        }

        tight_loop_contents();
    }

    return 0;
}