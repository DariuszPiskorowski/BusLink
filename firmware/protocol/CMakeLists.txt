# Portable protocol core. The firmware links bl_protocol; on the host it builds the unit test:
#   cmake -S firmware/protocol -B build/proto && cmake --build build/proto && ctest --test-dir build/proto
cmake_minimum_required(VERSION 3.16)
project(bl_protocol C)

add_library(bl_protocol STATIC crc16.c cobs.c proto.c)
target_include_directories(bl_protocol PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_features(bl_protocol PUBLIC c_std_11)
target_compile_options(bl_protocol PRIVATE -Wall -Wextra -Wpedantic)

if(NOT CMAKE_CROSSCOMPILING)
  find_package(Python3 REQUIRED COMPONENTS Interpreter)
  set(VECTORS_JSON ${CMAKE_CURRENT_SOURCE_DIR}/../../protocol/vectors.json)
  set(VECTORS_H ${CMAKE_CURRENT_BINARY_DIR}/vectors.h)
  add_custom_command(OUTPUT ${VECTORS_H}
    COMMAND Python3::Interpreter ${CMAKE_CURRENT_SOURCE_DIR}/test/gen_vectors_h.py ${VECTORS_JSON} ${VECTORS_H}
    DEPENDS ${VECTORS_JSON} test/gen_vectors_h.py)
  add_executable(test_proto test/test_proto.c ${VECTORS_H})
  target_include_directories(test_proto PRIVATE ${CMAKE_CURRENT_BINARY_DIR})
  target_link_libraries(test_proto PRIVATE bl_protocol)
  enable_testing()
  add_test(NAME protocol_vectors COMMAND test_proto)

  # Production CAN_OPEN gating (firmware/src/can_timing.c, no MMIO) and fixed-length command checks.
  add_executable(test_can_open test/test_can_open.c ${CMAKE_CURRENT_SOURCE_DIR}/../src/can_timing.c)
  target_link_libraries(test_can_open PRIVATE bl_protocol)
  target_compile_options(test_can_open PRIVATE -Wall -Wextra -Wpedantic)
  add_test(NAME can_open_gating COMMAND test_can_open)
endif()
