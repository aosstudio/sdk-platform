"""Build an SDK platform and its accompanying System API stubs."""

from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
from shutil import copyfile, copytree, rmtree
import subprocess
import tarfile
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_common.fetch import sha256_file

from inputs import (
    HOST_TRIPLET,
    OUT,
    ROOT,
    Lock,
    cached,
    fetch_all,
    read_lock,
)

WORK = OUT / "build"
SOURCES = WORK / "sources"
TOOLS = WORK / "tools"
JDK = TOOLS / "jdk"
TMP = WORK / "tmp"
ARCHIVE_DATE = datetime.fromtimestamp(read_lock()["source_epoch"], UTC)
HOST_TOOLS = "aosstudio-aosp-host-tools"
TOOLS_VERSION = "17.0.0_r1"
COMMANDS = {
    "metalava": "java",
    "sdkparcelables": "java",
    "aapt2": "generators",
    "merge_zips": "bootstrap",
    "soong_zip": "bootstrap",
}
ANNOTATIONS = WORK / "stub-annotations.jar"
STUB_LICENSES = ("icu-LICENSE", "libcore-LICENSE")
SDK_ANNOTATIONS: tuple[str, ...] = (
    "android/annotation/NonNull.class",
    "android/annotation/Nullable.class",
    "androidx/annotation/RecentlyNonNull.class",
    "androidx/annotation/RecentlyNullable.class",
)


def tool(command: str) -> Path:
    group = COMMANDS[command]
    host_suffix = "" if group == "java" else f"-{HOST_TRIPLET}"
    directory = f"{HOST_TOOLS}-{group}-{TOOLS_VERSION}{host_suffix}"
    return TOOLS / directory / "bin" / command


def run(command: Path | str, *args: Path | str) -> None:
    env = os.environ | {
        "JAVA_HOME": str(JDK),
        "PATH": f"{JDK / 'bin'}:{os.environ['PATH']}",
        "JAVA_TOOL_OPTIONS": f'-XX:ActiveProcessorCount=8 -Djava.io.tmpdir="{TMP}"',
        "TMPDIR": str(TMP),
        "LC_ALL": "C",
        "TZ": "UTC",
    }
    for name in ("JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH"):
        env.pop(name, None)
    subprocess.run([command, *args], cwd=WORK, env=env, check=True)


def extract(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(source) as archive:
        archive.extractall(destination, filter="data")


def stage(lock: Lock) -> None:
    notices = WORK / "NOTICES"
    texts = {}
    for name, spec in lock["files"].items():
        if spec["role"] in {"source", "compile-annotations", "doclava-values"} or (
            spec["role"] == "framework-override" and name.endswith(".tar.gz")
        ):
            extract(cached(name), SOURCES / name.removesuffix(".tar.gz"))
        elif spec["role"] == "stub-notice":
            notices.mkdir(exist_ok=True)
            copyfile(cached(name), notices / name)
        elif spec["role"] == "notice-text":
            texts[name] = cached(name).read_text()
        elif spec["role"] == "tool" and name.startswith("aosstudio-jdk-"):
            extract(cached(name), JDK)
        elif spec["role"] == "tool":
            extract(cached(name), TOOLS)

    for name in lock.get("generated_notices", {}):
        # Soong's gen_notice groups each license text under its module attributions.
        texts["Apache-2"] = (ROOT / "LICENSE").read_text()
        texts["libcore-LICENSE"] = cached("libcore-LICENSE").read_text()
        template = snapshot(lock, name + ".in").read_text()
        notices.mkdir(exist_ok=True)
        (notices / name).write_text(template.format_map(texts))
    if notices.is_dir():
        archive = WORK / "notices-for-stubs.jar"
        run(tool("soong_zip"), "-o", archive, "-C", WORK, "-D", notices)


def jar(output: Path, content: Path) -> None:
    run(
        JDK / "bin/jar",
        "--create",
        "--date",
        ARCHIVE_DATE.isoformat(),
        "--file",
        output,
        "-C",
        content,
        ".",
    )


def javac_options(
    classes: Path, classpath: Sequence[Path], source_level: str = "8"
) -> list[Path | str]:
    classes.mkdir(parents=True, exist_ok=True)
    return [
        "-source",
        source_level,
        "-target",
        source_level,
        "-Xlint:-options",
        "-encoding",
        "UTF-8",
        "-proc:none",
        "-classpath",
        os.pathsep.join(map(str, classpath)),
        "-d",
        classes,
    ]


def javac(
    name: str,
    files: Iterable[Path],
    classes: Path,
    classpath: Sequence[Path],
    *,
    source_level: str = "8",
) -> None:
    argfile = WORK / f"{name}.args"
    argfile.write_text(
        "".join(f'"{source}"\n' for source in sorted(files)), encoding="utf-8"
    )
    run(
        JDK / "bin/javac",
        "-J-Xmx3g",
        *javac_options(classes, classpath, source_level),
        f"@{argfile}",
    )


def compile_stubs(
    name: str, signatures: Sequence[Path], classpath: Sequence[Path], output: Path
) -> Path:
    source = WORK / "stubs" / name
    print(f"Building {name} stubs", flush=True)
    run(
        tool("metalava"),
        "-J-Xmx3g",
        "--no-color",
        "--jdk-home",
        JDK,
        "--source-files",
        ",".join(map(str, signatures)),
        "--classpath",
        os.pathsep.join(map(str, classpath)),
        "--hide",
        "UnresolvedImport",
        "--include-annotations",
        # Before platform nullability annotations, all packages used warnings.
        "--force-convert-to-warning-nullability-annotations",
        "java.*:org.json"
        if (SOURCES / "metalava-annotations/android/annotation/NonNull.java").exists()
        else "*",
        "--exclude-annotation",
        "androidx.annotation.RestrictedForEnvironment",
        "--stubs",
        source,
    )
    if name in {"org.apache.http.legacy", "uiautomator"}:
        module = "apache-http" if name == "org.apache.http.legacy" else name
        doclava_stubs(source, module)
    classes = WORK / "classes" / name
    run(
        JDK / "bin/java",
        "-Xmx3g",
        ROOT / "scripts/CompileStubs.java",
        source,
        *javac_options(classes, classpath),
    )
    jar(output, classes)
    return source


def source_groups(signature: Path) -> dict[str, list[str]]:
    # Keep nested classes in the same compilation unit as their outer class.
    groups: dict[str, list[str]] = {}
    for line in signature.read_text().splitlines():
        if line.startswith("package "):
            package = line.split()[1].replace(".", "/")
        elif match := re.match(r"^  .*?\b(?:class|interface|enum) ([\w$]+).*\{$", line):
            key = f"{package}/{match[1]}.java"
            groups.setdefault(key, []).append(line)
        elif line.startswith("    "):
            groups[key].append(line)
    return groups


def public_signatures(
    api: Path, source_role: str, system: list[Path], lock: Lock
) -> tuple[Path, Path]:
    public = api / "public.txt"
    baseline = WORK / "signature-classes.jar"
    generated = compile_stubs("signature", [public], [ANNOTATIONS], baseline)
    combined = WORK / "system-signature-classes.jar"
    compile_stubs("system-signature", [public, *system], [ANNOTATIONS], combined)
    upstream = WORK / "upstream-public-stubs"
    # Javadoc imports may reference System types absent from the public API.
    candidate = WORK / "snapshot.jar"
    classes = WORK / "classes/snapshot"
    previous = api / "previous-public.txt"
    excluded: set[str] = set()
    source_packages: set[str] = set()
    roots: list[tuple[str, Path]] = []
    current: dict[str, list[str]] = {}
    updated: set[str] = set()
    if previous.is_file():
        # Reuse unchanged units from the nearest available source snapshot.
        prior = source_groups(previous)
        current = source_groups(public)
        updated = {name for name in current if current[name] != prior.get(name)}
        # An override can change owners without changing a signature file.
        overrides = api / "overrides"
        overrides.mkdir(exist_ok=True)
        for spec in lock["files"].values():
            updated.update(spec.get("overrides", []))
        updated.update(
            p.relative_to(overrides).as_posix() for p in overrides.rglob("*.java")
        )
        for name, spec in lock["files"].items():
            if spec["role"] not in {
                "doclava-values",
                "framework-override",
            } or not name.endswith(".tar.gz"):
                continue
            url = spec["url"].removesuffix(".tar.gz")
            prefix = re.split(r"/(?:java|src)/", url)[-1]
            tree = SOURCES / name.removesuffix(".tar.gz")
            roots.append((prefix, tree))
            for unit in sorted(updated):
                source = tree / unit.removeprefix(prefix + "/")
                target = overrides / unit
                if source.is_file() and not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    copyfile(source, target)
        excluded = prior.keys() - current.keys()
        source_packages = {name.rpartition("/")[0] for name in current}
    with ZipFile(cached("aosp-public-stub-sources.jar")) as archive:
        sources = []
        for name in archive.namelist():
            if name.endswith(".html"):
                archive.extract(name, upstream)
            if not name.endswith(".java"):
                continue
            unit = name.removeprefix("src/")
            if unit in updated or unit in excluded:
                continue
            if source_packages and unit.rpartition("/")[0] not in source_packages:
                continue
            # Hidden base classes are absent from the signatures. When we
            # have the package sources, keep only helpers from this release.
            if roots and unit not in current:
                candidates = [
                    tree / unit.removeprefix(prefix + "/")
                    for prefix, tree in roots
                    if unit.startswith(prefix + "/")
                ]
                if any(p.parent.is_dir() for p in candidates) and not any(
                    p.is_file() for p in candidates
                ):
                    continue
            source = Path(archive.extract(name, upstream))
            # Some source JARs include the annotation helpers. Compile against
            # the same helpers as the signatures and export them only once.
            if unit.removesuffix(".java") + ".class" in SDK_ANNOTATIONS:
                continue
            # Documentation can import generated aconfig classes outside both APIs.
            # Omit those imports only from the compilation copy.
            content = source.read_bytes()
            cleaned = re.sub(rb"(?m)^import [\w.]+\.flags\.Flags;\r?\n", b"", content)
            if cleaned != content:
                source = WORK / "compile-stubs" / source.relative_to(upstream)
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(cleaned)
            sources.append(source)
    for unit in sorted(updated):
        target = upstream / "src" / unit
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(generated / unit, target)
        sources.append(target)
    javac("snapshot", sources, classes, [ANNOTATIONS, combined])
    jar(candidate, classes)
    implementations = sorted((api / "overrides").rglob("*.java"))
    declared_overrides = WORK / "declared-overrides.tsv"
    run(
        JDK / "bin/java",
        "-Xmx3g",
        "--class-path",
        cached("asm-9.9.jar"),
        ROOT / "scripts/DeclaredOverrides.java",
        baseline,
        upstream,
        ANNOTATIONS,
        declared_overrides,
        combined,
        candidate,
        WORK / "snapshot-matches.txt",
        source_role,
        *implementations,
    )
    if implementations:
        javac("snapshot", sources, classes, [ANNOTATIONS, combined])
        jar(candidate, classes)
    methods: dict[str, list[str]] = {}
    for entry in declared_overrides.read_text(encoding="utf-8").splitlines():
        owner, _, _, declaration = entry.split("\t", 3)
        methods.setdefault(owner, []).append(f"    method {declaration};")

    class_header = re.compile(r"^  .*\b(?:class|interface|enum) ([\w.$]+)(?=[ <{]).*{$")
    packages: dict[str, list[str]] = {}
    package = ""
    for line in public.read_text().splitlines():
        if line.startswith("package "):
            package = line.removeprefix("package ").removesuffix(" {")
        elif match := class_header.fullmatch(line):
            owner = f"{package.replace('.', '/')}/{match[1].replace('.', '$')}"
            if owner in methods:
                packages.setdefault(package, []).extend(
                    [line, *methods.pop(owner), "  }", ""]
                )
    if methods:
        raise ValueError(f"No public API class for {', '.join(sorted(methods))}")

    supplement = WORK / "public-declared-methods.txt"
    text = ["// Signature format: 2.0", ""]
    for package, declarations in packages.items():
        text.extend([f"package {package} {{", "", *declarations, "}", ""])
    supplement.write_text("\n".join(text), encoding="utf-8")
    return public, supplement


def remote_color_overlay(lock: Lock, framework: Path) -> list[str | Path]:
    if not (framework / "remote_color_resources_res").is_dir():
        return []
    aapt2 = tool("aapt2")
    overlay = WORK / "remote-colors-compiled.zip"
    colors = WORK / "remote-theme-colors.zip"
    colors_apk = WORK / "remote-theme-colors.apk"
    remote = WORK / "remote-raw-res"
    run(
        aapt2,
        "compile",
        "--dir",
        framework / "remote_color_resources_res",
        "-o",
        colors,
    )
    run(
        aapt2,
        "link",
        "-o",
        colors_apk,
        "--manifest",
        framework / "RemoteThemeColorsAndroidManifest.xml",
        colors,
    )
    (remote / "raw").mkdir(parents=True, exist_ok=True)
    (remote / "values").mkdir(exist_ok=True)
    with ZipFile(colors_apk) as archive:
        (remote / "raw/remote_views_color_resources.arsc").write_bytes(
            archive.read("resources.arsc")
        )
    copyfile(
        framework / "remote_color_resources_res/symbols.xml",
        remote / "values/symbols.xml",
    )
    for path in lock["snapshots"]:
        if Path(path).parent.parent.name == "dynamic-colors":
            target = remote / Path(path).parent.name
            target.mkdir(exist_ok=True)
            copyfile(ROOT / path, target / Path(path).name)
    run(aapt2, "compile", "--dir", remote, "-o", overlay)
    return ["-R", overlay]


def implicit_attributes(framework: Path) -> list[Path]:
    # Legacy AAPT also declared untyped styleable entries. AAPT2 treats them
    # as references, even in legacy mode. Preserve any explicit definition.
    declared: set[str] = set()
    referenced: set[str] = set()
    for path in (framework / "res/values").glob("attrs*.xml"):
        root = ElementTree.parse(path)
        declared.update(attr.attrib["name"] for attr in root.findall("attr"))
        for attr in root.findall("declare-styleable/attr"):
            name = attr.attrib["name"]
            if ":" not in name:
                referenced.add(name)
                if "format" in attr.attrib or len(attr):
                    declared.add(name)
    missing = referenced - declared
    if not missing:
        return []
    values = WORK / "implicit/values/attrs.xml"
    values.parent.mkdir(parents=True)
    resources = ElementTree.Element("resources")
    for name in sorted(missing):
        ElementTree.SubElement(resources, "attr", name=name)
    ElementTree.ElementTree(resources).write(values, encoding="utf-8")
    archive = WORK / "implicit-attrs.zip"
    run(tool("aapt2"), "compile", values, "-o", archive)
    return [archive]


def public_ids(public: Path, kind: str) -> dict[str, str]:
    body = public.read_text().split(f"class R.{kind} {{", 1)[1].split("\n  }", 1)[0]
    return dict(re.findall(r"field .*? int (\w+) = (\d+);", body))


def complete_attributes(api: Path, values: Path) -> None:
    # A maintenance SDK can publish an attribute after the platform tag.
    # Use the SDK for its ID and the next framework for the value definitions.
    attrs = public_ids(api / "public.txt", "attr")
    published = ElementTree.parse(values / "public.xml")
    existing = {e.attrib["name"] for e in published.findall("public[@type='attr']")}
    newer = ElementTree.parse(api / "next-attrs.xml")
    extra = ElementTree.Element("resources")
    for name in sorted(attrs.keys() - existing):
        attr = newer.find(f".//attr[@name='{name}']")
        if attr is None:
            raise ValueError(f"No framework definition for {name}")
        extra.append(attr)
        ElementTree.SubElement(
            extra, "public", type="attr", name=name, id=f"0x{int(attrs[name]):08x}"
        )
    ElementTree.ElementTree(extra).write(values / "sdk_attrs.xml", encoding="utf-8")


def build_framework(lock: Lock) -> Path:
    framework = SOURCES / "framework-res"
    # Legacy AAPT assigned consecutive IDs to public entries without an id.
    # AAPT2 can fill earlier holes instead. Use the frozen R constants.
    public = framework / "res/values/public.xml"
    if public.is_file():
        tree = ElementTree.parse(public)
        implicit = [e for e in tree.findall("public") if "id" not in e.attrib]
        if implicit:
            ids = {
                kind: public_ids(cached("public.txt"), kind)
                for kind in {e.attrib["type"] for e in implicit}
            }
            for entry in implicit:
                name = entry.attrib["name"].replace(".", "_")
                value = ids[entry.attrib["type"]][name]
                entry.set("id", f"0x{int(value):08x}")
            tree.write(public, encoding="utf-8")
    # AAPT2 takes the private symbol package at link time instead of in XML.
    symbols = framework / "res/values/symbols.xml"
    if symbols.is_file():
        text = symbols.read_text()
        directive = '<private-symbols package="com.android.internal" />'
        if directive in text:
            symbols.write_text(text.replace(directive, ""))
    # Old AAPT accepted apostrophes in unquoted words. Escape only plain
    # string bodies in the compilation tree, after copying the IDE resources.
    strings = framework / "res/values/strings.xml"
    text = strings.read_text()
    escaped = re.sub(
        r'(<string\b[^>]*>)([^<"]*)(</string>)',
        lambda m: m[1] + re.sub(r"(?<=\w)'(?=\w)", r"\\'", m[2]) + m[3],
        text,
    )
    if text != escaped:
        strings.write_text(escaped)
    resources = WORK / "framework-res-compiled.zip"
    apk = WORK / "framework-res.apk"
    aapt2 = tool("aapt2")
    flags = []
    for path in lock["snapshots"]:
        if Path(path).name == "framework-feature-flags.txt":
            flags = ["--feature-flags", f"@{ROOT / path}"]
    print("Compiling framework resources", flush=True)
    run(
        aapt2,
        "compile",
        "--legacy",
        *flags,
        "--dir",
        framework / "res",
        "-o",
        resources,
    )
    api = lock["version"].partition(".")[0]
    run(
        aapt2,
        "link",
        "-o",
        apk,
        "--manifest",
        framework / "AndroidManifest.xml",
        "-A",
        framework / "assets",
        "--private-symbols",
        "com.android.internal",
        "--no-auto-version",
        "--auto-add-overlay",
        "--enable-sparse-encoding",
        "--min-sdk-version",
        api,
        "--target-sdk-version",
        api,
        "--version-code",
        api,
        "--version-name",
        lock["android_version"],
        *flags,
        resources,
        *implicit_attributes(framework),
        *remote_color_overlay(lock, framework),
    )
    return apk


def snapshot(lock: Lock, name: str) -> Path:
    (file,) = (key for key in lock["snapshots"] if Path(key).name == name)
    return ROOT / file


def merge_stub_jar(output: Path, *parts: Path) -> None:
    archive = WORK / "notices-for-stubs.jar"
    if archive.exists():
        parts = (*parts, archive)
    run(tool("merge_zips"), "-j", "-D", output, *parts)


def build_core(lock: Lock, public: Path, output: Path) -> None:
    print("Building core system-module stubs", flush=True)
    lambda_root = SOURCES / "libcore-lambda"
    sources = [
        lambda_root / member
        for member in snapshot(lock, "lambda-sources.txt").read_text().splitlines()
    ]
    lambda_classes = WORK / "classes/lambda"
    # Some libcore releases provide @Generated separately from the public API.
    # JarJar removes @Hide when it is only needed to compile the stubs.
    annotations = [
        cached(name)
        for name in ("Generated.java", "Hide.java")
        if name in lock["files"]
    ]
    javac("lambda", [*sources, *annotations], lambda_classes, [public])
    # Follow libcore's include_srcs for modules packaged with their Java sources.
    for source in annotations:
        if member := lock["files"][source.name].get("core_source"):
            target = lambda_classes / member
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(source, target)
    for source in sources:
        target = lambda_classes / "ojluni/src/lambda" / source.relative_to(lambda_root)
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(source, target)

    raw_lambda = WORK / "lambda-raw.jar"
    jar(raw_lambda, lambda_classes)
    mapped_lambda = raw_lambda
    if "libcore-lambda-rules.txt" in lock["files"]:
        asm = sorted(
            cached(name)
            for name, spec in lock["files"].items()
            if spec["role"] == "java-dependency"
        )
        exclude = {"JarJarMojo.java", "JarJarTask.java", "AntJarProcessor.java"}
        jarjar_source = [
            file
            for module in ("jarjar-java", "jarjar-android")
            for file in (SOURCES / module).rglob("*.java")
            if file.name not in exclude
        ]
        jarjar = WORK / "classes/jarjar"
        javac("jarjar", jarjar_source, jarjar, asm, source_level="17")
        copytree(SOURCES / "jarjar-resources", jarjar, dirs_exist_ok=True)
        mapped_lambda = WORK / "lambda.jar"
        run(
            JDK / "bin/java",
            "-cp",
            os.pathsep.join(map(str, [jarjar, *asm])),
            "com.tonicsystems.jarjar.Main",
            "process",
            cached("libcore-lambda-rules.txt"),
            raw_lambda,
            mapped_lambda,
        )
    core = WORK / "core-public.jar"
    with (
        ZipFile(public) as public_jar,
        ZipFile(core, "w", compression=ZIP_DEFLATED) as archive,
    ):
        for name in snapshot(lock, "core-classes.txt").read_text().splitlines():
            info = ZipInfo(
                name,
                (
                    ARCHIVE_DATE.year,
                    ARCHIVE_DATE.month,
                    ARCHIVE_DATE.day,
                    ARCHIVE_DATE.hour,
                    ARCHIVE_DATE.minute,
                    ARCHIVE_DATE.second,
                ),
            )
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, public_jar.read(name))
    merge_stub_jar(output, core, mapped_lambda)


def assemble_public_jar(public: Path, resources: Path, output: Path) -> None:
    annotations = WORK / "exported-annotations.jar"
    with ZipFile(ANNOTATIONS) as inputs:
        exported = [name for name in SDK_ANNOTATIONS if name in inputs.namelist()]
        if "android/annotation/FlaggedApi.class" in inputs.namelist():
            exported.insert(0, "android/annotation/FlaggedApi.class")
        if "android/annotation/RequiresFlag.class" in inputs.namelist():
            exported.append("android/annotation/RequiresFlag.class")
    run(
        JDK / "bin/java",
        "--class-path",
        os.pathsep.join(
            str(cached(name)) for name in ("asm-9.9.jar", "asm-tree-9.9.jar")
        ),
        ROOT / "scripts/StubAnnotations.java",
        ANNOTATIONS,
        annotations,
        *exported,
    )
    merge_stub_jar(output, public, resources, annotations)


def doclava_members(api: Path) -> dict[str, str]:
    # Metalava emits one declaration per line. Compare overloads by their
    # parameter lists, ignoring the synthetic parameter names in the stubs.
    members = {}
    for line in api.read_text().splitlines():
        if line.startswith("package "):
            package = line.split()[1]
        elif match := re.match(r"^  .*?\b(?:class|interface|enum) ([\w.$]+)", line):
            owner = f"{package}.{match[1]}"
            members[owner] = line
        elif line.startswith("    "):
            members[f"{owner}#{member_key(line)}"] = line
    return members


def member_key(line: str) -> str:
    declaration = line.partition(" = ")[0].partition(" throws ")[0].rstrip(";")
    prefix, _, parameters = declaration.partition("(")
    name = prefix.split()[-1]
    if not parameters:
        return name
    types = re.sub(r" arg\d+\b", "", parameters.partition(")")[0])
    return f"{name}({types.replace(' ', '')})"


def synchronized_override(declaration: str, deprecated: bool) -> str:
    # javac checks that these declarations actually override a released method.
    head, _, tail = (
        declaration.strip().removeprefix("method ").removesuffix(";").partition("(")
    )
    params, _, throws = tail.partition(")")
    args = ", ".join(
        f"{kind} arg{i}" for i, kind in enumerate(params.split(", ")) if kind
    )
    annotations = "@Deprecated " if deprecated else ""
    return f'{annotations}@Override {head}({args}){throws} {{ throw new RuntimeException("Stub!"); }}'


def doclava_stubs(source: Path, module: str) -> None:
    api = optional_api(module)
    # The original UI Automator declarations preserve deprecation metadata
    # even when a corrected signature is needed to compile generic methods.
    original = SOURCES / f"{module}-doclava/current.txt"
    if original.exists():
        api = original
    legacy = api.read_text().startswith("package ")
    if not legacy and module != "apache-http":
        return

    # Doclava marks only explicitly deprecated declarations. Metalava also
    # propagates deprecation to nested types, constructors, methods and fields.
    members = doclava_members(api) if legacy else {}
    # Metalava signatures omit synchronized, including overrides with the
    # same callable signature as their parent. The HTTP library is frozen.
    baseline = members
    if module == "apache-http":
        baseline = doclava_members(
            SOURCES / "apache-http-doclava/apache-http-legacy-current.txt"
        )
    shared = WORK / "api" / f"{module}-shared.txt"
    omitted: set[str] = set()
    if shared.is_file():
        # Doclava pulled these framework dependencies from the SDK classpath
        # before the framework deprecated the HTTP classes.
        for name in shared.read_text().splitlines():
            members[name] = members[name].replace(" deprecated ", " ")
        # Keep external interfaces, but drop parents omitted from this module.
        emitted = {
            ".".join(path.relative_to(source).with_suffix("").parts)
            for path in source.rglob("*.java")
        }
        omitted = {owner for owner in baseline if "#" not in owner} - emitted
    sync: dict[str, dict[str, str]] = {}
    for key, declaration in baseline.items():
        if (
            declaration.startswith("    method ")
            and "synchronized" in declaration.split()
        ):
            owner, method = key.split("#")
            sync.setdefault(owner, {})[method] = declaration

    for file in source.rglob("*.java"):
        package = ".".join(file.relative_to(source).parts[:-1])
        owners = [package]
        lines = []
        missing: dict[str, str] = {}
        for line in file.read_text().splitlines():
            if legacy:
                if line == "@Deprecated":
                    continue
                line = line.removeprefix("@Deprecated ")
            if match := re.match(r"^.*?\b(?:class|interface|enum) (\w+).*\{$", line):
                owner = f"{owners[-1]}.{match[1]}"
                owners.append(owner)
                signature = members.get(owner, "")
                if len(owners) == 2 and "public" in line.split():
                    missing = sync.get(owner, {}).copy()
                    # If a hidden parent was flattened, its public overrides
                    # belong to the visible subclass instead.
                    parent = re.search(r" extends ([\w.]+)", baseline.get(owner, ""))
                    if parent and " extends " not in line:
                        missing.update(sync.get(parent[1], {}))
                # Legacy HTTP exposed fewer interfaces than its implementation.
                separator = (
                    " extends "
                    if omitted and "interface" in line.split()
                    else " implements "
                )
                head, implements, bases = line.partition(separator)
                if legacy and implements and owner in baseline:
                    published = set(baseline[owner].split()) - omitted
                    kept = [
                        base
                        for base in bases.removesuffix(" {").split(", ")
                        if base.partition("<")[0] in published
                    ]
                    line = head + (implements + ", ".join(kept) if kept else "") + " {"
            elif line == "}":
                if len(owners) == 2:
                    for declaration in missing.values():
                        deprecated = (
                            not legacy and "deprecated" in baseline[owners[-1]].split()
                        )
                        lines.append(synchronized_override(declaration, deprecated))
                owners.pop()
                signature = ""
            elif line.startswith(("public ", "protected ")):
                method = member_key(line)
                signature = members.get(f"{owners[-1]}#{method}", "")
                if len(owners) == 2:
                    missing.pop(method, None)
                if (
                    method in sync.get(owners[-1], {})
                    and "synchronized" not in line.split()
                ):
                    line = line.replace(" ", " synchronized ", 1)
                # Metalava drops redundant final on methods of final classes.
                if (
                    signature.startswith("    method ")
                    and "final" in signature.split()
                    and "final" not in line.split()
                ):
                    line = line.replace(" ", " final ", 1)
            else:
                signature = ""
            if "deprecated" in signature.split():
                line = "@Deprecated " + line
            lines.append(line)
        file.write_text("\n".join(lines) + "\n")


def optional_api(module: str) -> Path:
    directory = SOURCES / f"{module}-api"
    if not directory.is_dir():
        directory = SOURCES / f"{module}-doclava"
    api = directory / "current.txt"
    if not api.exists():
        # Older modules prefix the public signature with their library name.
        (api,) = (
            p
            for p in directory.glob("*-current.txt")
            if not p.name.endswith("-system-current.txt")
        )
    return api


def optional_signature(module: str, classpath: Sequence[Path]) -> Path:
    api = optional_api(module)
    java = SOURCES / f"{module}-java"
    if not java.is_dir():
        return signature_file(api, module)

    # Doclava retained the released class list but erased enum, annotation
    # and generic declarations. Read just those classes from their sources.
    roots = [java, SOURCES / f"{module}-src", WORK / "upstream-public-stubs/src"]
    shared = WORK / "api" / f"{module}-shared.txt"
    dependencies = set(shared.read_text().splitlines()) if shared.is_file() else None
    files = []
    for name in sorted(signature_classes(api)):
        if "$" in name:
            continue
        source = name.removesuffix(".class") + ".java"
        path = next(root / source for root in roots if (root / source).is_file())
        if (
            dependencies is not None
            and path.is_relative_to(roots[-1])
            and source[:-5].replace("/", ".") not in dependencies
        ):
            continue
        files.append(str(path.relative_to(WORK)))
    declared = WORK / f"{module}-declared.txt"
    run(
        tool("metalava"),
        "-J-Xmx3g",
        "--no-color",
        "--jdk-home",
        JDK,
        "--source-files",
        ",".join(files),
        "--source-path",
        os.pathsep.join(str(root) for root in roots if root.is_dir()),
        "--classpath",
        os.pathsep.join(map(str, classpath)),
        "--hide",
        "UnresolvedImport",
        "--hide",
        "DeprecationMismatch",
        "--hide",
        "UnclosedInlineTag",
        # The HTTP declarations include package-private parameter types.
        "--hide",
        "ReferencesHidden",
        "--hide",
        "HiddenAbstractMethod",
        "--api",
        declared,
    )
    return declared


def signature_file(api: Path, module: str) -> Path:
    # Doclava signatures predate the format header required by Metalava.
    declarations = api.read_text()
    if declarations.startswith("package "):
        api = WORK / f"{module}.txt"
        api.write_text("// Signature format: 2.0\n" + declarations)
    return api


def http_signatures(api: Path) -> list[Path]:
    supplement = WORK / "api/apache-http-declarations.txt"
    if supplement.is_file():
        return [api, supplement]
    # Older signatures reference package-private types without declaring them.
    package = "android.net.http"
    sources = SOURCES / "apache-http-src/android/net/http"
    if not sources.is_dir():
        return [api]
    references = set(re.findall(r"\bandroid\.net\.http\.(\w+)\b", api.read_text()))
    declarations = []
    for name in sorted(references):
        source = sources / f"{name}.java"
        if not source.is_file():
            continue
        match = re.search(
            rf"^((?:abstract )?class {name}) \{{", source.read_text(), re.M
        )
        if match:
            declarations.append(f"  {match[1]} {{\n  }}")
    support = WORK / "http-package-types.txt"
    lines = [
        "// Signature format: 2.0",
        f"package {package} {{",
        *declarations,
        "}",
        "",
    ]
    support.write_text("\n".join(lines))
    return [api, support]


def optional_libraries(platform: Path, public: Path) -> None:
    optional = platform / "optional"
    names = {"apache-http": "org.apache.http.legacy", "car": "android.car"}
    for source, name in names.items():
        if source == "car" and not (SOURCES / "car-api").is_dir():
            continue
        classpath = [public, ANNOTATIONS]
        signature = optional_signature(source, classpath)
        inputs = http_signatures(signature) if source == "apache-http" else [signature]
        compile_stubs(name, inputs, classpath, optional / f"{name}.jar")

    test_jars: list[Path] = []
    # Before the test libraries split out, their classes lived in android.jar.
    packages = (
        ("base", "mock", "runner")
        if (SOURCES / "android-test-base-api").is_dir()
        else ()
    )
    for package in packages:
        name = f"android.test.{package}"
        classpath = [public, ANNOTATIONS, *test_jars]
        module = SOURCES / f"android-test-{package}"
        if module.is_dir():
            # A source-only extraction loses previously released APIs marked @hide.
            # The signature alone omits overrides of hidden parent methods.
            declared = WORK / f"{name}-declared.txt"
            run(
                tool("metalava"),
                "-J-Xmx3g",
                "--no-color",
                "--jdk-home",
                JDK,
                "--source-path",
                module / "src",
                "--classpath",
                os.pathsep.join(map(str, classpath)),
                "--hide",
                "UnresolvedImport",
                "--hide",
                "DeprecationMismatch",
                "--api",
                declared,
            )
            signatures = [module / "api/current.txt", declared]
        else:
            signatures = [optional_signature(f"android-test-{package}", classpath)]
        library = optional / f"{name}.jar"
        compile_stubs(name, signatures, classpath, library)
        test_jars.append(library)

    classpath = [public, ANNOTATIONS, *test_jars]
    compile_stubs(
        "uiautomator",
        [optional_signature("uiautomator", classpath)],
        classpath,
        platform / "uiautomator.jar",
    )
    libraries = json.loads(cached("optional.json").read_bytes())
    (optional / "optional.json").write_text(
        json.dumps(
            [lib for lib in libraries if (optional / lib["jar"]).is_file()], indent=2
        )
        + "\n"
    )


def platform_data(lock: Lock, platform: Path, api: Path) -> None:
    data = platform / "data"
    dev = SOURCES / "development-sdk"
    data.mkdir()
    optional = platform / "optional"
    optional.mkdir()
    metadata = api / "metadata"
    for path in sorted(metadata.iterdir()):
        folder = platform if path.name in {"build.prop", "framework.aidl"} else data
        copyfile(path, folder / path.name)
    if (api / "api-versions.xml").is_file():
        copyfile(api / "api-versions.xml", data / "api-versions.xml")
    copyfile(dev / "sdk.properties", platform / "sdk.properties")
    resources = SOURCES / "sdk-res"
    copytree(
        resources if resources.is_dir() else SOURCES / "framework-res/res", data / "res"
    )
    fonts = data / "fonts"
    inventory = api / "fontsInSdk.txt"
    if inventory.is_file():
        # Older SDKs selected fonts from the individual AOSP font projects.
        fonts.mkdir()
        copyfile(inventory, fonts / inventory.name)
        selected = set(inventory.read_text().splitlines())
        for name, spec in lock["files"].items():
            if spec["role"] == "sdk-font-tree":
                with tarfile.open(cached(name)) as archive:
                    for entry in archive:
                        if entry.name in selected:
                            archive.extract(entry, fonts, filter="data")
        # Materialize Android's Droid Sans aliases in the SDK archive.
        copyfile(fonts / "Roboto-Regular.ttf", fonts / "DroidSans.ttf")
        copyfile(fonts / "Roboto-Bold.ttf", fonts / "DroidSans-Bold.ttf")
    elif (SOURCES / "sdk-fonts").is_dir():
        copytree(SOURCES / "sdk-fonts", fonts)
    for name, spec in lock["files"].items():
        if spec["role"] == "sdk-font":
            copyfile(cached(name), fonts / name)
    if "Bridge.java" in lock["files"]:
        classes = WORK / "classes/layoutlib"
        (api_jar,) = (
            cached(name)
            for name, spec in lock["files"].items()
            if spec["role"] == "layoutlib-api"
        )
        javac("layoutlib", [cached("Bridge.java")], classes, [api_jar])
        jar(data / "layoutlib.jar", classes)
    if (SOURCES / "binder-headers").is_dir():
        copytree(SOURCES / "binder-headers", optional / "libbinder_ndk_cpp")
    copytree(SOURCES / "development-templates", platform / "templates")
    copytree(
        SOURCES / "development-skins",
        platform / "skins",
        ignore=lambda _root, names: {"NOTICE.txt"} & set(names),
    )
    properties = (dev / "platform_source.prop_template").read_text()
    for key, value in {
        "PLATFORM_VERSION": lock["android_version"],
        "PLATFORM_SDK_VERSION": lock["version"],
        "PLATFORM_SDK_PACKAGE_REVISION": str(lock["revision"]),
        "PLATFORM_SDK_EXTENSION_VERSION": lock["extension_level"],
        "PLATFORM_IS_BASE_SDK": "true",
        "PLATFORM_VERSION_CODENAME": "",
        "PLATFORM_PREVIEW_SDK_VERSION": "0",
        "BETA_SDK_VERSION": "",
    }.items():
        properties = properties.replace("${" + key + "}", value)
    properties = re.sub(
        r"(?m)^Pkg\.Revision=\d+$", f"Pkg.Revision={lock['revision']}", properties
    )
    # Older AOSP templates omit the base platform fields used by the SDK feed.
    if "AndroidVersion.ExtensionLevel=" not in properties:
        properties = properties.rstrip("\n") + (
            f"\nAndroidVersion.ExtensionLevel={lock['extension_level']}\n"
            "AndroidVersion.IsBaseSdk=true\n"
        )
    (platform / "source.properties").write_text(properties)
    for folder in (
        platform,
        data,
        optional,
        platform / "skins",
        platform / "templates",
    ):
        copyfile(dev / "sdk_files_NOTICE.txt", folder / "NOTICE.txt")
    licenses = platform / "licenses"
    licenses.mkdir()
    copyfile(ROOT / "LICENSE", licenses / "AOSStudio-LICENSE")
    copyfile(SOURCES / "framework-res/NOTICE", licenses / "framework-res-NOTICE")
    copyfile(cached("apache-http-NOTICE"), licenses / "apache-http-NOTICE")
    for name, spec in lock["files"].items():
        if spec["role"] == "license":
            copyfile(cached(name), licenses / name)
    for name in STUB_LICENSES:
        copyfile(cached(name), licenses / name)
    copyfile(JDK / "legal/java.base/LICENSE", licenses / "libcore-lambda-LICENSE")


def signature_classes(path: Path) -> set[str]:
    package = ""
    classes = set()
    for line in path.read_text().splitlines():
        if line.startswith("package "):
            package = line.split()[1].replace(".", "/")
        elif match := re.match(
            r"^  .*?\b(?:class|interface|enum) ([\w.$]+)(?=[ <{]).*{$", line
        ):
            classes.add(package + "/" + match[1].replace(".", "$") + ".class")
    return classes


def framework_aidl(platform: Path, api: Path) -> None:
    # The frozen inventory includes in-flight parcelables. Keep the SDK snapshot's
    # declarations and accept additions backed by the release's System sources.
    source = api / "system-current.txt"
    if not source.exists():
        return
    declared = {
        name.removesuffix(".class").replace("/", ".").replace("$", ".")
        for name in signature_classes(source)
    }
    snapshot_lines = set(cached("snapshot-framework.aidl").read_text().splitlines())
    inventory = platform / "framework.aidl"
    inventory.write_text(
        "".join(
            line
            for line in inventory.read_text().splitlines(keepends=True)
            if line.rstrip() in snapshot_lines
            or line.split()[-1].removesuffix(";") in declared
        )
    )


def sdk_values(lock: Lock, data: Path) -> None:
    # Metalava sees @SdkConstant even on hidden and System-only declarations.
    # Replace the earlier owners' contributions without losing other modules.
    for role in ("sdk-values-base", "sdk-values", "doclava-values"):
        excluded: Counter[str] = Counter()
        source = SOURCES / role
        for name, spec in lock["files"].items():
            if spec["role"] != role:
                continue
            if spec.get("format") == "gitiles-tree":
                tree = SOURCES / name.removesuffix(".tar.gz")
                if not tree.exists():
                    extract(cached(name), tree)
                # SDK constants can be hidden. Include their declaring sources
                # and the annotation definition, without loading entire modules.
                for file in tree.rglob("*.java"):
                    text = file.read_text()
                    if file.name != "SdkConstant.java" and "@SdkConstant" not in text:
                        continue
                    if role == "doclava-values":
                        # Doclava tested the field's Javadoc, even on a hidden class.
                        for block in text.split("/**")[1:]:
                            doc, _, declaration = block.partition("*/")
                            if "@hide" in doc or "@removed" in doc:
                                value = re.match(
                                    r'[^;{}]*?@SdkConstant\s*\([^;]*?=\s*"([^"]+)"\s*;',
                                    declaration,
                                )
                                if value:
                                    excluded[value[1]] += 1
                    package = re.search(r"^package ([\w.]+);", text, re.M)
                    if package:
                        folder = source / package[1].replace(".", "/")
                        folder.mkdir(parents=True, exist_ok=True)
                        copyfile(file, folder / file.name)
                continue
            target = source / spec["url"].split("/java/")[1].split("?")[0]
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(cached(name), target)
        if not source.exists():
            continue
        output = WORK / role
        # These are partial framework sources. Only extract the SDK indexes.
        checks = (
            "HiddenAbstractMethod",
            "ReferencesHidden",
            "UnresolvedImport",
            "DeprecationMismatch",
            "BroadcastBehavior",
            "RequiresPermission",
            "SdkConstant",
            "Todo",
            "UnclosedInlineTag",
        )
        run(
            tool("metalava"),
            "-J-Xmx3g",
            "--no-color",
            "--jdk-home",
            JDK,
            "--source-path",
            source,
            "--classpath",
            os.pathsep.join(
                map(str, [ANNOTATIONS, WORK / "system-signature-classes.jar"])
            ),
            *(arg for check in checks for arg in ("--hide", check)),
            "--sdk-values",
            output,
        )
        for path in output.glob("*.txt"):
            # Distinct fields can publish the same action string.
            values = Counter(path.read_text().splitlines())
            values -= excluded
            if not values or path.name == "widgets.txt":
                continue
            index = data / path.name
            entries = (
                Counter(index.read_text().splitlines()) if index.exists() else Counter()
            )
            if role == "sdk-values-base":
                entries -= values
            else:
                entries |= values
            index.write_text(
                "".join(entry + "\n" for entry in sorted(entries.elements()))
            )


def trim_history(path: Path, public: Path, level: int) -> None:
    # Preview histories can assign already released R fields to the next API.
    fields = public_ids(public, "attr")
    history = ElementTree.parse(path)
    for owner in list(history.getroot()):
        if int(owner.get("since", "1")) > level:
            history.getroot().remove(owner)
            continue
        for member in list(owner):
            if int(member.get("since", "1")) > level:
                if (
                    owner.get("name") == "android/R$attr"
                    and member.tag == "field"
                    and member.get("name") in fields
                ):
                    member.set("since", str(level))
                else:
                    owner.remove(member)
        for entry in [owner, *owner]:
            for key in ("deprecated", "removed"):
                if int(entry.get(key, "0")) > level:
                    del entry.attrib[key]
    history.write(path, encoding="utf-8", xml_declaration=True)


def finalize_history(data: Path, level: int) -> None:
    # Preview histories can date finalized members one API level too late.
    # Only accept dates confirmed by the next SDK for the same member.
    path = data / "api-versions.xml"
    history = ElementTree.parse(path)
    later = ElementTree.parse(cached("next-api-versions.xml"))
    classes = {c.attrib["name"]: c for c in later.findall("class")}
    for owner in history.findall("class"):
        final = classes.get(owner.attrib["name"])
        if final is None:
            continue
        members = {(m.tag, m.attrib["name"]): m for m in final}
        for member in owner:
            match = members.get((member.tag, member.attrib["name"]))
            if match is None:
                continue
            for key in ("since", "deprecated"):
                value = match.get(key)
                if value and int(value) <= level < int(member.get(key, "0")):
                    member.set(key, value)
    history.write(path, encoding="utf-8", xml_declaration=True)


def optional_history(platform: Path, data: Path) -> None:
    # The frozen framework history and the separately shipped libraries can
    # have different release dates. Use the SDK snapshot for library owners.
    owners: set[str] = set()
    for library in (platform / "optional").glob("*.jar"):
        with ZipFile(library) as archive:
            owners.update(
                n.removesuffix(".class")
                for n in archive.namelist()
                if n.endswith(".class")
            )
    snapshot_history = ElementTree.parse(cached("optional-history.xml"))
    entries = {
        c.attrib["name"]: c
        for c in snapshot_history.findall("class")
        if c.attrib["name"] in owners
    }
    history = ElementTree.parse(data / "api-versions.xml")
    root = history.getroot()
    for i, entry in enumerate(root):
        if entry.tag == "class" and entry.attrib["name"] in entries:
            root[i] = entries[entry.attrib["name"]]
    history.write(data / "api-versions.xml", encoding="utf-8", xml_declaration=True)


def sdk_annotations(data: Path, public: Path) -> None:
    # Drop annotations for withdrawn preview classes, including nested types.
    with ZipFile(WORK / "snapshot.jar") as preview, ZipFile(public) as final:
        withdrawn = {
            name.removesuffix(".class").replace("/", ".").replace("$", ".")
            for name in set(preview.namelist()).difference(final.namelist())
            if name.endswith(".class")
        }
    if not withdrawn:
        return
    with (
        ZipFile(cached("annotations.zip")) as source,
        ZipFile(data / "annotations.zip", "w") as output,
    ):
        for info in source.infolist():
            content = source.read(info)
            root = ElementTree.fromstring(content)
            items = root.findall("item")
            for item in items:
                if item.attrib["name"].split()[0] in withdrawn:
                    root.remove(item)
            if len(root):
                if len(root) != len(items):
                    content = ElementTree.tostring(
                        root, encoding="utf-8", xml_declaration=True
                    )
                output.writestr(info, content)


def build(lock: Lock) -> None:
    version = lock["version"]
    api = WORK / "api"
    copytree(ROOT / "api" / version, api)
    for path in lock["snapshots"]:
        if (
            Path(path).name in {"apache-http-declarations.txt", "fontsInSdk.txt"}
            and not (api / Path(path).name).exists()
        ):
            copyfile(ROOT / path, api / Path(path).name)
    for name, spec in lock["files"].items():
        if spec["role"] in {"api", "next-history"}:
            copyfile(cached(name), api / name)
        elif spec["role"] == "framework-override" and name.endswith(".java"):
            unit = spec["url"].split("/java/")[1].split("?")[0]
            target = api / "overrides" / unit
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(cached(name), target)
        elif spec["role"] == "platform-metadata":
            copyfile(cached(name), api / "metadata" / name)
    platform = WORK / f"android-{version}"
    platform.mkdir()
    if (api / "next-attrs.xml").is_file():
        complete_attributes(api, SOURCES / "framework-res/res/values")
    platform_data(lock, platform, api)

    annotation_classes = WORK / "classes/annotations"
    javac(
        "annotations",
        (SOURCES / "metalava-annotations").rglob("*.java"),
        annotation_classes,
        [],
    )
    jar(ANNOTATIONS, annotation_classes)
    public = WORK / "public-classes.jar"
    source_role = lock["files"]["aosp-public-stub-sources.jar"]["role"]
    system_api = [signature_file(api / "system.txt", "system")]
    if (api / "system-declarations.txt").is_file():
        system_api.append(api / "system-declarations.txt")
    signatures = public_signatures(api, source_role, system_api, lock)
    upstream = WORK / "upstream-public-stubs"
    released = source_role == "public-api-sources"
    if not released and (WORK / "snapshot-matches.txt").read_text() == "false":
        print("Public API input: frozen signatures", flush=True)
        public_src = compile_stubs("public", signatures, [ANNOTATIONS], public)
        for info in upstream.rglob("package-info.java"):
            target = public_src / info.relative_to(upstream)
            if target.parent.is_dir():
                copyfile(info, target)
    else:
        print("Public API input: source snapshot", flush=True)
        public_src = upstream
        copyfile(WORK / "snapshot.jar", public)
    jar(platform / "android-stubs-src.jar", public_src)
    resources = build_framework(lock)
    if lock["files"]["metalava-annotations.tar.gz"]["role"] == "compile-annotations":
        merge_stub_jar(platform / "android.jar", public, resources)
    else:
        assemble_public_jar(public, resources, platform / "android.jar")
    if "libcore-lambda.tar.gz" in lock["files"]:
        build_core(lock, public, platform / "core-for-system-modules.jar")
    optional_libraries(platform, public)
    data = platform / "data"
    framework_aidl(platform, api)
    sdk_values(lock, data)
    history = lock["files"].get("api-versions.xml")
    if history and history["role"] == "next-history":
        trim_history(data / "api-versions.xml", api / "public.txt", int(version))
    if "next-api-versions.xml" in lock["files"]:
        finalize_history(data, int(version.partition(".")[0]))
    if "optional-history.xml" in lock["files"]:
        optional_history(platform, data)
    if "annotations.zip" in lock["files"]:
        sdk_annotations(data, public)

    system = WORK / f"aosstudio-system-stubs-{version}.jar"
    compile_stubs("system", [*signatures, *system_api], [ANNOTATIONS], system)
    notices = WORK / "system-update/META-INF"
    notices.mkdir(parents=True)
    if released:
        # Keep the published Java declarations for types with no System delta.
        system_types = set().union(*(signature_classes(path) for path in system_api))
        with ZipFile(public) as archive:
            for name in archive.namelist():
                if name.endswith(".class") and name not in system_types:
                    archive.extract(name, notices.parent)
    copyfile(ROOT / "LICENSE", notices / "LICENSE")
    for name in STUB_LICENSES:
        copyfile(cached(name), notices / name)
    copyfile(SOURCES / "development-sdk/sdk_files_NOTICE.txt", notices / "NOTICE")
    run(
        JDK / "bin/jar",
        "--update",
        "--date",
        ARCHIVE_DATE.isoformat(),
        "--file",
        system,
        "-C",
        notices.parent,
        ".",
    )

    package = WORK / f"aosstudio-sdk-platform-{version}.zip"
    run(tool("soong_zip"), "-o", package, "-C", WORK, "-D", platform)
    dist = OUT / "dist"
    dist.mkdir(exist_ok=True)
    for artifact in (package, system):
        artifact.replace(dist / artifact.name)
        print(dist / artifact.name)


def main() -> None:
    os.umask(0o022)
    lock = read_lock()
    for name, expected in lock["snapshots"].items():
        if sha256_file(ROOT / name) != expected:
            raise ValueError(f"SHA-256 mismatch for {name}")
    fetch_all(lock)
    if WORK.exists():
        rmtree(WORK)
    WORK.mkdir()
    TMP.mkdir()
    stage(lock)
    build(lock)


if __name__ == "__main__":
    main()
