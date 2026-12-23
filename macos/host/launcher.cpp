// macOS launcher for Path of Building (PoE2).
//
// PoB updates itself by rewriting its own Lua files. A signed .app must never
// change, so the bundle only carries a pristine copy of the tree and the live
// one is kept, writable, in
//
//   ~/Library/Application Support/PathOfBuildingPoE2-Mac/
//       src/              the tree PoB runs from and updates
//       .bundle_version   Resources/version.txt of the bundle src came from
//
// Launching a different version of the .app replaces src with that bundle's
// tree. Builds and settings are elsewhere ("Path of Building (PoE2)") and are
// never touched.
//
// Derived from PathOfBuilding-Mac by Steven Schmid (MIT, see macos/LICENSE).

#include <copyfile.h>
#include <dlfcn.h>
#include <mach-o/dyld.h>
#include <pwd.h>
#include <unistd.h>

#include <CoreFoundation/CoreFoundation.h>

#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <string>

namespace fs = std::filesystem;

[[noreturn]] static void Die(const std::string& message)
{
    std::fprintf(stderr, "Path of Building: %s\n", message.c_str());
    CFStringRef text = CFStringCreateWithCString(nullptr, message.c_str(), kCFStringEncodingUTF8);
    CFUserNotificationDisplayAlert(0, kCFUserNotificationStopAlertLevel, nullptr, nullptr, nullptr,
        CFSTR("Path of Building could not start"), text, nullptr, nullptr, nullptr, nullptr);
    std::exit(1);
}

static fs::path ExecutableDir()
{
    std::string buffer(4096, '\0');
    uint32_t size = static_cast<uint32_t>(buffer.size());
    if (_NSGetExecutablePath(buffer.data(), &size) != 0) Die("the path to the app is too long");
    return fs::canonical(buffer.c_str()).parent_path();
}

static fs::path HomeDir()
{
    if (const char* home = std::getenv("HOME"); home && *home) return home;
    if (const passwd* pw = getpwuid(getuid()); pw && pw->pw_dir) return pw->pw_dir;
    Die("cannot find your home folder");
}

static std::string ReadText(const fs::path& path)
{
    std::ifstream f(path);
    std::string text{std::istreambuf_iterator<char>(f), {}};
    while (!text.empty() && std::isspace(static_cast<unsigned char>(text.back()))) text.pop_back();
    return text;
}

// COPYFILE_CLONE makes this instant and free of disk space when the app and the
// home folder share an APFS volume; elsewhere it falls back to a real copy.
static void CopyTree(const fs::path& from, const fs::path& to)
{
    if (copyfile(from.c_str(), to.c_str(), nullptr, COPYFILE_ALL | COPYFILE_RECURSIVE | COPYFILE_CLONE) != 0)
        Die("cannot copy its files to " + to.string() + ": " + std::strerror(errno));
}

static void RefreshSource(const fs::path& resources, const fs::path& root)
{
    const fs::path src = root / "src", staged = root / "src.new", marker = root / ".bundle_version";
    const std::string wanted = ReadText(resources / "version.txt");
    if (!fs::exists(src / "Launch.lua") || ReadText(marker) != wanted) {
        // Staged, with the marker written last, so that an interrupted copy is
        // started again on the next launch instead of being run half done.
        fs::remove_all(staged);
        CopyTree(resources / "src", staged);
        fs::remove(marker);
        fs::remove_all(src);
        fs::rename(staged, src);
        std::ofstream(marker) << wanted << '\n';
        if (ReadText(marker) != wanted) Die("cannot write to " + root.string());
    }
    // Ours, not in the update manifest, so it always comes from the bundle.
    fs::copy_file(resources / "mac_entry.lua", src / "mac_entry.lua", fs::copy_options::overwrite_existing);
}

static void* Load(const fs::path& dylib)
{
    void* handle = dlopen(dylib.c_str(), RTLD_LAZY | RTLD_GLOBAL);
    if (!handle) Die(dlerror());
    return handle;
}

static int Run()
{
    const fs::path bin = ExecutableDir();
    const fs::path resources = fs::canonical(bin / ".." / "Resources");
    const fs::path root = HomeDir() / "Library/Application Support/PathOfBuildingPoE2-Mac";
    const fs::path src = root / "src";
    fs::create_directories(root);
    RefreshSource(resources, root);

    // Where the engine looks for SimpleGraphic/Fonts: the live tree, so that
    // updates reach the fonts too.
    setenv("SG_BASE_PATH", src.c_str(), 1);
    // Where the engine writes its own .cfg and .ini files.
    setenv("POB_MAC_USER_DIR", root.c_str(), 1);
    setenv("POB_MAC_HOST_VERSION", ReadText(resources / "host_version.txt").c_str(), 1);
    setenv("SSL_CERT_FILE", (resources / "cacert.pem").c_str(), 1);
    // Libraries, then PoB's own files, some of which it loads with require.
    const std::string base = src.string();
    setenv("LUA_PATH", (base + "/lua/?.lua;" + base + "/lua/?/init.lua;" + base + "/?.lua").c_str(), 1);
    setenv("LUA_CPATH", (bin / "?.dylib").c_str(), 1);

    // GLFW later opens these by bare name, which only succeeds if they are
    // already loaded.
    Load(bin / "libGLESv2.dylib");
    Load(bin / "libEGL.dylib");
    void* engine = Load(bin / "libSimpleGraphic.dylib");
    auto run = reinterpret_cast<int (*)(int, char**)>(dlsym(engine, "RunLuaFileAsWin"));
    if (!run) Die(dlerror());

    std::string script = src / "mac_entry.lua";
    char* args[] = {script.data(), nullptr};
    return run(1, args);
}

int main()
{
    try {
        return Run();
    } catch (const std::exception& e) {
        Die(e.what());
    }
}
