#ifndef SLAVENODE_H
#define SLAVENODE_H

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "hardware/spi.h"
#include "hardware/uart.h"
#include "pico/stdlib.h"
#include <vector>
#include "ff.h"
#include "pico/time.h"
#include "diskio.h"
#include "rtc.h"
#include "f_util.h"
#include "hw_config.h"
#include "sd_card.h"
#include "hw_config.c"
#include "pico/multicore.h"
#include "hardware/i2c.h"
#include "hardware/sync.h"
#include "pico/i2c_slave.h"
#include <vector>
#include <string>

// I2C setup
#define I2C_SLAVE i2c0
#define I2C_IRQ I2C0_IRQ
#define SDA_PIN 0
#define SCL_PIN 1
#define I2C_SLAVE_ADDRESS 0x13
#define I2C_BAUD_RATE 400000

char uart_cmd[64];
int uart_index = 0;

extern std::vector<std::string> filelist;
size_t current_file_index = 0;
FIL send_file;
bool file_opened = false;

#define CHUNK_SIZE      256
#define MAX_FILENAME    64
#define BUFFER_SIZE     2048

// Command codes
#define CMD_START       0x01
#define CMD_STOP        0x02
#define CMD_SEND_DATA   0x03
#define CMD_NEXT_FILE   0x04  // Master: "Send me the next filename"
#define CMD_GET_FILE    0x05  // Master: "Open this file and prep to send"
#define CMD_GET_CHUNK   0x06  // Master: "Send me the next chunk"
#define CMD_DONE        0x07  // Slave: "All done"
#define CMD_ACK         0x08  // Used if you want explicit ack
#define CMD_SET_TIME    0x09  // Followed by uint64_t RTC microseconds, little-endian

// SPI setup for ADXL357 sensor
#define SPI_PORT spi0
#define PIN_MISO 16
#define PIN_MOSI 19
#define PIN_SCK  18
#define PIN_CS   17

// ADXL357 registers
#define REG_DEVID_AD     0x00
#define REG_DEVID_MST    0x01
#define REG_PARTID       0x02
#define REG_REVID        0x03
#define REG_STATUS       0x04
#define REG_FIFO_SAMPLES 0x29
#define REG_RANGE        0x2C
#define REG_POWER_CTL    0x2D
#define REG_RESET        0x2F
#define REG_FILTER       0x28

#define XDATA3 0x08
#define XDATA2 0x09
#define XDATA1 0x0A
#define YDATA3 0x0B
#define YDATA2 0x0C
#define YDATA1 0x0D
#define ZDATA3 0x0E
#define ZDATA2 0x0F
#define ZDATA1 0x10

// Device values
#define VAL_RESET       0x52
#define DATA_READY_MASK 0x01

// Sensitivity
#define SENSITIVITY_X 19.5
#define SENSITIVITY_Y 19.5
#define SENSITIVITY_Z 19.5

#define DEVID_AD     0xAD
#define DEVID_MST    0x1D
#define RANGE_10G    0x01
#define RANGE_20G    0x02
#define RANGE_40G    0x03
#define MEASURE_MODE 0x00

#define READ_SPEED_4000 0x00
#define READ_SPEED_2000 0x01
#define READ_SPEED_1000 0x02
#define READ_SPEED_500  0x03
#define READ_SPEED_250  0x04

volatile bool measurement_enabled = false;

#pragma pack(push, 1)
struct SensorRecord {
    uint64_t rtc_timestamp_us; // RTC calendar microseconds since 1970-01-01; 0 if unsynced
    int32_t x;
    int32_t y;
    int32_t z;
};
#pragma pack(pop)
static_assert(sizeof(SensorRecord) == 20, "Unexpected binary log record size");

char buffer1[BUFFER_SIZE];
char buffer2[BUFFER_SIZE];

char* volatile active_buffer = buffer1;
char* volatile write_buffer = buffer2;
volatile int active_index = 0;
volatile int write_size = 0;
volatile bool buffer_ready = false;

int counter_filename = 1;
char filename[32];
FRESULT fr;
FATFS fs;
FIL file;

DIR dir;
FILINFO fno;
FRESULT res;

uint8_t chunk[CHUNK_SIZE];

#define HEADER_SIZE 3
#define CRC_SIZE    4
#define CRC_OFFSET (HEADER_SIZE + CHUNK_SIZE)
#define PACKET_SIZE (CRC_OFFSET + CRC_SIZE)
#define FLAG_EOF    0x01

volatile bool command_pending = false;
volatile uint8_t pending_command = 0;
volatile bool tx_buffer_ready = false;
volatile size_t tx_length = 0;
volatile size_t tx_index = 0;
uint8_t tx_buffer[PACKET_SIZE];

static inline bool file_is_at_eof(FIL *fp) {
    // FatFs provides f_tell/f_size
    return f_tell(fp) >= f_size(fp);
}

#endif

