# BusLink firmware for STM32F105RB.
#   cmake -S firmware -B build/fw -G Ninja -DCMAKE_TOOLCHAIN_FILE=cmake/arm-none-eabi.cmake -DCMAKE_BUILD_TYPE=MinSizeRel
#   cmake --build build/fw
cmake_minimum_required(VERSION 3.16)
project(buslink_fw C)

set(CPU_FLAGS -mcpu=cortex-m3 -mthumb)
add_subdirectory(protocol)
target_compile_options(bl_protocol PRIVATE ${CPU_FLAGS} -ffunction-sections -fdata-sections)

add_executable(buslink.elf
  src/startup.c src/system.c src/usb_cdc.c src/can.c src/can_timing.c src/lin.c src/main.c)
target_link_libraries(buslink.elf PRIVATE bl_protocol)
target_compile_options(buslink.elf PRIVATE ${CPU_FLAGS} -std=c11 -Wall -Wextra -Wshadow
  -ffunction-sections -fdata-sections -fno-common)
target_link_options(buslink.elf PRIVATE ${CPU_FLAGS} -nostartfiles --specs=nano.specs --specs=nosys.specs
  -T${CMAKE_CURRENT_SOURCE_DIR}/stm32f105rb.ld -Wl,--gc-sections -Wl,-Map=buslink.map -Wl,--print-memory-usage)

add_custom_command(TARGET buslink.elf POST_BUILD
  COMMAND ${CMAKE_OBJCOPY} -O ihex buslink.elf buslink.hex
  COMMAND ${CMAKE_OBJCOPY} -O binary buslink.elf buslink.bin
  COMMAND ${CMAKE_SIZE} buslink.elf)
