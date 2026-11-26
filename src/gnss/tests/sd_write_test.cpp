#include <stdio.h>
#include <string.h>
#include <stdint.h>

#include "pico/stdlib.h"
#ifdef CYW43_WL_GPIO_LED_PIN
#include "pico/cyw43_arch.h"
#endif

#include "ff.h"
#include "f_util.h"
#include "hw_config.h"
#include "sd_card.h"

// ======================================================
// Minimal microSD write test (Pico / Pico W / Pico 2 / Pico 2 W)
//
// Mounts the card, writes LOGS/TEST.TXT (20 lines, one every 250 ms,
// f_sync after each), reads it back and compares.
//
// LED: slow blink while writing, solid ON = test PASSED,
//      fast blink (100 ms) = test FAILED. Details over USB serial.
// SD wiring is defined in config/hw_config.c (SPI0: GP16 MISO, GP17 CS, GP18 SCK, GP19 MOSI).
// ======================================================

static constexpr int NUM_LINES = 20;

static void led_init() {
#ifdef CYW43_WL_GPIO_LED_PIN
    cyw43_arch_init();
#elif defined(PICO_DEFAULT_LED_PIN)
    gpio_init(PICO_DEFAULT_LED_PIN);
    gpio_set_dir(PICO_DEFAULT_LED_PIN, GPIO_OUT);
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

static void blink_forever(uint32_t period_ms) {
    while (true) {
        led_set(true);
        sleep_ms(period_ms);
        led_set(false);
        sleep_ms(period_ms);
    }
}

static bool run_test(char *msg, size_t msg_len) {
    if (!sd_init_driver()) {
        snprintf(msg, msg_len, "sd_init_driver() failed (check wiring / card)");
        return false;
    }

    sd_card_t *sd = sd_get_by_num(0);
    if (!sd) {
        snprintf(msg, msg_len, "no SD interface configured");
        return false;
    }

    const char *drive = sd_get_drive_prefix(sd);
    FRESULT fr = f_mount(&sd->state.fatfs, drive, 1);
    if (fr != FR_OK) {
        snprintf(msg, msg_len, "f_mount failed: %s (%d)", FRESULT_str(fr), fr);
        return false;
    }
    sd->state.mounted = true;
    printf("Mounted %s\n", drive);

    char dir[32], path[48];
    snprintf(dir, sizeof(dir), "%s/LOGS", drive);
    snprintf(path, sizeof(path), "%s/LOGS/TEST.TXT", drive);

    fr = f_mkdir(dir);
    if (fr != FR_OK && fr != FR_EXIST) {
        snprintf(msg, msg_len, "f_mkdir failed: %s (%d)", FRESULT_str(fr), fr);
        return false;
    }

    FIL f;
    fr = f_open(&f, path, FA_CREATE_ALWAYS | FA_WRITE);
    if (fr != FR_OK) {
        snprintf(msg, msg_len, "f_open(write) failed: %s (%d)", FRESULT_str(fr), fr);
        return false;
    }

    for (int i = 0; i < NUM_LINES; ++i) {
        char line[64];
        int len = snprintf(line, sizeof(line), "line %02d, t=%llu us\r\n",
                           i, (unsigned long long)time_us_64());
        UINT bw = 0;
        fr = f_write(&f, line, (UINT)len, &bw);
        if (fr != FR_OK || bw != (UINT)len) {
            snprintf(msg, msg_len, "f_write failed: %s (%d), wrote %u/%d", FRESULT_str(fr), fr, bw, len);
            f_close(&f);
            return false;
        }
        fr = f_sync(&f);
        if (fr != FR_OK) {
            snprintf(msg, msg_len, "f_sync failed: %s (%d)", FRESULT_str(fr), fr);
            f_close(&f);
            return false;
        }
        printf("wrote: %s", line);
        led_set(i & 1);
        sleep_ms(250);
    }

    fr = f_close(&f);
    if (fr != FR_OK) {
        snprintf(msg, msg_len, "f_close failed: %s (%d)", FRESULT_str(fr), fr);
        return false;
    }

    // Read back and verify.
    fr = f_open(&f, path, FA_READ);
    if (fr != FR_OK) {
        snprintf(msg, msg_len, "f_open(read) failed: %s (%d)", FRESULT_str(fr), fr);
        return false;
    }

    int lines_read = 0;
    char buf[80];
    while (f_gets(buf, sizeof(buf), &f)) {
        char expect[16];
        snprintf(expect, sizeof(expect), "line %02d,", lines_read);
        if (strncmp(buf, expect, strlen(expect)) != 0) {
            snprintf(msg, msg_len, "read-back mismatch at line %d: %s", lines_read, buf);
            f_close(&f);
            return false;
        }
        lines_read++;
    }
    f_close(&f);

    if (lines_read != NUM_LINES) {
        snprintf(msg, msg_len, "read back %d lines, expected %d", lines_read, NUM_LINES);
        return false;
    }

    snprintf(msg, msg_len, "wrote and verified %d lines in %s", NUM_LINES, path);
    return true;
}

int main() {
    stdio_init_all();
    led_init();

    // Give a USB terminal a moment to attach so the output is visible.
    sleep_ms(3000);
    printf("\n=== SD write test ===\n");

    char msg[160];
    bool ok = run_test(msg, sizeof(msg));

    // Repeat the result so a late-opened terminal still sees it.
    if (ok) {
        led_set(true);
        while (true) {
            printf("PASS: %s\n", msg);
            sleep_ms(2000);
        }
    }

    printf("FAIL: %s\n", msg);
    absolute_time_t next = make_timeout_time_ms(2000);
    while (true) {
        led_set(true);
        sleep_ms(100);
        led_set(false);
        sleep_ms(100);
        if (absolute_time_diff_us(get_absolute_time(), next) <= 0) {
            printf("FAIL: %s\n", msg);
            next = make_timeout_time_ms(2000);
        }
    }
}
