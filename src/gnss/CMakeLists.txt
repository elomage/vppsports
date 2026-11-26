cmake_minimum_required(VERSION 3.13...3.27)

set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# Pico SDK: -DPICO_SDK_PATH=... or the PICO_SDK_PATH environment variable.
# Fallback: the SDK 2.0.0 install this firmware was developed and tested with.
if(NOT PICO_SDK_PATH AND NOT EXISTS "$ENV{PICO_SDK_PATH}" AND EXISTS "C:/pico/pico-sdk-2.0.0")
    set(PICO_SDK_PATH "C:/pico/pico-sdk-2.0.0")
endif()
# Prebuilt host tools next to that SDK, so the build needs no host C/C++ compiler.
if(NOT pioasm_DIR AND EXISTS "C:/pico/pioasm-install/pioasmConfig.cmake")
    set(pioasm_DIR "C:/pico/pioasm-install")
endif()
if(NOT picotool_DIR AND EXISTS "C:/pico/picotool-2.0.0/picotool/picotoolConfig.cmake")
    set(picotool_DIR "C:/pico/picotool-2.0.0/picotool")
endif()

set(PICO_BOARD pico CACHE STRING "Board type (pico, pico_w, pico2, pico2_w)")

# SDK 2.0.0 has no pico2_w board (added in 2.1.0): use our own header only when the SDK lacks it.
set(_gnss_sdk "${PICO_SDK_PATH}")
if(NOT _gnss_sdk)
    set(_gnss_sdk "$ENV{PICO_SDK_PATH}")
endif()
if(PICO_BOARD STREQUAL "pico2_w" AND NOT EXISTS "${_gnss_sdk}/src/boards/include/boards/pico2_w.h")
    list(APPEND PICO_BOARD_HEADER_DIRS ${CMAKE_CURRENT_LIST_DIR}/config/boards)
endif()

# pico_sdk_import.cmake must be included before project()
include(pico_sdk_import.cmake)

project(gnss_logger C CXX ASM)

# Put built files in one predictable place
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/out)

set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD 17)

# RP2040 only; RP2350 boards (pico2, pico2_w) get their CPU flags from the SDK
if(NOT PICO_BOARD MATCHES "^pico2|rp2350")
    add_compile_options(-mcpu=cortex-m0plus -mthumb)
    add_link_options(-mcpu=cortex-m0plus -mthumb)
endif()

pico_sdk_init()

add_subdirectory(lib/no-OS-FatFS-SD-SDIO-SPI-RPi-Pico/src build_sd)

# Common setup for every firmware: USB stdio, UF2 output, CYW43 (LED) on Pico W boards.
function(gnss_firmware name)
    target_link_libraries(${name} pico_stdlib)
    if(PICO_CYW43_SUPPORTED)
        target_link_libraries(${name} pico_cyw43_arch_none)
    endif()
    pico_enable_stdio_usb(${name} 1)
    pico_enable_stdio_uart(${name} 0)
    pico_add_extra_outputs(${name})
endfunction()

function(gnss_sd_firmware name)
    target_sources(${name} PRIVATE config/hw_config.c)
    target_compile_definitions(${name} PRIVATE USE_PRINTF=1)
    target_link_libraries(${name}
            hardware_uart
            hardware_irq
            hardware_gpio
            hardware_sync
            hardware_spi
            no-OS-FatFS-SD-SDIO-SPI-RPi-Pico
    )
    gnss_firmware(${name})
endfunction()

# ---------- Main: UM982 -> microSD logger + SYNC button (GP14) ----------
add_executable(um982_sd_logger src/um982_sd_logger.cpp)
gnss_sd_firmware(um982_sd_logger)

# ---------- UM982 -> USB raw bridge (for positioning/scripts/capture/capture_um982_usb.py) ----------
add_executable(um982_usb_bridge src/um982_usb_bridge.cpp)
target_link_libraries(um982_usb_bridge hardware_uart hardware_irq hardware_gpio hardware_sync)
gnss_firmware(um982_usb_bridge)

# ---------- SD card tests ----------
add_executable(sd_write_test tests/sd_write_test.cpp)
gnss_sd_firmware(sd_write_test)

add_executable(sd_stress_test tests/sd_stress_test.cpp)
gnss_sd_firmware(sd_stress_test)

add_executable(sd_debug_text_logger tests/sd_debug_text_logger.cpp)
gnss_sd_firmware(sd_debug_text_logger)
