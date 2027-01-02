"""Verify the released SDK layout and compile against both API surfaces."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from build import SDK_ANNOTATIONS, extract, signature_classes, snapshot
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


def core_classes(lock: Lock) -> set[str]:
    core = set(snapshot(lock, "core-classes.txt").read_text().splitlines())
    if "Generated.java" in lock["files"]:
        core.add("javax/annotation/processing/Generated.class")
    for lambda_source in snapshot(lock, "lambda-sources.txt").read_text().splitlines():
        name = lambda_source.removeprefix("java/").removesuffix(".java")
        if name == "java/lang/EnumDesc":
            name = "java/lang/Enum$EnumDesc"
        core.add(name + ".class")
        if name == "java/lang/constant/DirectMethodHandleDesc":
            core.add(name + "$Kind.class")
    return core


def verify_layout(platform: Path, system: Path, lock: Lock) -> None:
    version = lock["version"]
    for filename in ("public.txt", "system.txt", "metalava-annotations.tar.gz"):
        fetch(filename, lock["files"][filename])
    public = signature_classes(cached("public.txt"))
    system_delta = signature_classes(cached("system.txt"))
    for name in lock["snapshots"]:
        if Path(name).name == "system-declarations.txt":
            system_delta |= signature_classes(ROOT / name)
    stub_sources = lock["files"]["aosp-public-stub-sources.jar"]
    with tarfile.open(cached("metalava-annotations.tar.gz")) as sources:
        annotations = {
            name
            for name in (
                *SDK_ANNOTATIONS,
                "android/annotation/FlaggedApi.class",
                "android/annotation/RequiresFlag.class",
            )
            if name.removesuffix(".class") + ".java" in sources.getnames()
        }
    if lock["files"]["metalava-annotations.tar.gz"]["role"] == "compile-annotations":
        annotations.clear()
    notices = {
        name: spec["sha256"]
        for name, spec in lock["files"].items()
        if spec["role"] == "stub-notice"
    }
    notices.update(lock.get("generated_notices", {}))
    assert notices, f"Missing libcore notice digests for SDK {version}"
    data = platform / "data"
    major, _, minor = version.partition(".")
    core_jar = platform / "core-for-system-modules.jar"
    if int(major) < 30:
        assert not core_jar.exists()
        fonts = data / "fonts"
        for name in (fonts / "fontsInSdk.txt").read_text().splitlines():
            assert (fonts / name).stat().st_size > 0, name
        assert (data / "tzdata").read_bytes().startswith(b"tzdata")
    for index, value in (
        ("activity_actions", "android.intent.action.VIEW"),
        ("broadcast_actions", "android.intent.action.BOOT_COMPLETED"),
        ("categories", "android.intent.category.DEFAULT"),
        ("features", "android.hardware.camera"),
        (
            "service_actions",
            "android.service.autofill.AutofillService"
            if int(major) >= 26
            else "android.service.notification.NotificationListenerService",
        ),
    ):
        assert value in (data / f"{index}.txt").read_text().splitlines(), index
    optional = platform / "optional"
    libraries = json.loads((optional / "optional.json").read_bytes())
    expected = {"org.apache.http.legacy"}
    if int(major) >= 28:
        expected.update(
            ("android.test.base", "android.test.mock", "android.test.runner")
        )
    if int(major) >= 29:
        expected.add("android.car")
    assert {(lib["name"], lib["jar"]) for lib in libraries} == {
        (name, f"{name}.jar") for name in expected
    }
    assert {p.stem for p in optional.glob("*.jar")} == expected
    for path in (
        platform / "android.jar",
        core_jar if int(major) >= 30 else data / "layoutlib.jar",
        system,
        *(optional / lib["jar"] for lib in libraries),
        platform / "uiautomator.jar",
    ):
        with ZipFile(path) as archive:
            assert archive.testzip() is None, path
            classes = {n for n in archive.namelist() if n.endswith(".class")}
            assert classes, path
            if path.name in {"android.jar", "core-for-system-modules.jar"}:
                for name, digest in notices.items():
                    notice = archive.read(f"NOTICES/{name}")
                    assert sha256(notice).hexdigest() == digest, (path, name)
            if path.name == "android.jar":
                assert "resources.arsc" in archive.namelist()
                assert any(
                    n.startswith("assets/") and not n.endswith("/")
                    for n in archive.namelist()
                ), path
                if stub_sources["role"] == "public-api-sources":
                    assert public | annotations <= classes
                    public = classes - annotations
                    inventory = "\n".join(sorted(public)).encode()
                    digest = sha256(inventory).hexdigest()
                    assert digest == stub_sources["classes_sha256"], digest
                else:
                    expected = public | annotations
                    assert classes == expected, classes ^ expected
            elif path == system:
                combined = public | system_delta
                assert classes == combined, classes ^ combined
            elif path.name == "layoutlib.jar":
                assert "com/android/layoutlib/bridge/Bridge.class" in classes
            elif path == core_jar:
                core = core_classes(lock)
                assert classes == core, classes ^ core
                for spec in lock["files"].values():
                    if member := spec.get("core_source"):
                        assert (
                            sha256(archive.read(member)).hexdigest() == spec["sha256"]
                        )

    properties = (platform / "source.properties").read_text().splitlines()
    assert f"AndroidVersion.ApiLevel={version}" in properties
    assert f"Pkg.Revision={lock['revision']}" in properties
    assert f"AndroidVersion.ExtensionLevel={lock['extension_level']}" in properties
    build = (platform / "build.prop").read_text().splitlines()
    assert f"ro.build.version.sdk={major}" in build
    if "android/os/Build$VERSION_CODES_FULL.class" in public or minor:
        assert f"ro.build.version.sdk_full={major}.{minor or '0'}" in build
    assert "AndroidVersion.IsBaseSdk=true" in properties
    for directory in ("skins", "templates"):
        assert (platform / directory / "NOTICE.txt").is_file()
    if int(major) >= 26:
        assert (data / "annotations.zip").is_file()
        history = ElementTree.parse(data / "api-versions.xml")
        activity = history.find("class[@name='android/app/Activity']")
        assert activity is not None and activity.get("since") == "1"
    with ZipFile(platform / "android-stubs-src.jar") as source:
        root = "src/" if int(major) < 29 else ""
        for name in ("android/app/Activity.java", "java/lang/Object.java"):
            assert root + name in source.namelist()
        if int(major) == 28:
            assert root + "android/nfc/overview.html" in source.namelist()


def verify_compilation(
    platform: Path, system: Path, jdk: Path, build_tools: Path, work: Path, version: str
) -> None:
    javac = jdk / "bin/javac"
    public = platform / "android.jar"
    major, _, minor = version.partition(".")
    with ZipFile(public) as archive:
        full = "android/os/Build$VERSION_CODES_FULL.class" in archive.namelist()
    assert full or not minor
    expected = int(major) * 100000 + int(minor or "0") if full else int(major)
    for jar in (public, system):
        constants = run(
            jdk / "bin/javap",
            "-classpath",
            jar,
            "-constants",
            "android.os.Build$VERSION_CODES_FULL"
            if full
            else "android.os.Build$VERSION_CODES",
        )
        latest = max(
            int(line.split(" = ")[1].rstrip(";"))
            for line in constants.splitlines()
            if "public static final int " in line and " CUR_DEVELOPMENT " not in line
        )
        assert latest == expected, jar
        if int(major) >= 26:
            parent = run(
                jdk / "bin/javap", "-classpath", jar, "android.net.NetworkSpecifier"
            )
            for method in (
                "canBeSatisfiedBy(android.net.NetworkSpecifier)",
                "redact()",
            ):
                assert (method in parent) == (jar == system and int(major) >= 30), (
                    jar,
                    method,
                )
    with ZipFile(system) as archive:
        assert ("android/provider/DeviceConfig.class" in archive.namelist()) == (
            int(major) >= 29
        )
    if int(major) >= 30:
        processor = run(
            jdk / "bin/javap", "-classpath", system, "android.webkit.PacProcessor"
        )
        assert "android.webkit.PacProcessor getInstance();" in processor
    # API 34 lists this method in removed.txt. API 35 restored it in current.txt
    # even though the implementation still carries @hide.
    optional = platform / "optional"
    mock = optional / "android.test.mock.jar" if int(major) >= 28 else public
    methods = run(
        jdk / "bin/javap", "-classpath", mock, "android.test.mock.MockPackageManager"
    )
    assert ("void updateInstantAppCookie(byte[]);" in methods) == (int(major) >= 26)
    assert ("public boolean setInstantAppCookie(byte[]);" in methods) == (
        int(major) >= 35
    )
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
    run(
        javac,
        *args,
        "-bootclasspath",
        public,
        "-classpath",
        os.pathsep.join(str(path) for path in sorted(optional.glob("*.jar"))),
        TESTS / "PublicSdk.java",
    )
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
    values = TESTS / "resources/values"
    resources = [values / "strings.xml"]
    if int(major) >= 27:
        resources.append(values / "cutout.xml")
    run(aapt2, "compile", "-o", compiled, *resources)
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
            version.partition(".")[0],
            platform / "android.jar",
            system,
        )
        verify_compilation(platform, system, jdk, work / "build-tools", work, version)
    print(f"SDK Platform {version} and System stubs verified")


if __name__ == "__main__":
    main()
