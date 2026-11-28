cmake_minimum_required(VERSION 3.16)
project(qwan VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

include(GNUInstallDirs)
include(CMakePackageConfigHelpers)

option(QWAN_BUILD_EXAMPLES "Build the embedding example" ON)

# The dependency: link this into any program that consumes .qbin.
add_library(qwan STATIC src/qwan_runtime.cpp src/qwan_neural.cpp)
add_library(qwan::qwan ALIAS qwan)
target_include_directories(qwan PUBLIC
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/third_party/onnxruntime/include>
    $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>)
target_link_libraries(qwan PUBLIC m ${CMAKE_DL_LIBS})
target_compile_options(qwan PRIVATE -Wall -Wextra)

# The headless dataset -> .qbin compiler.
add_executable(qwan_compile tools/qwan_compile.cpp tools/qwan_compile_cli.cpp)
set_target_properties(qwan_compile PROPERTIES OUTPUT_NAME qwan-compile)
target_link_libraries(qwan_compile PRIVATE qwan)
target_compile_options(qwan_compile PRIVATE -Wall -Wextra)

# The NDJSON stdio engine bridge (one connection = one open .qbin bank).
add_executable(qwan_engine_bridge tools/qwan_engine_bridge.cpp)
set_target_properties(qwan_engine_bridge PROPERTIES OUTPUT_NAME qwan-engine-bridge)
target_link_libraries(qwan_engine_bridge PRIVATE qwan)
target_compile_options(qwan_engine_bridge PRIVATE -Wall -Wextra)

if(QWAN_BUILD_EXAMPLES)
  add_executable(qwan_embed examples/embed.cpp)
  target_link_libraries(qwan_embed PRIVATE qwan)
endif()

install(TARGETS qwan qwan_compile qwan_engine_bridge
        RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
        ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR}
        LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR})
install(DIRECTORY include/qwan DESTINATION ${CMAKE_INSTALL_INCLUDEDIR})

# Same package file the Makefile installs, so both install paths behave alike.
set(QWAN_VERSION ${PROJECT_VERSION})
set(QWAN_PREFIX ${CMAKE_INSTALL_PREFIX})
set(QWAN_LIBDIR ${CMAKE_INSTALL_LIBDIR})
configure_file(cmake/qwanConfig.cmake.in
               ${CMAKE_CURRENT_BINARY_DIR}/qwanConfig.cmake @ONLY)
write_basic_package_version_file(
    ${CMAKE_CURRENT_BINARY_DIR}/qwanConfigVersion.cmake
    VERSION ${PROJECT_VERSION}
    COMPATIBILITY SameMajorVersion)

install(FILES
    ${CMAKE_CURRENT_BINARY_DIR}/qwanConfig.cmake
    ${CMAKE_CURRENT_BINARY_DIR}/qwanConfigVersion.cmake
    DESTINATION ${CMAKE_INSTALL_LIBDIR}/cmake/qwan)

enable_testing()
if(EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/dataset)
  add_test(NAME compile_smoke
           COMMAND qwan_compile
                   --dataset ${CMAKE_CURRENT_SOURCE_DIR}/dataset
                   --no-expanded --no-corpus --no-code --limit 25
                   --out ${CMAKE_CURRENT_BINARY_DIR}/smoke.qbin)
endif()
