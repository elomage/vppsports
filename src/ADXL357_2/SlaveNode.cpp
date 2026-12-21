#include "SlaveNode.h"
#include "hardware/dma.h"
#include <time.h>
std::vector<std::string> filelist;

void build_filelist();
const char* get_next_filename();
bool open_send_file(const char* fname);
static int build_chunk_and_header(uint8_t *tx_buf, uint8_t *flags_out);
void startReading();
void stopReading();

static uint8_t rx_buffer[9];
static size_t rx_length = 0;
static volatile uint64_t rtc_base_us = 0;
static volatile uint64_t rtc_sync_us = 0;
static volatile bool rtc_synced = false;

static uint64_t rtc_timestamp() {
    // The I2C interrupt updates the two 64-bit values on this 32-bit MCU.
    uint32_t irq_state = save_and_disable_interrupts();
    uint64_t sample_time_us = time_us_64();
    uint64_t timestamp = rtc_synced
        ? rtc_base_us + (sample_time_us - rtc_sync_us) : 0;
    restore_interrupts(irq_state);
    return timestamp;
}

static int crc_dma_channel;
static dma_channel_config crc_dma_config;
static uint8_t crc_dummy;

static void init_crc_dma() {
    // Claim a separate channel; the SD driver also uses DMA.
    crc_dma_channel = dma_claim_unused_channel(true);
    crc_dma_config = dma_channel_get_default_config(crc_dma_channel);
    channel_config_set_transfer_data_size(&crc_dma_config, DMA_SIZE_8);
    channel_config_set_read_increment(&crc_dma_config, true);
    channel_config_set_write_increment(&crc_dma_config, false);
    channel_config_set_sniff_enable(&crc_dma_config, true);
}

static uint32_t calculate_crc32(const uint8_t *data, size_t length) {
    // CRC-32/ISO-HDLC, matching zlib.crc32(). Only core 0 uses the sniffer.
    dma_sniffer_enable(crc_dma_channel, DMA_SNIFF_CTRL_CALC_VALUE_CRC32R, false);
    dma_sniffer_set_byte_swap_enabled(false);
    dma_sniffer_set_output_reverse_enabled(true);
    dma_sniffer_set_output_invert_enabled(true);
    dma_sniffer_set_data_accumulator(0xFFFFFFFFu);

    // Scan RAM into a fixed dummy byte; I2C transmission stays interrupt-driven.
    dma_channel_configure(crc_dma_channel, &crc_dma_config,
                          &crc_dummy, data, length, true);
    dma_channel_wait_for_finish_blocking(crc_dma_channel);
    uint32_t crc = dma_sniffer_get_data_accumulator();
    dma_sniffer_disable();
    return crc;
}

static void finish_chunk_response() {
    // Protect the header and the entire padded payload, excluding the CRC itself.
    uint32_t crc = calculate_crc32(tx_buffer, CRC_OFFSET);
    for (unsigned i = 0; i < CRC_SIZE; ++i) {
        tx_buffer[CRC_OFFSET + i] = (uint8_t)(crc >> (8 * i));
    }
    tx_length = PACKET_SIZE;
    __dmb(); // Publish the complete packet before the I2C interrupt can use it.
    tx_buffer_ready = true;
}

static void prepare_filename_response(const char *fname) {
    tx_buffer_ready = false;
    tx_index = 0;
    tx_length = 0;

    memset(tx_buffer, 0, MAX_FILENAME);
    size_t copy_len = strnlen(fname, MAX_FILENAME - 1);
    memcpy(tx_buffer, fname, copy_len);

    tx_length = MAX_FILENAME;
    tx_buffer_ready = true;
}

static void prepare_chunk_response() {
    tx_buffer_ready = false;
    tx_index = 0;
    tx_length = 0;

    if (!file_opened) {
        tx_buffer[0] = 0;
        tx_buffer[1] = 0;
        tx_buffer[2] = FLAG_EOF;
        memset(tx_buffer + HEADER_SIZE, 0, CHUNK_SIZE);
        finish_chunk_response();
        return;
    }

    uint8_t flags = 0;
    build_chunk_and_header(tx_buffer, &flags);
    finish_chunk_response();

    if (flags & FLAG_EOF) {
        f_close(&send_file);
        file_opened = false;
    }
}

static void handle_command(uint8_t command) {
    if (command == CMD_START) {
        startReading();
        return;
    }

    if (command == CMD_STOP) {
        if (file_opened) {
            f_close(&send_file);
            file_opened = false;
        }
        stopReading();
        return;
    }

    if (command == CMD_SEND_DATA) {
        printf("CMD_SEND_DATA received\n");
        build_filelist();
        return;
    }

    if (command == CMD_NEXT_FILE) {
        const char *fname = get_next_filename();
        printf("Slave: got CMD_NEXT_FILE\n");
        printf("Slave: preparing filename: %s\n", fname);
        prepare_filename_response(fname);

        if (strcmp(fname, "END") != 0) {
            open_send_file(fname);
        } else if (file_opened) {
            f_close(&send_file);
            file_opened = false;
        }
        return;
    }

    if (command == CMD_GET_CHUNK) {
        prepare_chunk_response();
        return;
    }

    printf("Unknown command received: 0x%02X\n", command);
}

static void i2c_slave_handler(i2c_inst_t *i2c, i2c_slave_event_t event) {
    switch (event) {
        case I2C_SLAVE_RECEIVE:
            while (i2c_get_read_available(i2c) > 0) {
                uint8_t value = i2c_read_byte_raw(i2c);
                if (rx_length < sizeof(rx_buffer)) {
                    rx_buffer[rx_length++] = value;
                } else {
                    rx_length = sizeof(rx_buffer) + 1; // Reject oversized messages.
                }
            }
            break;

        case I2C_SLAVE_REQUEST:
            while (tx_buffer_ready && tx_index < tx_length && i2c_get_write_available(i2c) > 0) {
                i2c_write_byte_raw(i2c, tx_buffer[tx_index++]);
            }
            break;

        case I2C_SLAVE_FINISH:
            // STOP and RX_FULL can arrive together; drain the final bytes first.
            if (i2c_get_read_available(i2c) > 0) {
                i2c_slave_handler(i2c, I2C_SLAVE_RECEIVE);
            }
            if (rx_length == sizeof(rx_buffer) && rx_buffer[0] == CMD_SET_TIME) {
                uint64_t timestamp = 0;
                for (size_t i = 0; i < 8; ++i) {
                    timestamp |= (uint64_t)rx_buffer[i + 1] << (8 * i);
                }
                rtc_base_us = timestamp;
                rtc_sync_us = time_us_64();
                rtc_synced = true;
            } else if (rx_length == 1 && rx_buffer[0] != CMD_SET_TIME) {
                pending_command = rx_buffer[0];
                command_pending = true;
            }
            rx_length = 0;
            if (tx_buffer_ready && tx_index >= tx_length) {
                tx_buffer_ready = false;
                tx_index = 0;
                tx_length = 0;
            }
            break;

        default:
            break;
    }
}

void init_led() {
    gpio_init(25);
    gpio_set_dir(25, GPIO_OUT);
    gpio_put(25, 0);
}

void i2c_slave_setup() {
    i2c_init(I2C_SLAVE, I2C_BAUD_RATE);  // 100 kHz
    gpio_set_function(SDA_PIN, GPIO_FUNC_I2C);
    gpio_set_function(SCL_PIN, GPIO_FUNC_I2C);
    gpio_pull_up(SDA_PIN);
    gpio_pull_up(SCL_PIN);
    i2c_slave_init(I2C_SLAVE, I2C_SLAVE_ADDRESS, i2c_slave_handler);
}

void core1_main() {
    while (true) {
        if (buffer_ready) {
            UINT bw;
            FRESULT res = f_write(&file, write_buffer, write_size, &bw);
            if (res != FR_OK || bw != write_size) {
                printf("Write error: %d\n", res);
            }
            f_sync(&file);
            buffer_ready = false;
        }
        sleep_ms(1);
    }
}

void init_sensor() {
    spi_init(SPI_PORT, 10 * 1000 * 1000);
    gpio_set_function(PIN_MISO, GPIO_FUNC_SPI);
    gpio_set_function(PIN_MOSI, GPIO_FUNC_SPI);
    gpio_set_function(PIN_SCK, GPIO_FUNC_SPI);
    gpio_init(PIN_CS);
    gpio_set_dir(PIN_CS, GPIO_OUT);
    gpio_put(PIN_CS, 1);
}

void spi_write_register(uint8_t reg, uint8_t value) {
    uint8_t data[] = { static_cast<uint8_t>(reg << 1), value };
    gpio_put(PIN_CS, 0);
    spi_write_blocking(SPI_PORT, data, 2);
    gpio_put(PIN_CS, 1);
}

uint8_t spi_read_register(uint8_t reg) {
    uint8_t data[] = { static_cast<uint8_t>(0x01 | (reg << 1)), 0xFF };
    uint8_t recv[2] = {0};
    gpio_put(PIN_CS, 0);
    spi_write_read_blocking(SPI_PORT, data, recv, 2);
    gpio_put(PIN_CS, 1);
    return recv[1];
}

void measure_on() {
    spi_write_register(REG_POWER_CTL, 0x08);
}

void measure_off() {
    spi_write_register(REG_POWER_CTL, 0x00);
}

int32_t read_axis(uint8_t reg_high, uint8_t reg_mid, uint8_t reg_low) {
    uint32_t raw = (spi_read_register(reg_high) << 16) |
                   (spi_read_register(reg_mid) << 8) |
                   (spi_read_register(reg_low));

    raw >>= 4;
    if (raw & 0x80000) {
        raw |= 0xFFF00000;
    }
    return (int32_t)raw;
}

void reg_update(uint8_t reg, uint8_t val, uint8_t mask = 0x00) {
    uint8_t data = spi_read_register(reg);
    spi_write_register(reg, (data & ~mask) | val);
}

void set_measure_range(uint8_t measure_range) {
    reg_update(REG_RANGE, measure_range, 0xFF);
}

void set_odr(uint8_t odr_code) {
    reg_update(REG_FILTER, odr_code, 0x0F);
}

bool data_ready() {
    uint8_t status = spi_read_register(REG_STATUS);
    return status & DATA_READY_MASK;
}

void read_print(uint8_t reg, const char* txt) {
    uint8_t data = spi_read_register(reg);
    printf("%s: 0x%02X %08b\n", txt, data, data);
}

float convert_to_g(int raw_reading, float sensitivity) {
    return (raw_reading * sensitivity) / 1000000.0;
}

void generate_filename(char *buffer, size_t len, const char *base_name) {
    FILINFO fno;
    uint64_t ts_us = rtc_timestamp();

    if (ts_us > 0) {
        time_t raw_time = (time_t)(ts_us / 1000000ULL);
        struct tm *timeinfo = gmtime(&raw_time);
        if (timeinfo != NULL) {
            snprintf(buffer, len, "%s_%04d%02d%02d_%02d%02d%02d.BIN",
                     base_name,
                     timeinfo->tm_year + 1900,
                     timeinfo->tm_mon + 1,
                     timeinfo->tm_mday,
                     timeinfo->tm_hour,
                     timeinfo->tm_min,
                     timeinfo->tm_sec);
        } else {
            snprintf(buffer, len, "%s_%d.BIN", base_name, counter_filename);
        }
    } else {
        snprintf(buffer, len, "%s_%d.BIN", base_name, counter_filename);
    }

    while (f_stat(buffer, &fno) == FR_OK) {
        counter_filename++;
        if (ts_us > 0) {
            time_t raw_time = (time_t)(ts_us / 1000000ULL);
            struct tm *timeinfo = gmtime(&raw_time);
            if (timeinfo != NULL) {
                snprintf(buffer, len, "%s_%04d%02d%02d_%02d%02d%02d_%d.BIN",
                         base_name,
                         timeinfo->tm_year + 1900,
                         timeinfo->tm_mon + 1,
                         timeinfo->tm_mday,
                         timeinfo->tm_hour,
                         timeinfo->tm_min,
                         timeinfo->tm_sec,
                         counter_filename);
            } else {
                snprintf(buffer, len, "%s_%d.BIN", base_name, counter_filename);
            }
        } else {
            snprintf(buffer, len, "%s_%d.BIN", base_name, counter_filename);
        }
    }
}

void stopReading() {
    printf("STOP command received\n");
    if (!measurement_enabled) {
        return;
    }
    gpio_put(25, 0);
    measurement_enabled = false;
    measure_off();
    while (buffer_ready) {
        sleep_ms(1);
    }
    if (active_index > 0) {
        UINT bw;
        FRESULT res = f_write(&file, active_buffer, active_index, &bw);
        if (res != FR_OK || bw != (UINT)active_index) {
            printf("Write error: %d\n", res);
        }
    }
    f_close(&file);

    active_index = 0;
    write_size = 0;
    buffer_ready = false;

    memset(buffer1, 0, BUFFER_SIZE);
    memset(buffer2, 0, BUFFER_SIZE);

    active_buffer = buffer1;
    write_buffer = buffer2;
}
void startReading() {
    printf("START command received\n");
    gpio_put(25, 1);
    generate_filename(filename, sizeof(filename), "brauciens");
    fr = f_open(&file, filename, FA_WRITE | FA_CREATE_ALWAYS);
    if (fr != FR_OK) {
        while (true) {
            gpio_put(25, 1);
            sleep_ms(500);
            gpio_put(25, 0);
            sleep_ms(1000);
        }
    }
    gpio_put(25, 1);
    measurement_enabled = true;
    measure_on();
}

void build_filelist() {
    filelist.clear();
    FRESULT res;
    DIR dir;
    FILINFO fno;
    res = f_opendir(&dir, "0:");
    if (res == FR_OK) {
        while (f_readdir(&dir, &fno) == FR_OK && fno.fname[0]) {
            if (!(fno.fattrib & AM_DIR)) {
                filelist.push_back(fno.fname);
            }
        }
        f_closedir(&dir);
    }
    current_file_index = 0;
}

const char* get_next_filename() {
    if (current_file_index < filelist.size()) {
        return filelist[current_file_index++].c_str();
    }
    return "END";
}

bool open_send_file(const char* fname) {
    if (file_opened) {
        f_close(&send_file);
        file_opened = false;
    }
    if (f_open(&send_file, fname, FA_READ) == FR_OK) {
        file_opened = true;
        return true;
    }
    return false;
}

static int build_chunk_and_header(uint8_t *tx_buf, uint8_t *flags_out) {
    UINT br = 0;
    uint8_t flags = 0;

    // Read up to CHUNK_SIZE into the data area of tx_buf
    FRESULT res = f_read(&send_file, tx_buf + HEADER_SIZE, CHUNK_SIZE, &br);

    if (res != FR_OK) {
        br = 0;
        flags |= FLAG_EOF;
    } else {
        // If fewer than CHUNK_SIZE were read, we’re at EOF
        if (br < CHUNK_SIZE) {
            flags |= FLAG_EOF;
        } else if (br < CHUNK_SIZE || f_eof(&send_file)) {
            // Full chunk read; check if we just reached EOF exactly at a multiple of CHUNK_SIZE
            flags |= FLAG_EOF;
        }
    }

    // Zero pad remainder to keep fixed transfer length stable (optional but tidy)
    if (br < CHUNK_SIZE) {
        memset(tx_buf + HEADER_SIZE + br, 0, CHUNK_SIZE - br);
    }

    // Fill header
    tx_buf[0] = (uint8_t)(br & 0xFF);
    tx_buf[1] = (uint8_t)((br >> 8) & 0xFF);
    tx_buf[2] = flags;

    *flags_out = flags;

    if (flags & FLAG_EOF) {
        printf("Slave: EOF chunk prepared, fptr=%lu, fsize=%lu\n",
           (unsigned long)f_tell(&send_file),
           (unsigned long)f_size(&send_file));
    }
       
    return (int)br;
}

int main() {
    stdio_init_all();
    gpio_init(25);
    gpio_set_dir(25, GPIO_OUT);

    // Initialize I2C slave FIRST so the node immediately responds to Pi probes upon boot!
    printf("Initializing I2C slave...\n");
    i2c_slave_setup();

    init_sensor();
    sleep_ms(50);
    spi_write_register(REG_RESET, VAL_RESET);
    sleep_ms(50);
    set_measure_range(RANGE_10G);
    set_odr(READ_SPEED_500);

    fr = f_mount(&fs, "0:", 1);
    if (fr != FR_OK) {
        printf("Warning: Failed to mount filesystem: %d\n", fr);
        // Blink LED error indicator in non-blocking fashion
    }

    init_crc_dma();
    multicore_launch_core1(core1_main);

    while (true) {
        if (command_pending) {
            uint32_t irq_state = save_and_disable_interrupts();
            uint8_t command = pending_command;
            command_pending = false;
            restore_interrupts(irq_state);
            handle_command(command);
        }

        if (measurement_enabled && data_ready()) {
            uint64_t sample_rtc_us = rtc_timestamp();

            int32_t x = read_axis(XDATA3, XDATA2, XDATA1);
            int32_t y = read_axis(YDATA3, YDATA2, YDATA1);
            int32_t z = read_axis(ZDATA3, ZDATA2, ZDATA1);

            SensorRecord rec = {
                .rtc_timestamp_us = sample_rtc_us,
                .x = x,
                .y = y,
                .z = z
            };

            if (active_index + sizeof(SensorRecord) >= BUFFER_SIZE) {
                if (!buffer_ready) {
                    char* temp = active_buffer;
                    active_buffer = write_buffer;
                    write_buffer = temp;

                    write_size = active_index;
                    active_index = 0;
                    buffer_ready = true;
                } else {
                    sleep_ms(1);
                    continue;
                }
            }
            memcpy(active_buffer + active_index, &rec, sizeof(SensorRecord));
            active_index += sizeof(SensorRecord);

            sleep_ms(1);
        }

        tight_loop_contents();
    }
}
