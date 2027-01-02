# Build SDK Platform

Build each version once on Linux x86-64 using the digest-pinned Debian 13 glibc image from AOSStudio JDK. Every supported desktop SDK uses the resulting Platform ZIP, and WebView uses the shared System API stubs. Install the host tools as root in a clean container.

```sh
apt-get update
apt-get install --yes --no-install-recommends ca-certificates curl git make python3 unzip util-linux
git submodule update --init
make build
make verify
```

The default is API 37.0. Set `PLATFORM_VERSION` to the same value for each command to select another version. For example, fetch the inputs for API 36 first, then build and verify offline.

```sh
make fetch PLATFORM_VERSION=36
make build PLATFORM_VERSION=36
make verify PLATFORM_VERSION=36
```

| Platform version | Android source tag | Release configuration | Extension level | AOSStudio package revision | Platform lock |
| --- | --- | --- | --- | --- | --- |
| `37.2` | `android-17.0.0_r2` | `cp4a` | 24 | 1 | [37.2](../locks/37.2.json) |
| `37.1` | `android-17.0.0_r2` ([QPR1 inputs](provenance.md#android-17-qpr1)) | `cp3a` | 23 | 1 | [37.1](../locks/37.1.json) |
| `37.0` | `android-17.0.0_r1` | `cp2a` | 22 | 1 | [37.0](../locks/37.0.json) |
| `36.1` | `android-16.0.0_r4` | `bp4a` | 20 | 1 | [36.1](../locks/36.1.json) |
| `36` | `android-16.0.0_r1` | `bp2a` | 17 | 1 | [36](../locks/36.json) |
| `35` | `android-15.0.0_r1` | `ap3a` | 13 | 1 | [35](../locks/35.json) |
| `34` | `android-14.0.0_r1` | [version defaults](https://android.googlesource.com/platform/build/+/897e2ff8232b9f7a96493855e57f7a01f999109e/core/version_defaults.mk) | 7 | 1 | [34](../locks/34.json) |
| `33` | `android-13.0.0_r1` | [version defaults](https://android.googlesource.com/platform/build/+/2879d3117d81bca5338c34b8faa3cf7bfe907b21/core/version_defaults.mk) | 3 | 1 | [33](../locks/33.json) |
| `32` | `android-12.1.0_r1` | [version defaults](https://android.googlesource.com/platform/build/+/43eddfd0c92fb348b09fed5f75313aa3670ce8d0/core/version_defaults.mk) | 0 | 1 | [32](../locks/32.json) |
| `31` | `android-12.0.0_r1` | [version defaults](https://android.googlesource.com/platform/build/+/e619b6d3edc987f01a131c15c484fd0c8f04778a/core/version_defaults.mk) | 0 | 1 | [31](../locks/31.json) |
| `30` | `android-11.0.0_r1` | [version defaults](https://android.googlesource.com/platform/build/+/9d2242d67e673ed357812999705a7b91be3a1f58/core/version_defaults.mk) | 0 | 1 | [30](../locks/30.json) |
| `29` | `android-10.0.0_r1` | [version defaults](https://android.googlesource.com/platform/build/+/475fb5e5aa709812a799c2c411568b3cd12bf50e/core/version_defaults.mk) | 0 | 1 | [29](../locks/29.json) |
| `28` | `android-9.0.0_r1` | [version defaults](https://android.googlesource.com/platform/build/+/57adea3c0d8722ec23a487122d85c853f7a93d44/core/version_defaults.mk) | 0 | 1 | [28](../locks/28.json) |
| `27` | `android-8.1.0_r1` | [version defaults](https://android.googlesource.com/platform/build/+/ecdd8178179eb066749e0caefdc18deea8e07b70/core/version_defaults.mk) | 0 | 1 | [27](../locks/27.json) |
| `26` | `android-8.0.0_r1` | [version defaults](https://android.googlesource.com/platform/build/+/fb692ad9395d793f95be5dc62fba73019f5e2aaa/core/version_defaults.mk) | 0 | 1 | [26](../locks/26.json) |
| `25` | `android-7.1.1_r1` | [version defaults](https://android.googlesource.com/platform/build/+/327f3370a3435dbebab94cbebb31f12569ec1c49/core/version_defaults.mk) | 0 | 1 | [25](../locks/25.json) |
| `24` | `android-7.0.0_r1` | [version defaults](https://android.googlesource.com/platform/build/+/17e1629562b7e4d904408218673da918eb585143/core/version_defaults.mk) | 0 | 1 | [24](../locks/24.json) |
| `23` | `android-6.0.0_r1` | [version defaults](https://android.googlesource.com/platform/build/+/9715d11d18cf675fdea0de6990cb0586bb8e1d44/core/version_defaults.mk) | 0 | 1 | [23](../locks/23.json) |

Each build reads [common.json](../locks/common.json) and the selected platform lock. The common lock pins the JDK, AOSP Host Tools, Build Tools and sources shared by all versions. Each platform lock pins its own source revision, API data and remaining dependencies.

`make fetch` verifies each download and caches shared files in `out/inputs/` and platform files in `out/inputs/<version>/`. Keep the cache, build directory and packages on a disk-backed volume. A new build replaces `out/build/` and retains other versions in `out/dist/`. The manifest commit's timestamp fixes JAR entry times. Soong's ZIP tools normalize ZIP timestamps.

The build checks AOSP Java stub sources against the frozen public and System signatures. A matching source snapshot preserves declaration owners, annotations and package documentation. If a preview differs from the final API, Metalava generates the public stubs from the frozen signatures and recovered public and protected overrides. From API 31, clients can call `WifiNetworkSpecifier.redact()` with the public SDK, while `NetworkSpecifier.redact()` requires the System stubs. See [source selection](provenance.md).

Metalava preserves nullability annotations in the generated stubs. Kotlin uses them when checking calls and generating argument checks for callbacks. Many `java.*` and `org.json` declarations use `RecentlyNonNull` and `RecentlyNullable` to keep the platform SDK's warning behavior. For example, `HashMap.compute` returns `@RecentlyNullable` on API 28, `@Nullable` on API 29 and `@RecentlyNullable` from API 30. Verification checks representative return types and parameters in both compiled JARs.

| Output | Use |
| --- | --- |
| `out/dist/aosstudio-sdk-platform-<version>.zip` | SDK Manager package for `platforms;android-<version>`. It contains the public stub JAR and source stubs, framework resources, AIDL declarations, API metadata, and optional libraries. |
| `out/dist/aosstudio-system-stubs-<version>.jar` | Add this compile-only JAR to projects that require System APIs. It includes the public and System API surfaces and is used by the WebView build. |

Both packages are architecture-independent. Select a version in **Build** on `main` to replace just that version's pair of Nightly assets. Verification compares the public and System class inventories with the selected API signatures and any locked SDK source inventory, checks the highest released API constant in each JAR using `Build.VERSION_CODES_FULL` when available and `Build.VERSION_CODES` otherwise, compiles Java against the two classpaths and uses AIDL and AAPT2 from the locked Build Tools release to test a Binder interface and link resources against the framework resource table.

Select the same version in **Release** on `main` to publish the Nightly platform ZIP and System stubs JAR together under `v<version>-<build_revision>` without rebuilding. Start `build_revision` at `1` and increase it for changed contents. The SDK package revision (`Pkg.Revision`) comes from the platform lock and orders updates to a package within the AOSStudio SDK. It is independent of the source tag, extension level and release tag.

For example, `android-17.0.0_r2` supplies Android 17 QPR2 with [API 37.2](https://android.googlesource.com/platform/build/release/+/1dd4bb079b8d31788dded6bb16758b868944e225/flag_values/cp4a/RELEASE_PLATFORM_SDK_VERSION_FULL.textproto) and [extension 24](https://android.googlesource.com/platform/build/release/+/1dd4bb079b8d31788dded6bb16758b868944e225/flag_values/cp4a/RELEASE_PLATFORM_SDK_EXTENSION_VERSION.textproto). The first AOSStudio package uses revision 1, matching the [AOSP default](https://android.googlesource.com/platform/build/release/+/1dd4bb079b8d31788dded6bb16758b868944e225/flag_declarations/RELEASE_PLATFORM_SDK_PACKAGE_REVISION.textproto). Google's SDK Platform 37.2 revision 2 belongs to a separate distribution. Keep comparison installations in a separate SDK root.

The Wear vendor stub and its optional-library index entry are omitted. API 23–27 ship Apache HTTP as their only optional library. API 28 moves the three Android test libraries out of the framework JAR. API 29 and later also ship Car, following the [AOSP packaging definition](https://android.googlesource.com/platform/development/+/4dafd114fab3c3d9543a5aff0ad097f479915176/build/Android.bp).
