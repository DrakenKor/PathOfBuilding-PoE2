#!/usr/bin/python3
"""Builds, tests, publishes and keeps up to date the macOS build of PoB (PoE2).

    tool.py build-host            compile the native host (engine.pin + VERSION)
    tool.py sync                  follow upstream: test and publish what is new
    tool.py sync --local          the same with this checkout's committed macos/
    tool.py test --ref v0.27.0    package and test one upstream ref, no publishing

See macos/README.md for how the pieces fit together. Standard library only, and
it must run on the system Python (3.9).
"""
import argparse
import concurrent.futures
import contextlib
import fcntl
import functools
import glob
import hashlib
import http.server
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = "DrakenKor/PathOfBuilding-PoE2"
UPSTREAM = "PathOfBuildingCommunity/PathOfBuilding-PoE2"
RAW = "https://raw.githubusercontent.com"
APP_NAME = "Path of Building PoE2"
RUNTIME_DIR = "Library/Application Support/PathOfBuildingPoE2-Mac"
MIN_MACOS = (13, 3)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WORK = Path(os.environ.get("POB_MAC_WORK", Path.home() / ".local/share/pob-mac"))
CONFIG = Path.home() / ".config/pob-mac/config.json"


class Failure(Exception):
    pass


def log(message):
    print(time.strftime("%H:%M:%S"), message, flush=True)


def run(*cmd, **kw):
    """Run a command and return its stdout; its stderr becomes the error."""
    kw.setdefault("stderr", subprocess.PIPE)
    p = subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE, text=True, **kw)
    if p.returncode:
        raise Failure(f"{' '.join(map(str, cmd[:4]))} exited {p.returncode}:\n"
                      f"{(p.stdout or '')[-3000:]}{(p.stderr or '')[-3000:]}")
    return p.stdout


def git(*args, **kw):
    return run("git", "-C", ROOT, *args, **kw).strip()


def ref_sha(ref):
    try:
        return git("rev-parse", "--verify", "--quiet", ref + "^{commit}")
    except Failure:
        return None


def is_ancestor(old, new):
    return subprocess.run(["git", "-C", ROOT, "merge-base", "--is-ancestor", old, new]).returncode == 0


# --------------------------------------------------------------------- manifest

def mac_manifest(upstream_xml):
    """Turn upstream's manifest.xml into the one our updater reads.

    Windows binaries go. The rest of runtime/ (Lua libraries, fonts) moves to a
    part of its own, because UpdateCheck.lua treats a change to the "runtime"
    part as one that only the Windows Update.exe can apply. Every URL points at
    this fork's channel branch: {branch} is master or beta.
    """
    old = ET.fromstring(upstream_xml)
    new = ET.Element("PoBVersion")
    ET.SubElement(new, "Version", number=old.find("Version").get("number"))
    for source in old.iter("Source"):
        prefix = f"{RAW}/{UPSTREAM}/{{branch}}/"
        if not source.get("url").startswith(prefix):
            raise Failure(f"unexpected source URL in upstream's manifest: {source.get('url')}")
        part = source.get("part")
        ET.SubElement(new, "Source", part="shared" if part == "runtime" else part,
                      url=f"{RAW}/{REPO}/macos-{{branch}}/" + source.get("url")[len(prefix):])
    for file in old.iter("File"):
        if file.get("runtime") == "win32":
            continue
        attrib = dict(file.attrib)
        if attrib["part"] == "runtime":
            attrib["part"] = "shared"
        ET.SubElement(new, "File", attrib)
    return to_xml(new)


def to_xml(root):
    lines = ["<?xml version='1.0' encoding='UTF-8'?>", "<PoBVersion>"]
    lines += ["\t" + ET.tostring(e, encoding="unicode").strip() for e in root]
    return "\n".join(lines + ["</PoBVersion>", ""])


def manifest_files(manifest):
    """{installed name: (path in the repository, sha1)}"""
    root = ET.fromstring(manifest)
    folder = {s.get("part"): s.get("url").split("/macos-{branch}/", 1)[1] for s in root.iter("Source")}
    return {f.get("name"): (folder[f.get("part")] + f.get("name"), f.get("sha1")) for f in root.iter("File")}


def matches(path, sha1):
    """The same test as UpdateCheck.lua: as is, or with CRLF line endings."""
    data = Path(path).read_bytes()
    return sha1 in (hashlib.sha1(data).hexdigest(), hashlib.sha1(data.replace(b"\n", b"\r\n")).hexdigest())


def bad_files(manifest, locate):
    bad = []
    for name, (repo_path, sha1) in manifest_files(manifest).items():
        path = locate(name, repo_path)
        if not path.is_file() or not matches(path, sha1):
            bad.append(name)
    return bad


def version_of(manifest):
    return ET.fromstring(manifest).find("Version").get("number")


# ------------------------------------------------------------- channel commits

def compose(upstream_ref, overlay_ref, parent, message):
    """Commit = upstream's tree + our macos/ and README + our manifest.

    Built from scratch each time instead of merged, so it cannot conflict and
    upstream's own files are always exactly upstream's.
    """
    upstream = ref_sha(upstream_ref)
    manifest = mac_manifest(git("show", f"{upstream}:manifest.xml"))
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": f"{tmp}/index"}
        git("read-tree", upstream, env=env)
        git("read-tree", "--prefix=macos/", f"{overlay_ref}:macos", env=env)
        blob = git("hash-object", "-w", "--stdin", input=manifest)
        readme = git("rev-parse", f"{overlay_ref}:.github/README.md")
        git("update-index", "--add", "--cacheinfo", f"100644,{blob},manifest.xml",
            "--cacheinfo", f"100644,{readme},.github/README.md", env=env)
        tree = git("write-tree", env=env)
    if parent and git("rev-parse", parent + "^{tree}") == tree:
        return parent
    # The overlay's own commits stay in the history.
    overlay = ref_sha(overlay_ref)
    parents = [p for p in (parent, None if parent and is_ancestor(overlay, parent) else overlay, upstream) if p]
    args = [a for p in dict.fromkeys(parents) for a in ("-p", p)]
    return git("commit-tree", tree, *args, "-m", message)


@contextlib.contextmanager
def checkout(commit):
    """A temporary worktree of `commit`."""
    path = Path(tempfile.mkdtemp(prefix="tree-", dir=WORK / "tmp"))
    try:
        git("worktree", "add", "--quiet", "--detach", "--force", path, commit)
        yield path
    finally:
        subprocess.run(["git", "-C", ROOT, "worktree", "remove", "--force", path], capture_output=True)
        shutil.rmtree(path, ignore_errors=True)


# ----------------------------------------------------------------- native host

def host_version(tree=ROOT):
    return int((tree / "macos/host/VERSION").read_text())


def host_dir(version):
    return WORK / "host" / str(version)


def is_macho(path):
    with open(path, "rb") as f:
        return f.read(4) == b"\xcf\xfa\xed\xfe"


def machos(folder):
    return [p for p in sorted(folder.rglob("*")) if p.is_file() and not p.is_symlink() and is_macho(p)]


def check_host(app):
    """Nothing may need a newer macOS than we claim, or a library of this Mac."""
    for path in machos(app):
        minos = re.search(r"minos (\d+)\.(\d+)", run("otool", "-l", path))
        if not minos or tuple(map(int, minos.groups())) > MIN_MACOS:
            raise Failure(f"{path.name} needs macOS {minos and '.'.join(minos.groups())}")
        for line in run("otool", "-L", path).splitlines()[1:]:
            lib = line.split()[0]
            if not lib.startswith(("/usr/lib/", "/System/", "@rpath/", "@loader_path/")):
                raise Failure(f"{path.name} links to {lib}")


def build_host(engine=None, build=None, jobs=8):
    version = host_version()
    url, commit = (HERE / "host/engine.pin").read_text().split()
    build = Path(build) if build else WORK / "build"
    build.mkdir(parents=True, exist_ok=True)
    if not engine:
        engine = build / "SimpleGraphic"
        if not engine.exists():
            run("git", "clone", "--quiet", "--filter=blob:none", url, engine)
        run("git", "-C", engine, "fetch", "--quiet", "origin")
        run("git", "-C", engine, "checkout", "--quiet", commit)
        run("git", "-C", engine, "submodule", "update", "--init", "--recursive")
    engine = Path(engine)
    if run("git", "-C", engine, "rev-parse", "HEAD").strip() != commit:
        raise Failure(f"{engine} is not at the pinned commit {commit}")
    if not (engine / "vcpkg/vcpkg").exists():
        run(engine / "vcpkg/bootstrap-vcpkg.sh", "-disableMetrics")

    log(f"compiling host {version} in {build} (the first time takes a while)")
    out, prefix = build / "build", build / "install"
    env = {**os.environ, "VCPKG_MAX_CONCURRENCY": str(jobs)}
    with open(build / "build.log", "w") as f:
        for cmd in (["cmake", "-S", HERE / "host", "-B", out, "-G", "Ninja", f"-DSIMPLEGRAPHIC_DIR={engine}"],
                    ["cmake", "--build", out, "--parallel", str(jobs)],
                    ["cmake", "--install", out, "--prefix", prefix]):
            if cmd[1] == "--install":
                shutil.rmtree(prefix, ignore_errors=True)
            if subprocess.run(["nice", "-n", "10", *map(str, cmd)], stdout=f, stderr=f, env=env).returncode:
                raise Failure(f"host build failed, see {f.name}")

    app = prefix / f"{APP_NAME}.app"
    check_host(app)
    staged = host_dir(version).with_suffix(".new")
    shutil.rmtree(staged, ignore_errors=True)
    staged.mkdir(parents=True)
    run("ditto", app, staged / app.name)
    run("strip", "-x", *(staged / app.name / "Contents/MacOS").glob("*.dylib"))
    shutil.copy2(out / "vcpkg_installed/arm64-osx-pob/tools/luajit/luajit", staged / "luajit")
    with urllib.request.urlopen("https://curl.se/ca/cacert.pem", timeout=60) as r:
        (staged / "cacert.pem").write_bytes(r.read())
    (staged / "engine.txt").write_text(f"{url}\n{commit}\n")
    shutil.rmtree(host_dir(version), ignore_errors=True)
    staged.rename(host_dir(version))
    log(f"host {version} is in {host_dir(version)}")


def ensure_host(tree):
    """The compiled host the tree asks for, built from it when missing."""
    version = host_version(tree)
    path = host_dir(version)
    if not path.exists():
        run(sys.executable, tree / "macos/tool.py", "build-host", stderr=None)
    pinned = (tree / "macos/host/engine.pin").read_text().split()
    if (path / "engine.txt").read_text().split() != pinned:
        raise Failure("macos/host/engine.pin changed without raising macos/host/VERSION")
    return path


# ------------------------------------------------------------------- packaging

def config():
    return json.loads(CONFIG.read_text()) if CONFIG.exists() else {}


def signing_identity():
    """The Developer ID certificate. Never falls back to anything weaker."""
    wanted = config().get("identity", "Developer ID Application")
    for line in run("security", "find-identity", "-v", "-p", "codesigning").splitlines():
        m = re.search(r'\) ([0-9A-F]{40}) "(.*)"', line)
        if m and wanted in m.group(2):
            return m.group(1)
    raise Failure(f'no valid "{wanted}" certificate in the keychain')


def sign(app, identity):
    options = ["--force", "--options", "runtime", "--sign", identity]
    options += [] if identity == "-" else ["--timestamp"]
    main = app / "Contents/MacOS" / APP_NAME
    for path in machos(app):
        if path != main:
            run("codesign", *options, path)
    run("codesign", *options, "--entitlements", HERE / "host/entitlements.plist", app)
    run("codesign", "--verify", "--deep", "--strict", app)


def install_src(tree, manifest, dest, branch="master"):
    """What a finished in-app update leaves on disk, no more and no less."""
    for name, (repo_path, _) in manifest_files(manifest).items():
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tree / repo_path, target)
    root = ET.fromstring(manifest)
    root.find("Version").attrib.update(branch=branch, platform="macos")
    (dest / "manifest.xml").write_text(to_xml(root))


def package(tree, out, identity, branch="master"):
    manifest = (tree / "manifest.xml").read_text()
    host = ensure_host(tree)
    app = out / f"{APP_NAME}.app"
    run("ditto", host / app.name, app)
    resources = app / "Contents/Resources"
    install_src(tree, manifest, resources / "src", branch)
    shutil.copyfile(tree / "macos/mac_entry.lua", resources / "mac_entry.lua")
    shutil.copyfile(host / "cacert.pem", resources / "cacert.pem")
    version, native = version_of(manifest), host_version(tree)
    (resources / "version.txt").write_text(f"{version}-mac.{native}\n")
    (resources / "host_version.txt").write_text(f"{native}\n")
    plist = app / "Contents/Info.plist"
    info = plistlib.loads(plist.read_bytes())
    info.update(CFBundleShortVersionString=version, CFBundleVersion=f"{version}.{native}")
    plist.write_bytes(plistlib.dumps(info))
    sign(app, identity)
    return app


# ----------------------------------------------------------------------- tests

def test_manifest(tree):
    manifest = (tree / "manifest.xml").read_text()
    bad = bad_files(manifest, lambda name, repo_path: tree / repo_path)
    if bad:
        raise Failure(f"{len(bad)} files do not match the manifest, the updater would refuse them: {bad[:5]}")
    return f"{len(manifest_files(manifest))} files match"


def lua(app, tree, script, cwd, **kw):
    src = app / "Contents/Resources/src"
    env = {k: v for k, v in os.environ.items() if k != "CI"}
    env.update(LUA_PATH=f"{src}/lua/?.lua;{src}/lua/?/init.lua;{src}/?.lua",
               LUA_CPATH=f"{app}/Contents/MacOS/?.dylib")
    out = run(ensure_host(tree) / "luajit", tree / "macos/tests" / script, cwd=cwd, env=env, **kw)
    return out.strip().splitlines()[-1]


def test_parse(app, tree):
    names = "\n".join(map(str, sorted((app / "Contents/Resources/src").rglob("*.lua"))))
    return lua(app, tree, "parse.lua", tree, input=names)


def test_headless(app, tree):
    return lua(app, tree, "headless.lua", tree / "src", stdin=subprocess.DEVNULL)


def crash_reports():
    return set(glob.glob(str(Path.home() / f"Library/Logs/DiagnosticReports/{APP_NAME}*")))


def launch(app, home, mode, timeout, screenshot=False):
    """Start the app as Finder would, in a home folder of its own.

    Through LaunchServices on purpose: run from a shell, a binary the hardened
    runtime would kill can survive.
    """
    report = home / "report.txt"
    # Not from this checkout: in ~/Documents it would make macOS ask the user.
    script = shutil.copy(HERE / "tests/in_app.lua", home)
    env = dict(HOME=home, POB_MAC_TEST=script, POB_MAC_TEST_MODE=mode, POB_MAC_TEST_OUT=report)
    if screenshot:
        env["POB_MAC_TEST_SCREENSHOT"] = 1
    crashes = crash_reports()
    run("open", "-n", "-g", "-a", app, "--stderr", home / "stderr.txt", "--stdout", home / "stdout.txt",
        *(a for k, v in env.items() for a in ("--env", f"{k}={v}")))
    binary = str(app / "Contents/MacOS" / APP_NAME)

    def running():
        return subprocess.run(["pgrep", "-f", re.escape(binary)], capture_output=True).returncode == 0

    values, gone, started = {}, 0, time.time()
    while time.time() - started < (timeout if values else min(timeout, 45)):
        time.sleep(1)
        if report.exists():
            values = dict(line.split("=", 1) for line in report.read_text().splitlines() if "=" in line)
        gone = 0 if running() else gone + 1
        if ("result" in values and gone) or gone > 5:
            break
    subprocess.run(["pkill", "-f", re.escape(binary)], capture_output=True)
    if values.get("result") == "ok" and gone and crash_reports() <= crashes:
        return values
    tail = "".join((home / n).read_text(errors="replace")[-1500:] for n in ("stdout.txt", "stderr.txt") if (home / n).exists())
    why = values.get("reason") or ("crashed: " + ", ".join(crash_reports() - crashes) if crash_reports() - crashes
                                  else "exited early" if gone else f"no result after {time.time() - started:.0f} s")
    raise Failure(f"app test '{mode}': {why}\nreport: {values}\n{tail}")


def test_boot(app, screenshot_to=None):
    """First launch on a Mac that never had the app."""
    with tempfile.TemporaryDirectory(dir=WORK / "tmp") as tmp:
        home = Path(tmp)
        values = launch(app, home, "boot", 60, bool(screenshot_to))
        if not values["userPath"].startswith(str(home)):
            raise Failure(f"user data went to {values['userPath']}")
        if screenshot_to:
            shots = [p for p in home.rglob("*") if p.suffix in (".jpg", ".png", ".tga") and "creenshot" in str(p)]
            if not shots:
                raise Failure("no screenshot was written")
            shutil.copy(shots[0], Path(screenshot_to) / ("boot" + shots[0].suffix))
    run("codesign", "--verify", "--deep", "--strict", app)
    return f"booted, drew every tab, Life {values['life']}, signature intact"


@contextlib.contextmanager
def serve(tree, branch, native=None):
    """The published branch as it will be, on localhost."""
    with tempfile.TemporaryDirectory(dir=WORK / "tmp") as tmp:
        root = Path(tmp) / f"macos-{branch}"
        root.mkdir()
        for entry in tree.iterdir():
            (root / entry.name).symlink_to(entry)

        class Handler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=tmp))
        base = f"http://127.0.0.1:{server.server_port}"
        (root / "manifest.xml").unlink()
        (root / "manifest.xml").write_text((tree / "manifest.xml").read_text().replace(f"{RAW}/{REPO}", base))
        if native:
            (root / "macos").unlink()
            (root / "macos/host").mkdir(parents=True)
            (root / "macos/host/VERSION").write_text(f"{native}\n")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield base
        finally:
            server.shutdown()


def test_update(app, old_tree, new_manifest, branch="master", base=None):
    """An install of old_tree updates itself to new_manifest.

    The app under test is told that it installed old_tree, then left to find,
    download and apply the update and to restart by itself.
    """
    old_manifest = (old_tree / "manifest.xml").read_text()
    with tempfile.TemporaryDirectory(dir=WORK / "tmp") as tmp:
        home = Path(tmp)
        src = home / RUNTIME_DIR / "src"
        install_src(old_tree, old_manifest, src, branch)
        if base:
            local = src / "manifest.xml"
            local.write_text(local.read_text().replace(f"{RAW}/{REPO}", base))
        shutil.copyfile(app / "Contents/Resources/version.txt", src.parent / ".bundle_version")

        old, new = manifest_files(old_manifest), manifest_files(new_manifest)
        changed = [n for n in new if n not in old or old[n][1] != new[n][1]]
        removed = [n for n in old if n not in new]
        # Each check hashes all 540 MB in Lua, so this really takes minutes.
        values = launch(app, home, "update", 240 if base else 400)
        if (values["updatedFrom"], values["updatedTo"]) != (version_of(old_manifest), version_of(new_manifest)):
            raise Failure(f"wrong versions: {values}")
        bad = bad_files(new_manifest, lambda name, _: src / name)
        left = [n for n in removed if (src / n).exists()]
        if bad or left:
            raise Failure(f"after the update, wrong files: {bad[:5]}, files not deleted: {left[:5]}")
    run("codesign", "--verify", "--deep", "--strict", app)
    return (f"{values['updatedFrom']} -> {values['updatedTo']}: {len(changed)} files replaced or added, "
            f"{len(removed)} deleted, restarted, nothing left to update")


def test_newer_host(app, tree, branch):
    """When the published tree needs a newer app, say so and update nothing."""
    with serve(tree, branch, host_version(tree) + 1) as base, \
            tempfile.TemporaryDirectory(dir=WORK / "tmp") as tmp:
        home = Path(tmp)
        src = home / RUNTIME_DIR / "src"
        install_src(tree, (tree / "manifest.xml").read_text(), src, branch)
        local = src / "manifest.xml"
        local.write_text(local.read_text().replace(f"{RAW}/{REPO}", base))
        shutil.copyfile(app / "Contents/Resources/version.txt", src.parent / ".bundle_version")
        launch(app, home, "newhost", 60)
        if (src / "Update").exists():
            raise Failure("it downloaded an update anyway")
    return "offers the download page, updates nothing"


@contextlib.contextmanager
def app_copy(app):
    """For the app tests to run at once: each finds and stops its app by path."""
    folder = Path(tempfile.mkdtemp(prefix="app-", dir=WORK / "tmp"))
    try:
        run("cp", "-cR", app, folder)
        yield folder / app.name
    finally:
        shutil.rmtree(folder)


def test_all(app, tree, old_tree, branch="master", screenshot_to=None):
    """Everything that decides whether a version may be published."""
    def update():
        with serve(tree, branch) as base, app_copy(app) as copy:
            return test_update(copy, old_tree, (tree / "manifest.xml").read_text(), branch, base)

    def newer_host():
        with app_copy(app) as copy:
            return test_newer_host(copy, tree, branch)

    tests = {
        "manifest": lambda: test_manifest(tree),
        "parse": lambda: test_parse(app, tree),
        "headless": lambda: test_headless(app, tree),
        "boot": lambda: test_boot(app, screenshot_to),
        "newer host": newer_host,
        "update": update,
    }
    failures = []
    with concurrent.futures.ThreadPoolExecutor(len(tests)) as pool:
        futures = {pool.submit(t): name for name, t in tests.items()}
        for future in concurrent.futures.as_completed(futures):
            failures += report_test(futures[future], future.result)
    if failures:
        raise Failure("tests failed: " + ", ".join(failures))


def report_test(name, result):
    try:
        log(f"  ok    {name}: {result()}")
        return []
    except Exception as e:
        log(f"  FAIL  {name}: {e}")
        return [name]


# ------------------------------------------------------------------ publishing

def notarize(path):
    profile = config().get("notary_profile", "pob-mac")
    out = json.loads(run("xcrun", "notarytool", "submit", path, "--keychain-profile", profile,
                         "--wait", "--timeout", "45m", "--output-format", "json"))
    if out.get("status") != "Accepted":
        detail = run("xcrun", "notarytool", "log", out["id"], "--keychain-profile", profile)
        raise Failure(f"Apple did not notarize {path.name}: {out.get('status')}\n{detail[-3000:]}")


def make_dmg(app, dmg, identity):
    """Notarized twice, so that both the app and the image carry a ticket."""
    with tempfile.TemporaryDirectory(dir=WORK / "tmp") as tmp:
        tmp = Path(tmp)
        log("notarizing the app")
        run("ditto", "-c", "-k", "--keepParent", app, tmp / "app.zip")
        notarize(tmp / "app.zip")
        run("xcrun", "stapler", "staple", app)
        (tmp / "image").mkdir()
        run("ditto", app, tmp / "image" / app.name)
        (tmp / "image/Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-quiet", "-ov", "-volname", APP_NAME, "-srcfolder", tmp / "image",
            "-fs", "APFS", "-format", "ULMO", dmg)
    run("codesign", "--sign", identity, "--timestamp", dmg)
    log("notarizing the disk image")
    notarize(dmg)
    run("xcrun", "stapler", "staple", dmg)
    run("spctl", "--assess", "--type", "open", "--context", "context:primary-signature", dmg)
    run("spctl", "--assess", "--type", "execute", app)


def release_exists(tag):
    p = subprocess.run(["gh", "release", "view", tag, "-R", REPO, "--json", "isDraft,assets"],
                       capture_output=True, text=True)
    if p.returncode:
        if "not found" in p.stderr:
            return False
        raise Failure(f"gh release view: {p.stderr}")
    data = json.loads(p.stdout)
    return not data["isDraft"] and bool(data["assets"])


def publish_release(tag, version, commit, dmg):
    sha = hashlib.sha256(dmg.read_bytes()).hexdigest()
    notes = (f"Path of Building (PoE2) {version} for Apple Silicon Macs, macOS {MIN_MACOS[0]}.{MIN_MACOS[1]} or later.\n\n"
             f"Open the disk image and drag the app to Applications. An app you already have can also update itself: "
             f"**Check for Update** at the bottom left.\n\n"
             f"What changed: [upstream release notes](https://github.com/{UPSTREAM}/releases/tag/v{version})\n\n"
             f"`{sha}  {dmg.name}`\n")
    if ref_sha("refs/tags/" + tag) != commit:
        git("tag", "--force", tag, commit)
    git("push", "--quiet", "--force", "origin", f"refs/tags/{tag}")
    subprocess.run(["gh", "release", "delete", tag, "-R", REPO, "--yes"], capture_output=True)
    run("gh", "release", "create", tag, dmg, "-R", REPO, "--draft", "--verify-tag",
        "--title", f"Path of Building PoE2 {version} for Mac", "--notes", notes)


# ------------------------------------------------------------------------ sync

def latest_release():
    return run("gh", "release", "view", "-R", UPSTREAM, "--json", "tagName", "-q", ".tagName").strip()


def fetch():
    git("fetch", "--quiet", "--prune", "origin", "+refs/heads/*:refs/remotes/origin/*")
    git("fetch", "--quiet", "--prune", "upstream", "+refs/heads/*:refs/remotes/upstream/*",
        "+refs/tags/v*:refs/tags/upstream/v*")


def mirror():
    """Keep the fork's copies of upstream's branches current."""
    git("push", "--quiet", "origin", "refs/remotes/upstream/dev:refs/heads/dev",
        "refs/remotes/upstream/master:refs/heads/master",
        "+refs/remotes/upstream/beta:refs/heads/beta")  # upstream rewrites beta weekly


def previous_tree_ref(channel_head, version):
    """Something older to update from: what users run now, else the release before."""
    if channel_head and version_of(git("show", f"{channel_head}:manifest.xml")) != version:
        return channel_head
    tags = git("tag", "--list", "upstream/v*", "--sort=-v:refname").split()
    key = lambda t: tuple(int(n) for n in re.findall(r"\d+", t))
    older = [t for t in tags if key(t) < key(version)]
    return compose(older[0], "HEAD", None, "previous release, for the update test")


def sync_channel(branch, upstream_ref, local, dry_run):
    overlay = ref_sha("HEAD") if local or dry_run else ref_sha("origin/macos-master")
    head = ref_sha(f"origin/macos-{branch}")
    version = version_of(git("show", f"{upstream_ref}:manifest.xml"))
    commit = compose(upstream_ref, overlay, head, f"{version} for macOS ({branch})\n\nUpstream {ref_sha(upstream_ref)}")
    native = int(git("show", f"{commit}:macos/host/VERSION"))
    tag = f"v{version}-mac.{native}"
    releasing = branch == "master" and not release_exists(tag)
    if commit == head and not releasing:
        log(f"{branch}: {version} is already published")
        return None
    log(f"{branch}: preparing {version} from upstream {ref_sha(upstream_ref)[:10]}")

    identity = signing_identity()
    with checkout(commit) as tree, checkout(previous_tree_ref(head, version)) as old, \
            tempfile.TemporaryDirectory(prefix="out-", dir=WORK / "tmp") as out:
        app = package(tree, Path(out), identity, branch)
        test_all(app, tree, old, branch)
        if dry_run:
            return f"{branch} {version} passed (dry run)"
        if releasing:
            dmg = Path(out) / f"PathOfBuilding-PoE2-{version}-mac.{native}.dmg"
            make_dmg(app, dmg, identity)
            publish_release(tag, version, commit, dmg)
        git("push", "--quiet", "origin", f"{commit}:refs/heads/macos-{branch}")
        if releasing:
            run("gh", "release", "edit", tag, "-R", REPO, "--draft=false", "--latest")
        log(f"{branch}: {version} is published, testing a live update")
        live_update(app, tree, old, branch)
    return f"{branch} {version}" + (f" (release {tag})" if releasing else "")


def live_update(app, tree, old, branch):
    """The same update again, from GitHub, as a user gets it."""
    manifest = (tree / "manifest.xml").read_text()
    url = f"{RAW}/{REPO}/macos-{branch}/manifest.xml"
    deadline = time.time() + 900  # GitHub caches raw files for 5 minutes
    while True:
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                if r.read().decode() == manifest:
                    break
        except OSError as e:
            log(f"waiting for {url}: {e}")
        if time.time() > deadline:
            raise Failure(f"{url} does not show the new version")
        time.sleep(20)
    log("  ok    live: " + test_update(app, old, manifest, branch))


def sync(local, dry_run):
    if (local or dry_run) and git("status", "--porcelain", "macos", ".github/README.md"):
        raise Failure("commit your changes to macos/ first")
    fetch()
    if not dry_run:
        mirror()
    done, failed = [], []
    for branch, ref in (("master", "upstream/" + latest_release()), ("beta", "refs/remotes/upstream/beta")):
        try:
            done.append(sync_channel(branch, ref, local, dry_run))
        except Failure as e:
            log(f"{branch}: FAILED: {e}")
            failed.append(branch)
    done = [d for d in done if d]
    print("Published: " + ", ".join(done) if done else "Nothing new to publish", end="")
    print(f"; FAILED: {', '.join(failed)}" if failed else "")
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("build-host")
    p.add_argument("--engine", help="use this engine checkout instead of cloning")
    p.add_argument("--build", help="build folder (needs about 10 GB)")
    p = sub.add_parser("sync")
    p.add_argument("--local", action="store_true", help="publish with this checkout's committed macos/")
    p.add_argument("--dry-run", action="store_true", help="as --local, but publish nothing")
    p = sub.add_parser("test")
    p.add_argument("--ref", required=True)
    p.add_argument("--from-ref", required=True, help="older ref for the update test")
    p.add_argument("--adhoc", action="store_true", help="sign without a certificate (local use only)")
    p.add_argument("--keep", help="folder for the tested app and a screenshot")
    args = parser.parse_args()

    for role in ("AUTHOR", "COMMITTER"):  # public commits, so no private address
        os.environ[f"GIT_{role}_NAME"] = "DrakenKor"
        os.environ[f"GIT_{role}_EMAIL"] = "9381459+DrakenKor@users.noreply.github.com"
    (WORK / "tmp").mkdir(parents=True, exist_ok=True)
    lock = open(WORK / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise Failure("another run is in progress")

    if args.command == "build-host":
        build_host(args.engine, args.build)
    elif args.command == "sync":
        return sync(args.local, args.dry_run)
    else:
        commit = compose(args.ref, "HEAD", None, "test")
        older = compose(args.from_ref, "HEAD", None, "test")
        with checkout(commit) as tree, checkout(older) as old, \
                tempfile.TemporaryDirectory(prefix="out-", dir=WORK / "tmp") as out:
            app = package(tree, Path(out), "-" if args.adhoc else signing_identity())
            if args.keep:
                Path(args.keep).mkdir(parents=True, exist_ok=True)
                run("ditto", app, Path(args.keep) / app.name)
            test_all(app, tree, old, screenshot_to=args.keep)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failure as e:
        log(f"FAILED: {e}")
        sys.exit(1)
