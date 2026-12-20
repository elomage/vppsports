#include <stdio.h>
#include <stdint.h>
#include "pico/stdlib.h"
#include "hardware/spi.h"
#include "ads1220.hpp"

// Exact same pins and ADS1220 config as prototype ADS1220_joystick.cpp
#define SPI_ADC           spi0
#define MISO_PIN          4
#define MOSI_PIN          3
#define SCK_PIN           2
#define CS_PIN            7
#define DRDY_PIN          6

#define ADC_SPI_FREQ      1000000
#define ADC_SPI_MODE      1
#define ADC_BITS_TRANSFER 8

#define ADC_GAIN          ADS1220_REG::Config0::GAIN_64
#define ADC_PGA_BYPASS    false
#define ADC_DATA_RATE     ADS1220_REG::Config1::DR_1000SPS
#define ADC_MODE          ADS1220_REG::Config1::MODE_TURBO
#define ADC_CONV_MODE     true
#define ADC_TEMP_MODE     false
#define ADC_BURNOUT       false
#define ADC_VREF          ADS1220_REG::Config2::VREF_AVDD_AVSS
#define ADC_FIR           ADS1220_REG::Config2::FIR_NONE
#define ADC_PSW           false
#define ADC_IDAC          ADS1220_REG::Config2::IDAC_OFF

#define TWO_SECONDS 2000000
#define EIGHT_SECONDS 8000000

using namespace ADS1220_REG;

static inline int32_t i32_abs(int32_t v) { return v < 0 ? -v : v; }

struct CalData {
    int32_t zero1 = 0, zero2 = 0;
    int32_t peak1 = 1, peak2 = 1;
    int32_t min1 = 0, max1 = 0;
    int32_t min2 = 0, max2 = 0;
};

static ADS1220 *adc = nullptr;
static CalData cal;

static void read_both(int32_t &r1, int32_t &r2)
{
    adc->writeRegister(CONFIG0, Config0::pack(Config0::MUX_AIN0_AIN1, ADC_GAIN, ADC_PGA_BYPASS));
    while (!adc->isDataReady(false)) { tight_loop_contents(); }
    r1 = adc->readDataRaw(false);

    adc->writeRegister(CONFIG0, Config0::pack(Config0::MUX_AIN2_AIN3, ADC_GAIN, ADC_PGA_BYPASS));
    while (!adc->isDataReady(false)) { tight_loop_contents(); }
    r2 = adc->readDataRaw(false);
}

static int8_t map_axis(int32_t raw, int32_t zero, int32_t peak)
{
    int32_t v = (int32_t)((int64_t)(raw - zero) * 127 / peak);
    if (v < 0) v = 0;
    if (v > 127) v = 127;
    return (int8_t)v;
}

static void run_calibration()
{
    adc->start();
    int64_t sum1 = 0, sum2 = 0;
    int32_t cnt1 = 0, cnt2 = 0;
    int32_t min1 = 2147483647, max1 = -2147483648;
    int32_t min2 = 2147483647, max2 = -2147483648;

    printf("CAL_ZERO\n");
    stdio_flush();
    uint64_t t0 = time_us_64();
    while ((time_us_64() - t0) < TWO_SECONDS)
    {
        int32_t r1, r2;
        read_both(r1, r2);
        if (r1 != 1) {
            sum1 += r1; cnt1++;
            if (r1 < min1) min1 = r1;
            if (r1 > max1) max1 = r1;
        }
        if (r2 != 1) {
            sum2 += r2; cnt2++;
            if (r2 < min2) min2 = r2;
            if (r2 > max2) max2 = r2;
        }
    }

    cal.zero1 = (cnt1 > 0) ? (int32_t)(sum1 / cnt1) : 0;
    cal.zero2 = (cnt2 > 0) ? (int32_t)(sum2 / cnt2) : 0;
    cal.peak1 = 1;
    cal.peak2 = 1;

    printf("CAL_PRESS\n");
    stdio_flush();
    t0 = time_us_64();
    while ((time_us_64() - t0) < EIGHT_SECONDS)
    {
        int32_t r1, r2;
        read_both(r1, r2);
        if (r1 != 1) {
            if (r1 < min1) min1 = r1;
            if (r1 > max1) max1 = r1;
            int32_t d1 = r1 - cal.zero1;
            if (i32_abs(d1) > i32_abs(cal.peak1)) cal.peak1 = d1;
        }
        if (r2 != 1) {
            if (r2 < min2) min2 = r2;
            if (r2 > max2) max2 = r2;
            int32_t d2 = r2 - cal.zero2;
            if (i32_abs(d2) > i32_abs(cal.peak2)) cal.peak2 = d2;
        }
    }

    cal.min1 = min1; cal.max1 = max1;
    cal.min2 = min2; cal.max2 = max2;

    printf("CAL_DONE,%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld\n",
           (long)cal.zero1, (long)cal.peak1, (long)cal.min1, (long)cal.max1,
           (long)cal.zero2, (long)cal.peak2, (long)cal.min2, (long)cal.max2);
    stdio_flush();
}

int main()
{
    stdio_init_all();
    sleep_ms(1500);

    gpio_set_function(MISO_PIN, GPIO_FUNC_SPI);
    gpio_set_function(MOSI_PIN, GPIO_FUNC_SPI);
    gpio_set_function(SCK_PIN, GPIO_FUNC_SPI);

    adc = new ADS1220(SPI_ADC, CS_PIN, DRDY_PIN);
    adc->init(ADC_SPI_FREQ, ADC_SPI_MODE, ADC_BITS_TRANSFER);
    adc->reset();
    sleep_ms(50);

    adc->writeRegister(CONFIG0, Config0::pack(Config0::MUX_AIN0_AIN1, ADC_GAIN, ADC_PGA_BYPASS));
    adc->writeRegister(CONFIG1, Config1::pack(ADC_DATA_RATE, ADC_MODE, ADC_CONV_MODE, ADC_TEMP_MODE, ADC_BURNOUT));
    adc->writeRegister(CONFIG2, Config2::pack(ADC_VREF, ADC_FIR, ADC_PSW, ADC_IDAC));
    sleep_ms(50);

    bool streaming = false;
    printf("M2_READY\n");
    stdio_flush();

    while (true)
    {
        int ch = getchar_timeout_us(0);
        if (ch == 'C' || ch == 'c') {
            streaming = false;
            run_calibration();
        } else if (ch == 'S' || ch == 's') {
            adc->start();
            streaming = true;
            printf("STREAM_START\n");
            stdio_flush();
        } else if (ch == 'X' || ch == 'x') {
            streaming = false;
            adc->powerDown();
            printf("STREAM_STOP\n");
            stdio_flush();
        }

        if (streaming) {
            int32_t r1, r2;
            read_both(r1, r2);
            if (r1 != 1 && r2 != 1) {
                int8_t ax = map_axis(r1, cal.zero1, cal.peak1);
                int8_t ay = map_axis(r2, cal.zero2, cal.peak2);
                printf("D,%llu,%ld,%ld,%d,%d\n",
                       (unsigned long long)time_us_64(),
                       (long)r1, (long)r2, (int)ax, (int)ay);
            }
        } else {
            tight_loop_contents();
        }
    }
}