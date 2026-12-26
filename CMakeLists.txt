cmake_minimum_required(VERSION 3.16)
project(qwan VERSION 2.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

include(GNUInstallDirs)
include(CMakePackageConfigHelpers)

find_package(Threads REQUIRED)

option(QWAN_BUILD_EXAMPLES "Build bundled examples when present" ON)

# Library sources: format, tokenizer, compiler modules, runtime kernels/training.
file(GLOB_RECURSE QWAN_LIB_SOURCES CONFIGURE_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/src/qbin/*.cpp"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/tokenizer/*.cpp"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/compiler/frontend/*.cpp"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/compiler/ir/*.cpp"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/compiler/backend/*.cpp"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/runtime/dense/*.cpp"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/runtime/ops/*.cpp"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/runtime/attention/*.cpp"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/runtime/loader/*.cpp"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/train/*.cpp")
list(FILTER QWAN_LIB_SOURCES EXCLUDE REGEX "/main\\.cpp$|_main\\.cpp$")

if(NOT QWAN_LIB_SOURCES)
  message(WARNING "QWAN library sources are not present yet under src/; "
                  "add them before configuring the build.")
endif()

add_library(qwan STATIC ${QWAN_LIB_SOURCES})
add_library(qwan::qwan ALIAS qwan)
target_include_directories(qwan PUBLIC
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
    $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>)
target_link_libraries(qwan PUBLIC Threads::Threads)
target_compile_options(qwan PRIVATE -Wall -Wextra -pthread)

# Headless compiler: src/compiler entry point + library modules.
file(GLOB_RECURSE QWAN_COMPILER_SOURCES CONFIGURE_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/src/compiler/*.cpp")
list(FILTER QWAN_COMPILER_SOURCES INCLUDE REGEX "/main\\.cpp$|_main\\.cpp$")
if(QWAN_COMPILER_SOURCES)
  add_executable(qwan_compile ${QWAN_COMPILER_SOURCES})
  set_target_properties(qwan_compile PROPERTIES OUTPUT_NAME qwan-compile)
  target_link_libraries(qwan_compile PRIVATE qwan)
  target_compile_options(qwan_compile PRIVATE -Wall -Wextra -pthread)
endif()

# Runtime bridge / CLI: qwan-run.
file(GLOB_RECURSE QWAN_RUN_SOURCES CONFIGURE_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/src/runtime/*.cpp")
list(FILTER QWAN_RUN_SOURCES INCLUDE REGEX "/main\\.cpp$|_main\\.cpp$|/(cli|bridge)/")
if(QWAN_RUN_SOURCES)
  add_executable(qwan_run ${QWAN_RUN_SOURCES})
  set_target_properties(qwan_run PROPERTIES OUTPUT_NAME qwan-run)
  target_link_libraries(qwan_run PRIVATE qwan)
  target_compile_options(qwan_run PRIVATE -Wall -Wextra -pthread)
endif()

if(QWAN_BUILD_EXAMPLES AND EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/examples/embed.cpp")
  add_executable(qwan_embed examples/embed.cpp)
  target_link_libraries(qwan_embed PRIVATE qwan)
endif()

set(QWAN_INSTALL_TARGETS qwan)
if(TARGET qwan_compile)
  list(APPEND QWAN_INSTALL_TARGETS qwan_compile)
endif()
if(TARGET qwan_run)
  list(APPEND QWAN_INSTALL_TARGETS qwan_run)
endif()
install(TARGETS ${QWAN_INSTALL_TARGETS}
        RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
        ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR}
        LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR})
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/include/qbin")
  install(DIRECTORY include/qbin DESTINATION ${CMAKE_INSTALL_INCLUDEDIR})
endif()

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
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/tests/smoke.sh")
  add_test(NAME smoke COMMAND tests/smoke.sh)
endif()
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/dataset" AND TARGET qwan_compile)
  add_test(NAME compile_smoke
           COMMAND qwan_compile
                   --dataset ${CMAKE_CURRENT_SOURCE_DIR}/dataset
                   --out ${CMAKE_CURRENT_BINARY_DIR}/smoke.qbin)
endif()
