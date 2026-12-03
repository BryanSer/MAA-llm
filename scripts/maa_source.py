"""Fetch pinned game automation sources and inspect the actual upstream task definitions."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import project_paths as paths

# GF2's Windows v2.8.4 adapter has a separate execution/version gate.
PINS = {
    "arknights": ("MaaAssistantArknights/MaaAssistantArknights", "v6.22.0", "901e01c600f4895ac4e7e48a9b471fc9f52af301"),
    "gf2": ("DarkLingYun/MaaGF2Exilium", "v2.8.6", "086954cd971899922b5bce03751188f31fd199de"),
    "endfield": ("MaaEnd/MaaEnd", "v3.4.0-beta.5", "8a0fff916f6846ff85259e495979d9e33d74b85c"),
}
SUBMODULES = {
    "arknights": ["src/MaaUtils"],
    "gf2": ["assets/MaaCommonAssets"],
    "endfield": ["agent/cpp-algo/MaaUtils", "assets/resource/model"],
}


def checkout(game):
    root = os.environ.get("MAA_SOURCE_ROOT") or paths.settings().get("source_root") or paths.PROJECT / "tools/sources"
    return (paths.PROJECT / root / PINS[game][0].split("/")[1]).resolve()


def git(*args, cwd=None):
    return subprocess.check_output([os.environ.get("MAA_GIT") or paths.settings().get("git") or "git", *map(str, args)], cwd=cwd,
                                   text=True, encoding="utf8").strip()


def verify(game):
    src = checkout(game)
    head = git("rev-parse", "HEAD", cwd=src)
    if head != PINS[game][2] or Path(git("rev-parse", "--show-toplevel", cwd=src)).resolve() != src:
        raise ValueError(f"{game} checkout must be at {PINS[game][1]} ({PINS[game][2]})")
    return src


def fetch(game):
    repo, tag, _ = PINS[game]
    src = checkout(game)
    if not src.exists():
        src.parent.mkdir(parents=True, exist_ok=True)
        git("-c", "core.autocrlf=false", "-c", "core.longpaths=true", "clone", "--depth", "1",
            "--branch", tag, "--single-branch", "https://github.com/" + repo + ".git", src)
    verify(game)
    git("-c", "core.autocrlf=false", "-c", "core.longpaths=true", "submodule", "update",
        "--init", "--depth", "1", "--", *SUBMODULES[game], cwd=src)


# Project Interface files are JSON with comments. Keep strings and newlines intact.
_JSONC = re.compile(r'("(?:\\.|[^"\\])*")|//[^\r\n]*|/\*[\s\S]*?\*/')


def definition(path):
    source = path.read_text(encoding="utf-8-sig")
    return json.loads(_JSONC.sub(lambda match: match[1] or " ", source))


def catalog(game):
    src = verify(game)
    if game == "arknights":
        from ast import ClassDef, FunctionDef, parse
        module = parse((src / "src/Python/asst/asst.py").read_text("utf8"))
        cls = next(node for node in module.body if isinstance(node, ClassDef) and node.name == "Asst")
        return {"python_api": [node.name for node in cls.body if isinstance(node, FunctionDef)
                               and not node.name.startswith("_")]}
    root = src / "assets"
    interface = definition(root / "interface.json")
    target = "CloudWeb" if game == "endfield" else next(c["name"] for c in interface["controller"] if c["type"] == "Adb")
    rows, _ = interface_tasks(root, interface, target)
    controller = next(c for c in interface["controller"] if c["name"] == target)
    return {"controller": controller, "tasks": rows}


def interface_tasks(root, interface, target):
    rows, options = {}, {}
    visited = set()
    def read(document, directory):
        options.update(document.get("option", {}))
        for task in document.get("task", []):
            rows[task["name"]] = {"entry": task["entry"], "supported": target in task.get("controller", [target]),
                                  "options": task.get("option", [])}
        for name in document.get("import", []):
            path = (directory / name).resolve()
            path.relative_to(root)
            if path not in visited:
                visited.add(path)
                read(definition(path), path.parent)
    read(interface, root)
    return rows, options


def build(game):
    """Use upstream build systems. Build dependencies belong to the source checkout."""
    src = verify(game)
    tag = PINS[game][1]
    def run(*args):
        subprocess.run(list(map(str, args)), cwd=src, check=True)
    if game == "arknights":
        run(sys.executable, "tools/maadeps-download.py", "x64-windows")
        run("cmake", "-S", ".", "-B", "build-source", "-G", "Visual Studio 17 2022", "-A", "x64",
            "-DBUILD_WPF_GUI=OFF", "-DWITH_EMULATOR_EXTRAS=OFF", "-DINSTALL_PYTHON=ON",
            "-DINSTALL_RESOURCE=ON", "-DMAA_HASH_VERSION:STRING=" + tag)
        run("cmake", "--build", "build-source", "--config", "RelWithDebInfo")
        run("cmake", "--install", "build-source", "--config", "RelWithDebInfo", "--prefix", "install")
    elif game == "gf2":
        if not all((src / name).exists() for name in ("deps/bin", "deps/share/MaaAgentBinary",
                   "deps/python/python.exe", "MXU/mxu.exe")):
            raise ValueError("Prepare the upstream MaaFramework, embedded Python and MXU build dependencies")
        run(sys.executable, "install.py", tag)
    else:
        runtime = src / ".venv-runtime/Scripts/python.exe"
        if not runtime.is_file():
            run(sys.executable, "-m", "venv", ".venv-runtime")
        run(runtime, "-m", "pip", "install", "maafw==6.0.0b3", "pillow", "json5")
        if not (src / "deps/include").is_dir():
            raise ValueError("Extract the v6.0.0-beta.3 MaaFramework Windows x64 SDK into MaaEnd/deps")
        run(runtime, "tools/maadeps-download.py", "x64-windows")
        run(runtime, "-m", "tools.setup.dep_3rdparty", "--webview2")
        run(runtime, "-m", "tools.setup.build_and_install", "--cpp-algo", "--cloud-shell", "--version", tag)
        import shutil
        shutil.copytree(src / "deps/bin", src / "install/maafw", dirs_exist_ok=True)
        shutil.copytree(src / "deps/share/MaaAgentBinary", src / "install/maafw/MaaAgentBinary", dirs_exist_ok=True)


def build_files(game):
    files = {
        "arknights": ("install/MaaCore.dll", "install/Python/asst/asst.py", "install/resource/recruitment.json"),
        "gf2": ("install/MaaGF2Exilium.exe", "install/python/python.exe", "install/interface.json", "install/agent/main.py"),
        "endfield": ("install/cloud-shell/maaend-cloud.exe", "install/agent/go-service.exe",
                     "install/agent/cpp-algo.exe", "install/agent/WebView2Loader.dll",
                     "deps/bin/MaaFramework.dll", ".venv-runtime/Scripts/python.exe"),
    }
    return {name: (checkout(game) / name).is_file() for name in files[game]}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("plan", "fetch", "build", "check", "list"))
    p.add_argument("--game", required=True, choices=PINS)
    a = p.parse_args(argv)
    repo, tag, commit = PINS[a.game]
    try:
        if a.action == "fetch":
            fetch(a.game)
        if a.action == "build":
            build(a.game)
        if a.action not in ("plan", "list"):
            verify(a.game)
        result = {"game": a.game, "repository": repo, "tag": tag, "commit": commit,
                  "checkout": str(checkout(a.game)), "install": str(checkout(a.game) / "install")}
        if a.action in ("check", "build"):
            result["artifacts"] = build_files(a.game)
            if not all(result["artifacts"].values()):
                print(json.dumps(result, indent=2))
                return 2
        if a.action == "list":
            result.update(catalog(a.game))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}, ensure_ascii=False))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
