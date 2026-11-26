#include <cstdio>
#include <cstring>
#include <cstdint>

#include "pico/stdlib.h"
#include "pico/stdio_usb.h"
#include "hardware/gpio.h"

#include "ff.h"
#include "f_util.h"
#include "hw_config.h"
#include "sd_card.h"

// ======================================================
// SD DEBUG TEXT LOGGER
//
// Purpose:
//   - Test ONLY SD card saving.
//   - Print to USB in the same style as your known-working USB code.
//   - Write readable text to SD.
//   - Print every write/sync/stat result.
//
// Expected SD file:
//   /LOGS/SD_DEBUG.TXT
//
// If this does not create a file, the USB output should show
// exactly where the SD process fails.
// ======================================================

static FIL g_file;
static char g_file_path[64];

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

static void blink_error_forever() {
    while (true) {
        led_set(true);
        sleep_ms(150);
        led_set(false);
        sleep_ms(150);
        stdio_flush();
    }
}

static bool mount_sd_card(sd_card_t **out_sd) {
    printf("[SD] Calling sd_init_driver()...\r\n");
    stdio_flush();

    if (!sd_init_driver()) {
        printf("[ERROR] sd_init_driver() failed.\r\n");
        stdio_flush();
        return false;
    }

    printf("[SD] sd_init_driver() OK.\r\n");
    stdio_flush();

    sd_card_t *sd = sd_get_by_num(0);
    if (!sd) {
        printf("[ERROR] sd_get_by_num(0) returned NULL.\r\n");
        stdio_flush();
        return false;
    }

    const char *drive = sd_get_drive_prefix(sd);

    printf("[SD] Drive prefix: %s\r\n", drive);
    printf("[SD] Calling f_mount()...\r\n");
    stdio_flush();

    FRESULT fr = f_mount(&sd->state.fatfs, drive, 1);

    if (fr != FR_OK) {
        printf("[ERROR] f_mount(%s) failed: %s (%d)\r\n",
               drive, FRESULT_str(fr), fr);
        stdio_flush();
        return false;
    }

    sd->state.mounted = true;
    *out_sd = sd;

    printf("[SD] f_mount() OK.\r\n");
    stdio_flush();

    return true;
}

static bool ensure_logs_dir(const char *drive_prefix) {
    char dir_path[32];

    int n = snprintf(dir_path, sizeof(dir_path), "%s/LOGS", drive_prefix);
    if (n <= 0 || n >= (int)sizeof(dir_path)) {
        printf("[ERROR] LOGS dir path too long.\r\n");
        stdio_flush();
        return false;
    }

    printf("[SD] Creating/checking directory: %s\r\n", dir_path);
    stdio_flush();

    FRESULT fr = f_mkdir(dir_path);

    if (fr == FR_OK) {
        printf("[SD] Directory created: %s\r\n", dir_path);
        stdio_flush();
        return true;
    }

    if (fr == FR_EXIST) {
        printf("[SD] Directory already exists: %s\r\n", dir_path);
        stdio_flush();
        return true;
    }

    printf("[ERROR] f_mkdir(%s) failed: %s (%d)\r\n",
           dir_path, FRESULT_str(fr), fr);
    stdio_flush();

    return false;
}

static bool open_debug_file(const char *drive_prefix) {
    if (!ensure_logs_dir(drive_prefix)) {
        return false;
    }

    int n = snprintf(g_file_path, sizeof(g_file_path),
                     "%s/LOGS/SD_DEBUG.TXT", drive_prefix);

    if (n <= 0 || n >= (int)sizeof(g_file_path)) {
        printf("[ERROR] File path too long.\r\n");
        stdio_flush();
        return false;
    }

    printf("[SD] Opening file: %s\r\n", g_file_path);
    stdio_flush();

    // FA_OPEN_ALWAYS:
    //   create if missing, open if already exists.
    //
    // Then f_lseek() to end so every reboot appends more lines.
    FRESULT fr = f_open(&g_file, g_file_path, FA_OPEN_ALWAYS | FA_WRITE);

    if (fr != FR_OK) {
        printf("[ERROR] f_open(%s) failed: %s (%d)\r\n",
               g_file_path, FRESULT_str(fr), fr);
        stdio_flush();
        return false;
    }

    printf("[SD] f_open() OK.\r\n");
    printf("[SD] Existing file size: %llu bytes\r\n",
           (unsigned long long)f_size(&g_file));
    stdio_flush();

    fr = f_lseek(&g_file, f_size(&g_file));

    if (fr != FR_OK) {
        printf("[ERROR] f_lseek(end) failed: %s (%d)\r\n",
               FRESULT_str(fr), fr);
        stdio_flush();
        return false;
    }

    printf("[SD] Seeked to end of file.\r\n");
    stdio_flush();

    return true;
}

static bool write_text_line_and_verify(uint32_t line_number) {
    char line[256];

    uint64_t ms = to_ms_since_boot(get_absolute_time());

    int len = snprintf(
        line,
        sizeof(line),
        "SD_DEBUG line=%lu time_ms=%llu message=This exact line should be visible in the SD card text file.\r\n",
        (unsigned long)line_number,
        (unsigned long long)ms
    );

    if (len <= 0 || len >= (int)sizeof(line)) {
        printf("[ERROR] snprintf line failed or line too long.\r\n");
        stdio_flush();
        return false;
    }

    // Print the exact data that we are about to write to SD.
    printf("[USB DATA] %s", line);
    stdio_flush();

    UINT bytes_written = 0;

    FRESULT fr = f_write(&g_file, line, (UINT)len, &bytes_written);

    if (fr != FR_OK) {
        printf("[ERROR] f_write failed: %s (%d)\r\n",
               FRESULT_str(fr), fr);
        stdio_flush();
        return false;
    }

    if (bytes_written != (UINT)len) {
        printf("[ERROR] Partial write: wanted %d bytes, wrote %u bytes\r\n",
               len, bytes_written);
        stdio_flush();
        return false;
    }

    printf("[SD] f_write OK: wrote %u bytes\r\n", bytes_written);
    stdio_flush();

    fr = f_sync(&g_file);

    if (fr != FR_OK) {
        printf("[ERROR] f_sync failed: %s (%d)\r\n",
               FRESULT_str(fr), fr);
        stdio_flush();
        return false;
    }

    printf("[SD] f_sync OK.\r\n");
    stdio_flush();

    FILINFO info;
    fr = f_stat(g_file_path, &info);

    if (fr != FR_OK) {
        printf("[ERROR] f_stat(%s) failed after sync: %s (%d)\r\n",
               g_file_path, FRESULT_str(fr), fr);
        stdio_flush();
        return false;
    }

    printf("[SD] f_stat OK: file size is now %llu bytes\r\n",
           (unsigned long long)info.fsize);
    printf("--------------------------------------------------\r\n");
    stdio_flush();

    return true;
}

int main() {
    led_init_safe();

    stdio_init_all();

    // Same style as your known-working USB print test.
    sleep_ms(2000);

    printf("\r\n");
    printf("Hello from Pico USB!\r\n");
    printf("Starting SD debug text logger...\r\n");
    stdio_flush();

    sd_card_t *sd = nullptr;

    if (!mount_sd_card(&sd)) {
        printf("[FATAL] SD mount failed. Nothing can be saved.\r\n");
        printf("[FATAL] Check SD wiring, card format, hw_config.c, and SPI pins.\r\n");
        stdio_flush();
        blink_error_forever();
    }

    const char *drive_prefix = sd_get_drive_prefix(sd);

    if (!open_debug_file(drive_prefix)) {
        printf("[FATAL] Could not open SD debug file.\r\n");
        stdio_flush();
        blink_error_forever();
    }

    printf("[READY] SD debug logger is running.\r\n");
    printf("[READY] Writing one readable line every second.\r\n");
    printf("[READY] SD file path: %s\r\n", g_file_path);
    printf("--------------------------------------------------\r\n");
    stdio_flush();

    led_set(true);

    uint32_t line_number = 1;

    while (true) {
        printf("Hello from Pico USB2!\r\n");
        stdio_flush();

        bool ok = write_text_line_and_verify(line_number);

        if (!ok) {
            printf("[FATAL] SD write/sync/stat failed. Stopping here.\r\n");
            stdio_flush();
            blink_error_forever();
        }

        line_number++;

        sleep_ms(1000);
    }

    return 0;
}