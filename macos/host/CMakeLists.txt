# Native macOS host for Path of Building (PoE2): the launcher, the SimpleGraphic
# engine and the Lua C modules, installed as an .app skeleton with no Lua in it.
# macos/bin/package adds the Lua tree, so a PoB release does not recompile this.
#
#   cmake -B <build> -S macos/host -G Ninja -DSIMPLEGRAPHIC_DIR=<checkout>
#
# Use macos/bin/build-host, which fetches the engine pinned in engine.pin.
cmake_minimum_required(VERSION 3.21)

set(SIMPLEGRAPHIC_DIR "" CACHE PATH "Checkout of the engine named in engine.pin")
if(NOT EXISTS "${SIMPLEGRAPHIC_DIR}/vcpkg.json")
    message(FATAL_ERROR "Set SIMPLEGRAPHIC_DIR to a SimpleGraphic checkout")
endif()

set(VCPKG_OVERLAY_TRIPLETS "${CMAKE_CURRENT_SOURCE_DIR}/triplets" CACHE STRING "")
set(VCPKG_TARGET_TRIPLET "arm64-osx-pob" CACHE STRING "")
set(VCPKG_HOST_TRIPLET "arm64-osx-pob" CACHE STRING "")
set(VCPKG_MANIFEST_DIR "${SIMPLEGRAPHIC_DIR}" CACHE PATH "")
set(CMAKE_TOOLCHAIN_FILE
    "${SIMPLEGRAPHIC_DIR}/vcpkg/scripts/buildsystems/vcpkg.cmake" CACHE FILEPATH "")
# The engine is C++23; libc++ needs macOS 13.3 for parts of it.
set(CMAKE_OSX_DEPLOYMENT_TARGET "13.3" CACHE STRING "")
if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "" FORCE)
endif()

project(PathOfBuilding-PoE2-Host C CXX)

set(POB_BUNDLE_NAME "Path of Building PoE2")
set(POB_BIN_DEST "${POB_BUNDLE_NAME}.app/Contents/MacOS")
set(POB_RES_DEST "${POB_BUNDLE_NAME}.app/Contents/Resources")

add_subdirectory("${SIMPLEGRAPHIC_DIR}" SimpleGraphic)

set_source_files_properties(AppIcon.icns PROPERTIES MACOSX_PACKAGE_LOCATION Resources)
add_executable(PathOfBuilding MACOSX_BUNDLE launcher.cpp AppIcon.icns)
target_compile_features(PathOfBuilding PRIVATE cxx_std_17)
target_link_libraries(PathOfBuilding PRIVATE "-framework CoreFoundation")
set_target_properties(PathOfBuilding PROPERTIES
    OUTPUT_NAME "${POB_BUNDLE_NAME}"
    MACOSX_BUNDLE_INFO_PLIST "${CMAKE_CURRENT_SOURCE_DIR}/Info.plist.in"
)
install(TARGETS PathOfBuilding BUNDLE DESTINATION ".")

# vcpkg calls the ANGLE dylibs liblibEGL_angle/liblibGLESv2_angle; the launcher
# and GLFW look for libEGL/libGLESv2.
install(CODE "
    set(_bd \"\${CMAKE_INSTALL_PREFIX}/${POB_BIN_DEST}\")
    foreach(_n EGL GLESv2)
        if(EXISTS \"\${_bd}/liblib\${_n}_angle.dylib\")
            file(RENAME \"\${_bd}/liblib\${_n}_angle.dylib\" \"\${_bd}/lib\${_n}.dylib\")
            execute_process(COMMAND install_name_tool -id @rpath/lib\${_n}.dylib
                \"\${_bd}/lib\${_n}.dylib\" COMMAND_ERROR_IS_FATAL ANY)
        endif()
        if(NOT EXISTS \"\${_bd}/lib\${_n}.dylib\")
            message(FATAL_ERROR \"lib\${_n}.dylib was not installed: ANGLE must be built shared\")
        endif()
    endforeach()
    file(GLOB _dylibs \"\${_bd}/*.dylib\")
    foreach(_d IN LISTS _dylibs)
        foreach(_n EGL GLESv2)
            execute_process(COMMAND install_name_tool -change
                @rpath/liblib\${_n}_angle.dylib @rpath/lib\${_n}.dylib \"\${_d}\" ERROR_QUIET)
        endforeach()
    endforeach()
")
