# Generated Cmake Pico project file

cmake_minimum_required(VERSION 3.13)

set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# Initialise pico_sdk from installed location
# (note this can come from environment, CMake cache etc)

# == DO NOT EDIT THE FOLLOWING LINES for the Raspberry Pi Pico VS Code Extension to work ==
if(WIN32)
    set(USERHOME $ENV{USERPROFILE})
else()
    set(USERHOME $ENV{HOME})
endif()
set(sdkVersion 2.1.1)
set(toolchainVersion 14_2_Rel1)
set(picotoolVersion 2.1.1)
set(picoVscode ${USERHOME}/.pico-sdk/cmake/pico-vscode.cmake)
if (EXISTS ${picoVscode})
    include(${picoVscode})
endif()
# ====================================================================================
set(PICO_BOARD pico CACHE STRING "Board type")

# Pull in Raspberry Pi Pico SDK (must be before project)
include(pico_sdk_import.cmake)

project(SlaveNode C CXX ASM)

# Initialise the Raspberry Pi Pico SDK
pico_sdk_init()

# Add executable. Default name is the project name, version 0.1

add_executable(SlaveNode
    SlaveNode.cpp 
)

pico_set_program_name(SlaveNode "SlaveNode")
pico_set_program_version(SlaveNode "0.1")

# Modify the below lines to enable/disable output over UART/USB
pico_enable_stdio_uart(SlaveNode 0)
pico_enable_stdio_usb(SlaveNode 1)

# Add sd lirbary
add_subdirectory(lib/no-OS-FatFS-SD-SPI-RPi-Pico/FatFS_SPI build)

# Add the standard library to the build
target_link_libraries(SlaveNode
        pico_stdlib
        hardware_i2c
        hardware_spi
        hardware_dma
        pico_i2c_slave
        FatFs_SPI
        pico_multicore)

# Add the standard include files to the build
target_include_directories(SlaveNode PRIVATE
        ${CMAKE_CURRENT_LIST_DIR}
)

pico_add_extra_outputs(SlaveNode)

# Optional starter or a copy customized for another sensor. Existing target is unchanged.
set(SLAVE_TEMPLATE_DIR "" CACHE PATH "Sensor slave directory (e.g. templates/slave_node)")
if(SLAVE_TEMPLATE_DIR)
    get_filename_component(slave_template_path "${SLAVE_TEMPLATE_DIR}" ABSOLUTE
                           BASE_DIR "${CMAKE_CURRENT_LIST_DIR}")
    add_subdirectory("${slave_template_path}" "${CMAKE_BINARY_DIR}/sensor_template")
endif()

