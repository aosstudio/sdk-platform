# AOSStudio SDK Platform

AOSStudio SDK Platform provides the public APIs and framework resources for compiling apps against Android™ 7.1 through 17. Install the package that matches the project's compile SDK. The packages can coexist in one SDK root.

| Compile SDK | SDK package |
| --- | --- |
| 37.2 | `platforms;android-37.2` |
| 37.1 | `platforms;android-37.1` |
| 37.0 (default) | `platforms;android-37.0` |
| 36.1 | `platforms;android-36.1` |
| 36 | `platforms;android-36` |
| 35 | `platforms;android-35` |
| 34 | `platforms;android-34` |
| 33 | `platforms;android-33` |
| 32 | `platforms;android-32` |
| 31 | `platforms;android-31` |
| 30 | `platforms;android-30` |
| 29 | `platforms;android-29` |
| 28 | `platforms;android-28` |
| 27 | `platforms;android-27` |
| 26 | `platforms;android-26` |
| 25 | `platforms;android-25` |

For a manual installation, extract the matching platform ZIP under the SDK's `platforms/` directory. For example, the 37.2 package provides `platforms/android-37.2/android.jar`. Projects that need System APIs, such as WebView, can use the separate matching System stubs JAR as a compile-only dependency.

For API 25 layout previews, use the Layoutlib runtime bundled with AOSStudio. Tools that load the Android 7.1 renderer directly from the SDK platform cannot render previews with this package.

The terms in [LICENSE](LICENSE) cover the project's build scripts, workflows, documentation, and verification fixtures. Upstream components retain their respective licenses and notices.

Android is a trademark of Google LLC.
