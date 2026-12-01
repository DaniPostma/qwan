cmake_minimum_required(VERSION 3.16)
project(qwan_consumer LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# After `make install` (or `cmake --install`), this finds qwan-config.cmake.
find_package(qwan CONFIG REQUIRED)

add_executable(consumer main.cpp)
target_link_libraries(consumer PRIVATE qwan::qwan)
