"""Verify the released SDK layout and compile against both API surfaces."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from build import SDK_ANNOTATIONS, extract
from inputs import OUT, ROOT, Lock, cached, fetch, read_lock

TESTS = ROOT / "tests"


def run(*command: Path | str, expected: int = 0) -> str:
    result = subprocess.run(command, text=True, capture_output=True)
    if result.returncode != expected:
        print(result.stdout)
        print(result.stderr)
        raise RuntimeError(
            f"{command[0]} returned {result.returncode}; expected {expected}"
        )
    return result.stdout


def verify_layout(platform: Path, system: Path, lock: Lock) -> None:
    version = lock["version"]
    # Counts from the public and combined signatures, including SDK annotations
    # in android.jar and the libcore lambda classes in the system module.
    public_count, core_count, system_count = {
        "36": (6227, 1725, 7912),
        "37.0": (6440, 1764, 8490),
        "37.1": (6457, 1764, 8509),
        "37.2": (6536, 1764, 8743),
    }[version]
    for name, count in (
        ("android.jar", public_count),
        ("core-for-system-modules.jar", core_count),
        ("optional/android.car.jar", 0),
        ("optional/org.apache.http.legacy.jar", 0),
        ("optional/android.test.base.jar", 0),
        ("optional/android.test.mock.jar", 0),
        ("optional/android.test.runner.jar", 0),
        ("uiautomator.jar", 0),
    ):
        with ZipFile(platform / name) as archive:
            assert archive.testzip() is None, name
            classes = [
                entry for entry in archive.namelist() if entry.endswith(".class")
            ]
            assert len(classes) == count if count else classes, name
            if name == "android.jar":
                assert "resources.arsc" in archive.namelist()
                assert set(SDK_ANNOTATIONS) <= set(classes)
            if name == "core-for-system-modules.jar":
                if version != "36":
                    assert "java/lang/Enum$EnumDesc.class" in classes
                assert "java/lang/invoke/StringConcatFactory.class" in classes
    with ZipFile(system) as archive:
        assert archive.testzip() is None
        assert (
            len([name for name in archive.namelist() if name.endswith(".class")])
            == system_count
        )

    properties = (platform / "source.properties").read_text().splitlines()
    assert f"AndroidVersion.ApiLevel={version}" in properties
    assert f"Pkg.Revision={lock['revision']}" in properties
    assert f"AndroidVersion.ExtensionLevel={lock['extension_level']}" in properties
    build = (platform / "build.prop").read_text().splitlines()
    major, _, minor = version.partition(".")
    assert f"ro.build.version.sdk={major}" in build
    assert f"ro.build.version.sdk_full={major}.{minor or '0'}" in build
    assert "AndroidVersion.IsBaseSdk=true" in properties
    assert "wear-sdk" not in (platform / "optional/optional.json").read_text()
    assert not (platform / "optional/wear-sdk.jar").exists()
    assert (platform / "data/annotations.zip").is_file()
    for directory in ("skins", "templates"):
        assert (platform / directory / "NOTICE.txt").is_file()
    history = ElementTree.parse(platform / "data/api-versions.xml")
    activity = history.find("class[@name='android/app/Activity']")
    assert activity is not None and activity.get("since") == "1"
    with ZipFile(platform / "android-stubs-src.jar") as source:
        assert {"android/app/Activity.java", "java/lang/Object.java"} <= set(
            source.namelist()
        )


def verify_compilation(
    platform: Path, system: Path, jdk: Path, build_tools: Path, work: Path, version: str
) -> None:
    javac = jdk / "bin/javac"
    public = platform / "android.jar"
    major, _, minor = version.partition(".")
    for jar in (public, system):
        constants = run(
            jdk / "bin/javap",
            "-classpath",
            jar,
            "-constants",
            "android.os.Build$VERSION_CODES_FULL",
        )
        latest = max(
            int(line.split(" = ")[1].rstrip(";"))
            for line in constants.splitlines()
            if "public static final int " in line
        )
        assert latest == int(major) * 100000 + int(minor or "0"), jar
        parent = run(
            jdk / "bin/javap", "-classpath", jar, "android.net.NetworkSpecifier"
        )
        for method in ("canBeSatisfiedBy(android.net.NetworkSpecifier)", "redact()"):
            assert (method in parent) == (jar == system), (jar, method)
    args = [
        "-source",
        "8",
        "-target",
        "8",
        "-Xlint:-options",
        "-proc:none",
        "-d",
        str(work),
    ]
    run(javac, *args, "-bootclasspath", public, TESTS / "PublicSdk.java")
    run(javac, *args, "-bootclasspath", system, TESTS / "SystemSdk.java")
    run(javac, *args, "-bootclasspath", public, TESTS / "SystemSdk.java", expected=1)

    aidl = build_tools / "aidl"
    out = work / "aidl"
    out.mkdir()
    run(
        aidl,
        "--lang=java",
        f"--preprocessed={platform / 'framework.aidl'}",
        "-I",
        TESTS / "aidl",
        "-o",
        out,
        TESTS / "aidl/probe/IDeviceProbe.aidl",
    )
    run(javac, *args, "-bootclasspath", public, out / "probe/IDeviceProbe.java")

    aapt2 = build_tools / "aapt2"
    apk = work / "fixture.apk"
    compiled = work / "resources.zip"
    run(aapt2, "compile", "--dir", TESTS / "resources", "-o", compiled)
    run(
        aapt2,
        "link",
        "-I",
        public,
        "--manifest",
        TESTS / "AndroidManifest.xml",
        "--target-sdk-version",
        major,
        "-o",
        apk,
        compiled,
    )
    assert f"targetSdkVersion:'{major}'" in run(aapt2, "dump", "badging", apk)


def main() -> None:
    lock = read_lock()
    version = lock["version"]
    with TemporaryDirectory(dir=OUT, prefix="verify.") as directory:
        work = Path(directory)
        temp = work / "tmp"
        temp.mkdir()
        os.environ["TMPDIR"] = str(temp)
        os.environ["JAVA_TOOL_OPTIONS"] = (
            f'-XX:ActiveProcessorCount=8 -Djava.io.tmpdir="{temp}"'
        )
        for key in ("JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH"):
            os.environ.pop(key, None)
        jdk = work / "jdk"
        asm = ("asm-9.9.jar", "asm-tree-9.9.jar")
        for name in asm:
            fetch(name, lock["files"][name])
        for name, spec in lock["files"].items():
            if name.startswith("aosstudio-jdk-"):
                fetch(name, spec)
                extract(cached(name), jdk)
            if spec["role"] == "verification":
                fetch(name, spec)
                run("unzip", "-q", cached(name), "-d", work)

        dist = OUT / "dist"
        system = dist / f"aosstudio-system-stubs-{version}.jar"
        run("unzip", "-q", dist / f"aosstudio-sdk-platform-{version}.zip", "-d", work)
        platform = work / f"android-{version}"
        verify_layout(platform, system, lock)
        run(
            jdk / "bin/java",
            "--class-path",
            os.pathsep.join(str(cached(name)) for name in asm),
            TESTS / "DeclaredMethods.java",
            platform / "android.jar",
            system,
        )
        verify_compilation(platform, system, jdk, work / "build-tools", work, version)
    print(f"SDK Platform {version} and System stubs verified")


if __name__ == "__main__":
    main()
