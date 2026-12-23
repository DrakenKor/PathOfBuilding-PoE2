# vcpkg triplet for the native host. Same as stock arm64-osx, except:
#  - ANGLE is a shared library: GLFW finds it at run time with
#    dlopen("libEGL.dylib"), so a static ANGLE leaves no GL at all.
#  - The deployment target matches CMakeLists.txt, so no object needs a newer
#    macOS than the app claims.
#  - Release only: nothing here uses the debug libraries.
set(VCPKG_TARGET_ARCHITECTURE arm64)
set(VCPKG_CRT_LINKAGE dynamic)
set(VCPKG_LIBRARY_LINKAGE static)
set(VCPKG_BUILD_TYPE release)

set(VCPKG_CMAKE_SYSTEM_NAME Darwin)
set(VCPKG_OSX_ARCHITECTURES arm64)
set(VCPKG_OSX_DEPLOYMENT_TARGET "13.3")

if(PORT STREQUAL "angle")
    set(VCPKG_LIBRARY_LINKAGE dynamic)
endif()
