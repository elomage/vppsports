#include <stdio.h>
#include <string.h>
#include <stdint.h>

#include "pico/stdlib.h"
#include "pico/stdio_usb.h"
#include "hardware/gpio.h"
#include "hardware/irq.h"
#include "hardware/sync.h"
#include "hardware/uart.h"

// ======================================================
// UM982 -> Raspberry Pi Pico USB raw binary bridge
//
// Wiring:
//   Pico GP0  -> UM982 RXD   optional, for passthrough commands
//   Pico GP1  <- UM982 TXD
//   Pico GND  -> UM982 GND
//
// Important:
//   This program sends RAW BYTES to USB.
//   Do NOT use printf status messages while saving binary data.
// ======================================================

#define UART_ID  uart0
#define UART_IRQ UART0_IRQ

static constexpr uint UART_TX_PIN = 0;
static constexpr uint UART_RX_PIN = 1;

// Must match UM982 COM port baud.
// If your UM982 has: CONFIG COM2 921600 8 N 1
// then this must be 921600.
static constexpr int UART_BAUD = 921600;

// Same idea as your SD logger.
// 128 KiB ring buffer.
// At 921600 baud, serial byte rate is roughly 92 kB/s,
// so this gives a little over 1 second of buffering.
static constexpr size_t RING_SIZE = 131072;
static_assert((RING_SIZE & (RING_SIZE - 1)) == 0, "RING_SIZE must be power of 2");

static constexpr size_t USB_CHUNK_SIZE = 4096;

// Set true if you want PC -> UM982 passthrough.
// This lets you send commands from the PC to the UM982 through Pico.
static constexpr bool ENABLE_USB_TO_UM982 = true;

// WARNING:
// If true, debug text will be mixed into the USB output.
// That is useful for testing, but it will CORRUPT a binary .BIN log.
// Leave false when saving real UM982 binary data.
static constexpr bool DEBUG_STATUS_TEXT = false;
static constexpr uint32_t STATUS_INTERVAL_MS = 5000;

alignas(4) static uint8_t g_ring[RING_SIZE];
alignas(4) static uint8_t g_usb_chunk[USB_CHUNK_SIZE];

static volatile uint32_t g_ring_head = 0;
static volatile uint32_t g_ring_tail = 0;

static volatile uint64_t g_total_rx_bytes = 0;
static volatile uint64_t g_dropped_rx_bytes = 0;

static uint64_t g_total_usb_bytes = 0;

// --------------------------
// LED helper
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
            // Ring buffer full. Byte is lost.
            g_dropped_rx_bytes++;
        } else {
            g_ring[head] = c;
            g_ring_head = next_head;
            g_total_rx_bytes++;
        }
    }
}

static void init_uart_immediately() {
    uart_init(UART_ID, UART_BAUD);

    gpio_set_function(UART_TX_PIN, GPIO_FUNC_UART);
    gpio_set_function(UART_RX_PIN, GPIO_FUNC_UART);

    // UART idle is HIGH. This helps avoid garbage bytes while GNSS TX is floating.
    gpio_pull_up(UART_RX_PIN);

    uart_set_hw_flow(UART_ID, false, false);
    uart_set_format(UART_ID, 8, 1, UART_PARITY_NONE);
    uart_set_fifo_enabled(UART_ID, true);

    // Clear stale bytes.
    while (uart_is_readable(UART_ID)) {
        (void)uart_getc(UART_ID);
    }

    irq_set_exclusive_handler(UART_IRQ, on_uart_rx);
    irq_set_enabled(UART_IRQ, true);
    uart_set_irq_enables(UART_ID, true, false);
}

// --------------------------
// USB output
// --------------------------
static void write_chunk_to_usb_raw(const uint8_t *data, size_t len) {
    // Do not use printf here.
    // This must remain raw binary output.
    for (size_t i = 0; i < len; ++i) {
        putchar_raw(data[i]);
    }

    g_total_usb_bytes += len;
}

static void drain_ring_to_usb() {
    if (!stdio_usb_connected()) {
        return;
    }

    while (stdio_usb_connected()) {
        size_t n = pop_from_ring(g_usb_chunk, sizeof(g_usb_chunk));

        if (n == 0) {
            break;
        }

        write_chunk_to_usb_raw(g_usb_chunk, n);
    }
}

// --------------------------
// Main
// --------------------------
int main() {
    led_init_safe();

    stdio_init_all();
    setvbuf(stdout, NULL, _IONBF, 0);

    // Critical: start UART immediately.
    // Do not wait for USB first.
    init_uart_immediately();

    uint64_t last_status_ms = to_ms_since_boot(get_absolute_time());
    uint64_t last_total_rx = 0;
    uint64_t last_dropped = 0;

    while (true) {
        // LED ON means PC USB serial is connected.
        led_set(stdio_usb_connected());

        // UM982 -> USB raw binary stream.
        drain_ring_to_usb();

        // Optional PC -> UM982 passthrough.
        // Useful for typing commands to the module.
        if (ENABLE_USB_TO_UM982 && stdio_usb_connected()) {
            int in = getchar_timeout_us(0);
            if (in != PICO_ERROR_TIMEOUT) {
                uart_putc_raw(UART_ID, (char)in);
            }
        }

        // Debug only. Do NOT enable while saving real binary logs.
        if (DEBUG_STATUS_TEXT && stdio_usb_connected()) {
            uint64_t now_ms = to_ms_since_boot(get_absolute_time());

            if ((now_ms - last_status_ms) >= STATUS_INTERVAL_MS) {
                uint64_t total_rx = 0;
                uint64_t dropped = 0;
                size_t used = 0;

                snapshot_counters(total_rx, dropped, used);

                uint64_t interval_rx = total_rx - last_total_rx;
                uint64_t interval_dropped = dropped - last_dropped;

                printf("\n[STATUS] total_rx=%llu total_usb=%llu ring_used=%u dropped=%llu\n",
                       (unsigned long long)total_rx,
                       (unsigned long long)g_total_usb_bytes,
                       (unsigned)used,
                       (unsigned long long)dropped);

                if (interval_rx == 0) {
                    printf("[STATUS] No UART data received in last %u ms.\n",
                           STATUS_INTERVAL_MS);
                }

                if (interval_dropped > 0) {
                    printf("[WARNING] Dropped %llu bytes in last %u ms.\n",
                           (unsigned long long)interval_dropped,
                           STATUS_INTERVAL_MS);
                }

                last_total_rx = total_rx;
                last_dropped = dropped;
                last_status_ms = now_ms;
            }
        }

        tight_loop_contents();
    }

    return 0;
}