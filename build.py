"""Build from the ECDICT CSV and official Python Windows x64 embed archive."""

import argparse
import subprocess
import tempfile
import zipfile
from pathlib import Path

from core import build_dictionary
from locations import ROOT, environment

src = Path(__file__).resolve().parent
p = argparse.ArgumentParser()
p.add_argument("csv", type=Path)
p.add_argument("runtime", type=Path)
p.add_argument("output", type=Path)
p.add_argument("--version", default="0.8.1-Intelligent-Inference")
args = p.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=args.output) as temp:
    work = Path(temp)
    build_dictionary(args.csv, work / "ecdict.db")
    csc = Path("C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe")
    wv2 = src / "vendor" / "webview2"
    subprocess.run(
        [
            str(csc),
            "/nologo",
            "/target:winexe",
            "/codepage:65001",
            "/platform:x64",
            "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll",
            "/r:System.Web.Extensions.dll",
            "/r:" + str(wv2 / "Microsoft.Web.WebView2.Core.dll"),
            "/r:" + str(wv2 / "Microsoft.Web.WebView2.WinForms.dll"),
            "/out:" + str(work / "EnglishQuest.exe"),
            str(src / "EnglishQuest.cs"),
        ],
        env=environment(ROOT),
        check=True,
    )
    subprocess.run(
        [
            str(csc),
            "/nologo",
            "/target:winexe",
            "/codepage:65001",
            "/platform:x64",
            "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll",
            "/r:System.Web.Extensions.dll",
            "/out:" + str(work / "GameCard.exe"),
            str(src / "GameCard.cs"),
        ],
        env=environment(ROOT),
        check=True,
    )
    subprocess.run(
        [
            str(csc),
            "/nologo",
            "/target:winexe",
            "/codepage:65001",
            "/platform:x64",
            "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll",
            "/r:System.Web.Extensions.dll",
            "/r:"
            + str(next(Path("C:/Windows/Microsoft.NET/assembly/GAC_MSIL/System.Speech").glob("*/System.Speech.dll"))),
            "/out:" + str(work / "ReadingLayer.exe"),
            str(src / "ReadingLayer.cs"),
        ],
        env=environment(ROOT),
        check=True,
    )
    archive = work / "app.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as out:
        written = {"EnglishQuest.exe", "ReadingLayer.exe", "GameCard.exe", "ecdict.db"}
        out.write(work / "EnglishQuest.exe", "EnglishQuest.exe")
        out.write(work / "ReadingLayer.exe", "ReadingLayer.exe")
        out.write(work / "GameCard.exe", "GameCard.exe")
        out.write(work / "ecdict.db", "ecdict.db")
        for dll_name in (
            "Microsoft.Web.WebView2.Core.dll",
            "Microsoft.Web.WebView2.WinForms.dll",
            "WebView2Loader.dll",
        ):
            out.write(wv2 / dll_name, dll_name)
        for item in (src / "vendor").rglob("*"):
            if item.is_file() and item.suffix in (".py", ".txt"):
                out.write(item, item.relative_to(src))
        for item in (src / "texthook").glob("*.py"):
            out.write(item, item.relative_to(src))
        for pkg in ("adapters", "diagnostics", "golden_datasets", "language_engine", "launcher", "ui"):
            pkg_dir = src / pkg
            if pkg_dir.is_dir():
                for item in pkg_dir.rglob("*"):
                    if item.is_file() and "__pycache__" not in item.parts:
                        out.write(item, item.relative_to(src))
        notice = src / "assets/texthook/NOTICE.md"
        if not notice.is_file():
            notice = src.parent / "electron-src/assets/texthook/NOTICE.md"
        if notice.is_file():
            out.write(notice, "LunaHook-NOTICE.md")
        manifest = src / "assets/texthook/texthook_manifest.json"
        if not manifest.is_file():
            manifest = src.parent / "texthook_manifest.json"
        if manifest.is_file():
            out.write(manifest, "LunaHook-manifest.json")
        if (src / "seed").exists():
            for item in (src / "seed").rglob("*"):
                if item.is_file():
                    out.write(item, item.relative_to(src))
        for item in src.iterdir():
            if item.is_file() and item.suffix != ".db" and item.name not in written:
                out.write(item, item.name)
        with zipfile.ZipFile(args.runtime) as runtime:
            for item in runtime.namelist():
                data = runtime.read(item)
                if item.endswith("._pth"):
                    data += b"\n..\n"
                out.writestr("runtime/" + item, data)
    csc = Path("C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe")
    subprocess.run(
        [
            str(csc),
            "/nologo",
            "/codepage:65001",
            "/target:winexe",
            "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll",
            "/r:System.IO.Compression.dll",
            "/r:System.IO.Compression.FileSystem.dll",
            "/r:Microsoft.CSharp.dll",
            "/platform:x64",
            "/resource:" + str(archive) + ",app.zip",
            "/out:" + str(args.output / f"EnglishQuest-{args.version}-x64.exe"),
            str(src / "Setup.cs"),
        ],
        env=environment(ROOT),
        check=True,
    )
