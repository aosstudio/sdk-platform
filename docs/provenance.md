# API and framework data

Each platform uses its own [source tag and release configuration](build.md). The build generates Java stubs from Metalava signatures, compiles every published class and links framework resources from the selected `frameworks/base/core/res` tree. The System signature delta is layered on top of the public signatures.

## API declarations

For 36, 37.1 and 37.2 the input locks select the [AOSP API declarations](https://android.googlesource.com/platform/prebuilts/sdk/+/a4fe57362cba2d33571a7ade0d96d84ba6d5f6b7/) published with Android 17 r2. Each version uses its own `public/api/android.txt` and `system/api/android.txt`. The later API 36 snapshot includes `AdSelectionOutcome.getWinningSeller()` and `ReportEventRequest.FLAG_REPORTING_DESTINATION_COMPONENT_SELLER`, both present in the API 36 Java sources and API history but absent from the original Android 16 r1 signature file.

The core class lists come from the public class names in `art.txt`, `runtime-i18n.txt` and `conscrypt.txt`, with nested names mapped to JVM names. API 37.1 and 37.2 share the 37.0 core list.

For 37.0 the signature snapshots in `api/37.0` are AOSStudio's AOSP export. The public aggregate combines the framework, libcore and module declarations with the selected `cp2a` flag values. Per-scope receipts record the digests and comparison with the fixed 37.0 reference. Its local metadata snapshots include AIDL and tooling data, with partial history coverage for older modules and API 36.1.

[Metalava signatures](https://android.googlesource.com/platform/tools/metalava/+/7a62d5ec56f03f4a73c69c71aacf59e91d8a40b5/FORMAT.md#skipping-some-signatures) omit equivalent overrides. The build restores public instance methods declared in the matching AOSP public Java stub sources. The declaring class and its inheritance path must exist in the public signatures. An ancestor must expose an overridable method with the same JVM name and descriptor in either API surface. A method already listed on the declaring class in either signature file is skipped, preserving System-only declarations. Both JARs receive the recovered overrides.

## SDK data and licenses

For 36, 37.1 and 37.2 the [AOSP source snapshots](https://android.googlesource.com/platform/prebuilts/fullsdk/platforms/+/4838887d976d442a58dc3d5a01f375ca5e918917/) supply Java declarations, AIDL, API history, annotation XML and text indexes. The 37.2 snapshot predates finalization. For classes introduced in 37.2 the build removes history and annotation entries outside the final public surface and drops parcelable declarations absent from both final surfaces. No compiled platform JAR or Google SDK distribution is used as an input.

The declaration and metadata inputs retain the licenses of the underlying AOSP code. Section 3.4 of the [AOSP SDK repository notice](https://android.googlesource.com/platform/prebuilts/sdk/+/a4fe57362cba2d33571a7ade0d96d84ba6d5f6b7/NOTICE) distinguishes those open-source components. The packages include the framework, libcore and ICU notices. The SDK templates, emulator skins and optional-library index use the shared AOSP packaging sources.

The framework flag receipts record the release commits and ordered value sets. For each flag referenced by the framework manifest or resources, later settings override earlier ones, and unspecified flags default to read-only and disabled. For 36, 37.0 and 37.2 the version and security patch in `build.prop` follow the corresponding release configuration. The [Android 16](https://android.googlesource.com/platform/libcore/+/fff4fcc0cf7f080cf2511cbb57561482b13b218f/openjdk_java_files.bp) and [Android 17 QPR2](https://android.googlesource.com/platform/libcore/+/ede156937d5b3214b33b6089dcf908d3003262ad/openjdk_java_files.bp) lambda class selections follow libcore's `openjdk_lambda_stub_files` declaration. All three Android 17 platforms select the same files.

The QPR2 Metalava [stub annotations](https://android.googlesource.com/platform/tools/metalava/+/18ac968eeade426c0bcf238536ed498fad386683/stub-annotations/src/main/java/android/annotation/) add `android.annotation.RequiresFlag` to the public JAR. QPR2's libcore lambda sources use [android.annotation.Hide](https://android.googlesource.com/platform/frameworks/libs/modules-utils/+/3c5df8f02ce31a854d26d14b10c7674c57be1535/java/android/annotation/Hide.java) during compilation. The [matching libcore JarJar rules](https://android.googlesource.com/platform/libcore/+/ede156937d5b3214b33b6089dcf908d3003262ad/core-lambda-jarjar-rules.txt) remove the annotation class from the resulting system module.

## Android 17 QPR1

The Android 17 r2 manifest pins the SDK repository containing the [37.1 signatures](https://android.googlesource.com/platform/prebuilts/sdk/+/a4fe57362cba2d33571a7ade0d96d84ba6d5f6b7/37.1/). The [cp3a configuration](https://android.googlesource.com/platform/build/release/+/1dd4bb079b8d31788dded6bb16758b868944e225/flag_values/cp3a/) selects API 37.1 and extension 23. The [37.1 SDK snapshot](https://android.googlesource.com/platform/prebuilts/fullsdk/platforms/+/4838887d976d442a58dc3d5a01f375ca5e918917/android-37.1/) supplies Java declarations, AIDL, API history, annotation and text metadata, and the SDK build properties for CP31.260618.005.

The [June 18 framework snapshot](https://android.googlesource.com/platform/frameworks/base/+/21843d0d39092a42b999c7d4c2b6a26d1d2d58b8/core/res/) includes the `ACCESS_HID` and `MANAGE_PERIPHERAL_CUSTOMIZATION` permissions enabled by cp3a. It predates the QPR2 dynamic color overlay. The public `android.R` declarations, lambda sources and stub annotations use the same API surface as 37.0.

## Dynamic colors in API 37.2

Android 17 QPR2 adds a [generated resource overlay](https://android.googlesource.com/platform/frameworks/base/+/008444ab4b0b846a884dcbe6de97d8d5cd4e7451/core/res/Android.bp) for 174 dynamic color names in each of two themes. The checked-in XML preserves the Apache-2.0 headers from the [SystemUI generator](https://android.googlesource.com/platform/frameworks/libs/systemui/+/0299634ef3abacd2110085a93bbd5ae8752c3950/monet/generator/src/main/com/android/systemui/monet/generator/MonetColorsGenerator.kt). The lock checks both XML digests before AAPT2 compiles them.

To regenerate these files, compile [libmonet](https://android.googlesource.com/platform/external/libmonet/+/baeb1776bf55eafc217c7623b46b175f9a8238ec/) and the [SystemUI Monet host classes](https://android.googlesource.com/platform/frameworks/libs/systemui/+/0299634ef3abacd2110085a93bbd5ae8752c3950/monet/host/) with JDK 21, the build's stub annotations and Error Prone annotations from the locked Metalava JAR. Compile the generator against those classes with Kotlin 2.4.0. Run `com.android.systemui.monet.generator.MonetColorsGenerator` with `core light` and `core dark` and save stdout as `colors_dynamic.xml` under `api/37.2/dynamic-colors/values` and `api/37.2/dynamic-colors/values-night`, respectively.
