#include <stdio.h>
#include <string.h>
#include <stdint.h>

#include "pico/stdlib.h"
#include "pico/stdio_usb.h"

#include "ff.h"
#include "f_util.h"
#include "hw_config.h"
#include "sd_card.h"

// ======================================================
// Raspberry Pi Pico microSD write-speed stress test
//
// This test does NOT use UART or GNSS.
// It only tests SD card mounting, file creation, f_write(),
// f_sync(), and continuous logging speed.
//
// LED behavior:
//   LED ON       = actively writing
//   Fast blinking = fatal error
//
// Output:
//   /LOGS/SDTEST00001.BIN
//   /LOGS/SDTEST00002.BIN
//   ...
// ======================================================

static constexpr uint32_t STATUS_INTERVAL_MS = 1000;
static constexpr uint32_t SYNC_INTERVAL_MS   = 1000;

// Larger chunk = better SD write speed.
// 32 KiB is a good stress-test size for FatFs + SD.
static constexpr size_t WRITE_CHUNK_SIZE = 32768;

// Roll over before FAT32 4 GB limit.
// 512 MiB per file keeps files manageable.
static constexpr uint64_t MAX_FILE_BYTES = 512ULL * 1024ULL * 1024ULL;

alignas(4) static uint8_t g_write_chunk[WRITE_CHUNK_SIZE];

static FIL  g_log_file;
static bool g_log_file_open = false;
static char g_log_path[64] = {0};

static uint64_t g_current_file_bytes = 0;
static uint64_t g_total_written_bytes = 0;
static uint32_t g_file_index = 0;
static uint32_t g_block_counter = 0;

// --------------------------
// LED helpers
// --------------------------
static void led_init_safe() {
#ifdef PICO_DEFAULT_LED_PIN
    gpio_init(PICO_DEFAULT_LED_PIN);
    gpio_set_dir(PICO_DEFAULT_LED_PIN, GPIO_OUT);
    gpio_put(PICO_DEFAULT_LED_PIN, 0);
#endif
}

static void led_set(bool on) {
#ifdef PICO_DEFAULT_LED_PIN
    gpio_put(PICO_DEFAULT_LED_PIN, on ? 1 : 0);
#else
    (void)on;
#endif
}

static void fatal_blink_loop() {
    while (true) {
        led_set(true);
        sleep_ms(100);
        led_set(false);
        sleep_ms(100);
    }
}

// --------------------------
// SD helpers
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

    const char *drive = sd_get_drive_prefix(sd);
    FRESULT fr = f_mount(&sd->state.fatfs, drive, 1);

    if (fr != FR_OK) {
        printf("ERROR: f_mount(%s) failed: %s (%d)\n", drive, FRESULT_str(fr), fr);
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

static bool close_current_file() {
    if (!g_log_file_open) {
        return true;
    }

    FRESULT fr = f_sync(&g_log_file);
    if (fr != FR_OK) {
        printf("ERROR: f_sync before close failed: %s (%d)\n", FRESULT_str(fr), fr);
        return false;
    }

    fr = f_close(&g_log_file);
    if (fr != FR_OK) {
        printf("ERROR: f_close failed: %s (%d)\n", FRESULT_str(fr), fr);
        return false;
    }

    g_log_file_open = false;
    return true;
}

static bool open_next_test_file(const char *drive_prefix) {
    if (!ensure_logs_dir(drive_prefix)) {
        return false;
    }

    FILINFO fno;

    for (uint32_t i = g_file_index + 1; i <= 99999; ++i) {
        int n = snprintf(g_log_path, sizeof(g_log_path),
                         "%s/LOGS/SDTEST%05lu.BIN",
                         drive_prefix,
                         (unsigned long)i);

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
            g_current_file_bytes = 0;
            g_file_index = i;

            printf("Opened new file: %s\n", g_log_path);
            return true;
        }

        if (fr != FR_OK) {
            printf("ERROR: f_stat(%s) failed: %s (%d)\n",
                   g_log_path, FRESULT_str(fr), fr);
            return false;
        }
    }

    printf("ERROR: No free SDTEST file name available.\n");
    return false;
}

// --------------------------
// Test data generation
// --------------------------
static void fill_test_chunk() {
    // Put a small readable header at the start of every block.
    // The rest is deterministic changing binary data.
    memset(g_write_chunk, 0, sizeof(g_write_chunk));

    int n = snprintf((char *)g_write_chunk,
                     sizeof(g_write_chunk),
                     "PICO_SD_STRESS_TEST block=%lu chunk_size=%u\r\n",
                     (unsigned long)g_block_counter,
                     (unsigned)WRITE_CHUNK_SIZE);

    if (n < 0) {
        n = 0;
    }

    uint32_t x = 0xA5A50000u ^ g_block_counter;

    for (size_t i = (size_t)n; i < WRITE_CHUNK_SIZE; ++i) {
        // Simple fast changing pattern.
        x = x * 1664525u + 1013904223u;
        g_write_chunk[i] = (uint8_t)(x >> 24);
    }

    g_block_counter++;
}

// --------------------------
// Write helper
// --------------------------
static bool write_one_chunk() {
    if (!g_log_file_open) {
        return false;
    }

    fill_test_chunk();

    UINT bw = 0;
    FRESULT fr = f_write(&g_log_file, g_write_chunk, (UINT)WRITE_CHUNK_SIZE, &bw);

    if (fr != FR_OK || bw != WRITE_CHUNK_SIZE) {
        printf("ERROR: f_write failed: %s (%d), wrote %u of %u bytes\n",
               FRESULT_str(fr),
               fr,
               bw,
               (unsigned)WRITE_CHUNK_SIZE);
        return false;
    }

    g_current_file_bytes += bw;
    g_total_written_bytes += bw;

    return true;
}

static bool sync_current_file() {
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
// Main
// --------------------------
int main() {
    led_init_safe();

    stdio_init_all();
    setvbuf(stdout, NULL, _IONBF, 0);

    // Do not wait for USB. This test starts immediately.
    sleep_ms(500);

    printf("\n=== Pico SD-only write stress test ===\n");
    printf("WRITE_CHUNK_SIZE: %u bytes\n", (unsigned)WRITE_CHUNK_SIZE);
    printf("SYNC_INTERVAL_MS: %u ms\n", SYNC_INTERVAL_MS);
    printf("MAX_FILE_BYTES:   %llu bytes\n", (unsigned long long)MAX_FILE_BYTES);
    printf("Mounting SD...\n");

    sd_card_t *sd = NULL;

    if (!mount_sd_card(&sd)) {
        printf("SD mount failed.\n");
        fatal_blink_loop();
    }

    const char *drive_prefix = sd_get_drive_prefix(sd);
    printf("Mounted: %s\n", drive_prefix);

    if (!open_next_test_file(drive_prefix)) {
        printf("Could not open first test file.\n");
        fatal_blink_loop();
    }

    led_set(true);

    uint64_t start_ms = to_ms_since_boot(get_absolute_time());
    uint64_t last_status_ms = start_ms;
    uint64_t last_sync_ms = start_ms;

    uint64_t last_status_total_bytes = 0;

    while (true) {
        if (!write_one_chunk()) {
            printf("Write failed. Stopping.\n");
            fatal_blink_loop();
        }

        uint64_t now_ms = to_ms_since_boot(get_absolute_time());

        // Periodic sync makes this test closer to real logging.
        // If this causes very low speed or failures, the SD card may be too slow.
        if ((now_ms - last_sync_ms) >= SYNC_INTERVAL_MS) {
            if (!sync_current_file()) {
                printf("Sync failed. Stopping.\n");
                fatal_blink_loop();
            }

            last_sync_ms = now_ms;
        }

        // Roll over to a new file after MAX_FILE_BYTES.
        if (g_current_file_bytes >= MAX_FILE_BYTES) {
            printf("Rollover: closing %s at %llu bytes\n",
                   g_log_path,
                   (unsigned long long)g_current_file_bytes);

            if (!close_current_file()) {
                printf("Close failed during rollover.\n");
                fatal_blink_loop();
            }

            if (!open_next_test_file(drive_prefix)) {
                printf("Open failed during rollover.\n");
                fatal_blink_loop();
            }
        }

        if ((now_ms - last_status_ms) >= STATUS_INTERVAL_MS) {
            uint64_t interval_bytes = g_total_written_bytes - last_status_total_bytes;
            uint64_t interval_ms = now_ms - last_status_ms;
            uint64_t elapsed_ms = now_ms - start_ms;

            double instant_kib_s = 0.0;
            double average_kib_s = 0.0;

            if (interval_ms > 0) {
                instant_kib_s = ((double)interval_bytes / 1024.0) / ((double)interval_ms / 1000.0);
            }

            if (elapsed_ms > 0) {
                average_kib_s = ((double)g_total_written_bytes / 1024.0) / ((double)elapsed_ms / 1000.0);
            }

            printf("[SDTEST] file=%s file_bytes=%llu total=%llu instant=%.1f KiB/s average=%.1f KiB/s block=%lu\n",
                   g_log_path,
                   (unsigned long long)g_current_file_bytes,
                   (unsigned long long)g_total_written_bytes,
                   instant_kib_s,
                   average_kib_s,
                   (unsigned long)g_block_counter);

            last_status_total_bytes = g_total_written_bytes;
            last_status_ms = now_ms;
        }

        tight_loop_contents();
    }

    return 0;
}