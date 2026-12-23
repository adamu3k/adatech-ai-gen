"""Builds the Android app without Gradle.   python build.py --jdk DIR --sdk DIR --keystore FILE --password-file FILE

--sdk needs build-tools and one platform (android.jar). The key stays with whoever publishes the app: never put it in this repository.
"""
import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from studio import __version__      # noqa: E402

EXE = ".exe" if os.name == "nt" else ""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for n in ("jdk", "sdk", "keystore", "password-file"):
        ap.add_argument("--" + n, required=True, type=Path)
    a = ap.parse_args()
    tools, jar = next(a.sdk.rglob("aapt2" + EXE)).parent, next(a.sdk.rglob("android.jar"))
    java, work, out = a.jdk / "bin" / ("java" + EXE), HERE / "build", HERE.parent.parent / "release"
    shutil.rmtree(work, ignore_errors=True)
    (work / "classes").mkdir(parents=True)
    out.mkdir(exist_ok=True)

    def run(*c):
        subprocess.run([str(x) for x in c], check=True)
    n = [int(x) for x in __version__.split(".")]
    run(tools / ("aapt2" + EXE), "compile", "--dir", HERE / "res", "-o", work / "res.zip")
    run(tools / ("aapt2" + EXE), "link", "-o", work / "raw.apk", "-I", jar, "--manifest", HERE / "AndroidManifest.xml", work / "res.zip",
        "--min-sdk-version", "24", "--target-sdk-version", "35", "--version-code", n[0] * 10000 + n[1] * 100 + n[2], "--version-name", __version__)
    run(a.jdk / "bin" / ("javac" + EXE), "--release", "11", "-Xlint:-options", "-classpath", jar, "-d", work / "classes", *HERE.glob("src/**/*.java"))
    run(java, "-cp", tools / "lib" / "d8.jar", "com.android.tools.r8.D8", "--release", "--min-api", "24", "--lib", jar, "--output", work, *(work / "classes").rglob("*.class"))
    with zipfile.ZipFile(work / "raw.apk", "a", zipfile.ZIP_DEFLATED) as z:
        z.write(work / "classes.dex", "classes.dex")
    run(tools / ("zipalign" + EXE), "-f", "4", work / "raw.apk", work / "even.apk")
    apk = out / f"Adatech-AI-Gen-{__version__}-android.apk"
    run(java, "-jar", tools / "lib" / "apksigner.jar", "sign", "--ks", a.keystore, "--ks-pass", f"file:{a.password_file}", "--v4-signing-enabled", "false", "--out", apk, work / "even.apk")
    run(java, "-jar", tools / "lib" / "apksigner.jar", "verify", "--verbose", apk)
    print(apk.name, f"{apk.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
