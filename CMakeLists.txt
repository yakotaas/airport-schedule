cmake_minimum_required(VERSION 3.20)
project(AirportServer)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

include(FetchContent)

FetchContent_Declare(
    httplib
    GIT_REPOSITORY https://github.com/yhirose/cpp-httplib.git
    GIT_TAG v0.18.3
)

FetchContent_Declare(
    json
    GIT_REPOSITORY https://github.com/nlohmann/json.git
    GIT_TAG v3.12.0
)

FetchContent_MakeAvailable(httplib json)

find_package(PostgreSQL REQUIRED)
find_package(CURL REQUIRED)

add_executable(AirportServer main.cpp airport.cpp)
configure_file(openapi.yaml openapi.yaml COPYONLY)

target_link_libraries(AirportServer PRIVATE
    PostgreSQL::PostgreSQL
    CURL::libcurl
    httplib::httplib
    nlohmann_json::nlohmann_json
)

if(WIN32)
    target_compile_definitions(AirportServer PRIVATE
        _WIN32_WINNT=0x0A00
        WIN32_LEAN_AND_MEAN
        NOMINMAX
    )
endif()