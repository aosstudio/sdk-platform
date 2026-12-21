# Build SDK Platform

Build once on Linux x86-64 using the digest-pinned Debian 13 glibc image from AOSStudio JDK. Every supported desktop SDK uses the resulting Platform ZIP, and WebView uses the shared System API stubs. Install the host tools as root in a clean container.

```sh
apt-get update
apt-get install --yes --no-install-recommends ca-certificates curl git make patch python3 unzip util-linux
git submodule update --init
make build
make verify
```

`make fetch` prepares the digest-checked archive cache. Source archives, extracted tools, intermediate files and packages use the disk-backed `out/` directory. The build uses the locked AOSStudio JDK and AOSP Host Tools releases. The platform follows Android 17.0.0 r1 and the `cp2a` release configuration. The manifest commit's timestamp fixes the JAR entry times, and Soong's ZIP tools normalize ZIP timestamps. [Input lock](../locks/inputs.json)

Metalava's API signature files omit some overrides whose method signatures match an inherited public method. The build reads declared methods from the locked AOSP Java stub sources and restores matching overrides to both API surfaces. The API signatures still select the classes and members exposed by the build. [AOSP stub source archive](https://android.googlesource.com/platform/prebuilts/fullsdk/platforms/+/39cfe045632329306ca749cdc0ad1d4670d3303c/android-37.0/android-stubs-src.jar)

Metalava preserves nullability annotations in the generated stubs. Kotlin uses them when checking calls and generating argument checks for callbacks. The `java.*` and `org.json` APIs use `RecentlyNonNull` and `RecentlyNullable` to keep the platform SDK's warning behavior. Verification checks representative return types and parameters in both compiled JARs.

| Output | Use |
| --- | --- |
| `out/dist/aosstudio-sdk-platform-37.0.zip` | SDK Manager package for `platforms;android-37.0`. It contains the public stub JAR and source stubs, framework resources, AIDL declarations, API metadata, and optional libraries. |
| `out/dist/aosstudio-system-stubs-37.0.jar` | Add this compile-only JAR to projects that require System APIs. It includes the public and System API surfaces and is used by the WebView build. |

Both packages are architecture-independent. Nightly publishes them under the filenames above. Verification compiles Java against the two classpaths and uses AIDL and AAPT2 from the locked Build Tools release to test a Binder interface and link resources against the framework resource table.

Run **Release** on `main` to publish the Nightly platform ZIP and System stubs JAR together under `v<version>-<build_revision>` without rebuilding. Start `build_revision` at `1` and increase it for changed contents. The SDK package revision (`Pkg.Revision`) comes from the input lock and is independent of the release tag.

The Wear vendor stub and its optional-library index entry are omitted. The five remaining entries follow the fixed AOSP package definition. [AOSP packaging definition](https://android.googlesource.com/platform/development/+/4dafd114fab3c3d9543a5aff0ad097f479915176/build/Android.bp)
