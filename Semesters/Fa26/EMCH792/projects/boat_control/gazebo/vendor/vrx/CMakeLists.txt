cmake_minimum_required(VERSION 3.16)
project(VrxGazeboPlugins LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# These are the dependencies used by osrf/vrx vrx_gz v3.1.2 (Gazebo Harmonic).
find_package(Eigen3 REQUIRED)
find_package(gz-common5 REQUIRED COMPONENTS graphics)
find_package(gz-math7 REQUIRED)
find_package(gz-msgs10 REQUIRED)
find_package(gz-plugin2 REQUIRED COMPONENTS register)
find_package(gz-rendering8 REQUIRED)
find_package(gz-sensors8 REQUIRED)
find_package(gz-sim8 REQUIRED)
find_package(gz-transport13 REQUIRED)
find_package(gz-utils2 REQUIRED)
find_package(sdformat14 REQUIRED)

add_library(Waves SHARED src/Wavefield.cc)
target_link_libraries(Waves PUBLIC
  gz-common5::gz-common5
  gz-sim8::core
  gz-math7
  Eigen3::Eigen
)

add_library(PolyhedraBuoyancyDrag SHARED
  src/PolyhedraBuoyancyDrag.cc
  src/PolyhedronVolume.cc
  src/ShapeVolume.cc
)
target_link_libraries(PolyhedraBuoyancyDrag PUBLIC
  gz-common5::gz-common5
  gz-sim8::core
  gz-math7
  Waves
)

add_library(WaveVisual SHARED src/WaveVisual.cc)
target_link_libraries(WaveVisual PUBLIC
  gz-sim8::core
  gz-plugin2::gz-plugin2
  gz-rendering8::gz-rendering8
  gz-sensors8::gz-sensors8
  gz-utils2::gz-utils2
  Waves
  Eigen3::Eigen
)
