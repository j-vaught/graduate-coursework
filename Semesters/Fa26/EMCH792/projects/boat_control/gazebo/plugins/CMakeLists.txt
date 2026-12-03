cmake_minimum_required(VERSION 3.16)
project(BlueBoatCoursePlugins LANGUAGES CXX)
find_package(gz-sim8 REQUIRED)
find_package(gz-transport13 REQUIRED)

add_library(OpenLoopThrust SHARED OpenLoopThrust.cc)
target_compile_features(OpenLoopThrust PRIVATE cxx_std_17)
target_link_libraries(OpenLoopThrust PRIVATE gz-sim8::gz-sim8 gz-transport13::gz-transport13)

add_library(StateRecorder SHARED StateRecorder.cc)
target_compile_features(StateRecorder PRIVATE cxx_std_17)
target_link_libraries(StateRecorder PRIVATE gz-sim8::gz-sim8)

add_subdirectory(../vendor/vrx ${CMAKE_BINARY_DIR}/vrx)
