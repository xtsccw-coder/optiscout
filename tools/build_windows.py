"""Build Windows x64 ZIP and per-user MSI from a clean Optiscout source tree."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
UPGRADE = uuid.UUID("329c15d1-34b0-4bcb-8a8a-f0937134d94a")
SDK = "1.0.3537.50"
PACKAGES = {
    "python.zip": (
        "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip",
        "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"),
    "webview.nupkg": (
        f"https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/{SDK}/microsoft.web.webview2.{SDK}.nupkg",
        "5ea526bbd728adda0da4d31219267e96460494a427e4894c4e09d9f320f4b9aa"),
    "wix.nupkg": (
        "https://api.nuget.org/v3-flatcontainer/wix/3.14.1/wix.3.14.1.nupkg",
        "15d50463c73dce31fbea5440ac33af47e92d54d4188166d207e9e39577b8fe0f"),
}
WEBVIEW = {
    "Microsoft.Web.WebView2.Core.dll": "lib/net462/Microsoft.Web.WebView2.Core.dll",
    "Microsoft.Web.WebView2.WinForms.dll": "lib/net462/Microsoft.Web.WebView2.WinForms.dll",
    "WebView2Loader.dll": "runtimes/win-x64/native/WebView2Loader.dll",
    "LICENSE.txt": "LICENSE.txt", "NOTICE.txt": "NOTICE.txt",
}
# Explicit allowlist: no local configuration, generated reports or untracked modules.
FILES = """
LICENSE NOTICE config.default.json optiscout_ui.pyw assets/icon.ico
tests/fixtures/fake.json tests/fixtures/sample_project/main.py tests/fixtures/sample_project/pyproject.toml
optiscout/static/app.js optiscout/static/desktop.js optiscout/static/heat.js optiscout/static/index.html optiscout/static/style.css optiscout/static/icon.svg
optiscout/vocab_data.json
""".split()
MODULES = """
__init__ __main__ _compare_worker autoconfig backends benchmark budget cli common dependencies desktop
differential evidence improve patrol pipeline plan privacy records report scan scout search snapshot vocab
webui winutil worktree providers edits desktop_api jobs folder_fix profiling job_control
""".split()
PROMPTS = "analyst compare executor judge patrol_judge planner planner_measurement reviewer scout web".split()


def package(cache, name):
    url, digest = PACKAGES[name]
    path = cache / name
    if path.is_file():
        data = path.read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read(64 * 1024 * 1024)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"{name}: SHA-256 mismatch")
    if not path.exists():
        path.write_bytes(data)
    return zipfile.ZipFile(io.BytesIO(data))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def stage(dest, cache, version):
    app = dest / "app"
    for name in FILES + [f"optiscout/{m}.py" for m in MODULES] + [f"prompts/{m}.md" for m in PROMPTS]:
        path = ROOT / name
        if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"Invalid path: {name}")
        data = path.read_bytes()
        if name == "tests/fixtures/fake.json":
            # Keep mock search data separate from both the installation and real project caches.
            fixture = json.loads(data)
            fixture["record_root"] = "~/.optiscout/sample-cache"
            data = json.dumps(fixture, ensure_ascii=False, indent=2).encode("utf8")
        write(app / name, data)
    write(app / "desktop.json", json.dumps({"version": version}).encode())
    write(app / "optiscout.cmd", b'@echo off\r\nsetlocal DisableDelayedExpansion\r\n'
          b'if "%~1"=="" goto :desktop\r\n'
          b'"%~dp0runtime\\python.exe" -I -B -X utf8 -m optiscout %*\r\nexit /b %errorlevel%\r\n'
          b':desktop\r\nstart "" "%~dp0..\\Optiscout.exe"\r\n')
    write(dest / "快速上手.txt", (ROOT / "desktop/guide.txt").read_text("utf8").replace("\n", "\r\n").encode("utf-8-sig"))
    with package(cache, "python.zip") as python:
        python.extractall(app / "runtime")
    with (app / "runtime/python314._pth").open("ab") as paths:
        paths.write(b"\r\n..\r\n")
    lib = app / "desktop"
    with package(cache, "webview.nupkg") as sdk:
        for name, src in WEBVIEW.items():
            write(lib / name, sdk.read(src))
    for folder, name in (("runtime", "python.zip"), ("desktop", "webview.nupkg")):
        url, digest = PACKAGES[name]
        write(app / folder / "SOURCE.txt", f"{url}\nSHA256 {digest}\nSee LICENSE.txt.\n".encode())
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    meta = dest.parent / "Version.cs"
    meta.write_text('using System.Reflection;\n[assembly: AssemblyProduct("Optiscout")]\n'
                    '[assembly: AssemblyTitle("Optiscout")]\n[assembly: AssemblyCompany("Optiscout Authors")]\n'
                    f'[assembly: AssemblyVersion("{version}.0")]\n[assembly: AssemblyFileVersion("{version}.0")]\n',
                    encoding="utf8")
    subprocess.run([compiler, "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/codepage:65001",
                    "/win32icon:" + str(app / "assets/icon.ico"), "/win32manifest:" + str(ROOT / "desktop/app.manifest"),
                    "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
                    "/reference:System.Web.Extensions.dll",
                    *["/reference:" + str(lib / n) for n in WEBVIEW if n.startswith("Microsoft.")],
                    "/out:Optiscout.exe", meta, *[ROOT / "desktop" / (name + ".cs")
                    for name in ("Launcher", "FolderPicker", "Window", "SelfTest")]], cwd=dest, check=True)


def ident(name):
    return "o" + hashlib.sha256(name.encode()).hexdigest()[:24]


def author(files, version):
    add = ET.SubElement
    wix = ET.Element("Wix", xmlns="http://schemas.microsoft.com/wix/2006/wi")
    product = add(wix, "Product", Id="*", Name="Optiscout", Manufacturer="Optiscout Authors", Language="2052",
                  Codepage="936", Version=version, UpgradeCode=str(UPGRADE))
    add(product, "Package", InstallerVersion="500", Compressed="yes", InstallScope="perUser",
        InstallPrivileges="limited", Platform="x64", SummaryCodepage="936")
    add(product, "MajorUpgrade", DowngradeErrorMessage="A newer version of Optiscout is already installed.")
    add(product, "MediaTemplate", EmbedCab="yes", CompressionLevel="high")
    add(product, "Icon", Id="Optiscout.ico", SourceFile="Optiscout/app/assets/icon.ico")
    add(product, "Property", Id="ARPPRODUCTICON", Value="Optiscout.ico")
    add(product, "Property", Id="INSTALLLEVEL", Value="1")
    add(product, "UIRef", Id="WixUI_FeatureTree")
    add(product, "WixVariable", Id="WixUILicenseRtf", Value="license.rtf")
    target = add(product, "Directory", Id="TARGETDIR", Name="SourceDir")
    add(target, "Directory", Id="DesktopFolder")
    add(target, "Directory", Id="ProgramMenuFolder")
    local = add(target, "Directory", Id="LocalAppDataFolder")
    programs = add(local, "Directory", Id="LocalPrograms", Name="Programs")
    dirs = {"": add(programs, "Directory", Id="INSTALLDIR", Name="Optiscout")}
    main = add(product, "Feature", Id="Main", Title="Optiscout", Description="主程序和开始菜单快捷方式",
               Level="1", Absent="disallow", AllowAdvertise="no")
    desktop = add(product, "Feature", Id="DesktopShortcut", Title="桌面快捷方式", Level="2",
                  Description="在当前用户的桌面上创建 Optiscout 快捷方式。", AllowAdvertise="no")

    def component(parent, key, feature):
        cid = ident(key)
        c = add(parent, "Component", Id=cid, Guid=str(uuid.uuid5(UPGRADE, key)), Win64="yes")
        add(c, "RegistryValue", Root="HKCU", Key=r"Software\Optiscout\InstalledFiles",
            Name=cid, Type="integer", Value="1", KeyPath="yes")
        add(feature, "ComponentRef", Id=cid)
        return c

    for name in files:
        parent = ""
        for part in name.split("/")[:-1]:
            key = (parent + "/" + part).lstrip("/")
            if key not in dirs:
                dirs[key] = add(dirs[parent], "Directory", Id=ident("dir/" + key), Name=part)
            parent = key
        c = component(dirs[parent], name, main)
        add(c, "File", Id="f" + ident(name), Source="Optiscout/" + name, Name=name.split("/")[-1])
    for location, feature in (("DesktopFolder", desktop), ("ProgramMenuFolder", main)):
        c = component(dirs[""], location, feature)
        add(c, "Shortcut", Id="s" + location, Directory=location, Name="Optiscout", Description="查看项目与优化建议",
            Target="[INSTALLDIR]Optiscout.exe", WorkingDirectory="INSTALLDIR", Icon="Optiscout.ico")
        if location == "ProgramMenuFolder":
            for folder in dirs.values():
                add(c, "RemoveFolder", Id="r" + folder.get("Id"), Directory=folder.get("Id"), On="uninstall")
    return ET.tostring(wix, encoding="utf-8", xml_declaration=True)


def build(out, cache):
    version = re.search(r'^__version__ = "(\d+\.\d+\.\d+)"$', (ROOT / "optiscout/__init__.py").read_text("utf8"), re.M)[1]
    out.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name).resolve()
        dest = tmp / "Optiscout"
        stage(dest, cache, version)
        files = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())
        archive = tmp / "optiscout-windows-x64.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for path in files:
                z.write(dest / path, "Optiscout/" + path)
        with zipfile.ZipFile(archive) as z:
            if z.testzip():
                raise ValueError("Invalid ZIP")
        with package(cache, "wix.nupkg") as sdk:
            sdk.extractall(tmp)
        license_text = (dest / "app/LICENSE").read_text("ascii")
        rtf = r"{\rtf1\ansi\deff0 {\fonttbl{\f0 Segoe UI;}}\f0\fs20 " + license_text.replace("\n", "\\par\n") + "}"
        (tmp / "license.rtf").write_text(rtf, encoding="ascii")
        (tmp / "setup.wxs").write_bytes(author(files, version))
        msi = tmp / "optiscout-setup-x64.msi"
        subprocess.run([tmp / "tools/candle.exe", "-nologo", "-arch", "x64", "setup.wxs"], cwd=tmp, check=True)
        subprocess.run([tmp / "tools/light.exe", "-nologo", "-ext", "WixUIExtension", "-cultures:zh-cn",
                        "-sval", "-spdb", "-out", msi.name, "setup.wixobj"], cwd=tmp, check=True)
        checks = []
        for path in (archive, msi):
            data = path.read_bytes()
            write(out / path.name, data)
            checks.append(f"{hashlib.sha256(data).hexdigest()}  {path.name}")
        write(out / "SHA256SUMS.txt", ("\n".join(checks) + "\n").encode("ascii"))
        print("\n".join(checks))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--cache", type=Path, default=ROOT / ".runtime/build")
    args = parser.parse_args()
    build(args.output_dir.resolve(), args.cache.resolve())
