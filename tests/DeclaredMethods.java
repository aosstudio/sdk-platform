import java.io.IOException;
import java.nio.file.Path;
import java.util.List;
import java.util.zip.ZipFile;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.Opcodes;
import org.objectweb.asm.tree.AnnotationNode;
import org.objectweb.asm.tree.ClassNode;
import org.objectweb.asm.tree.MethodNode;

class DeclaredMethods {
    private static ClassNode type(ZipFile jar, String owner) throws IOException {
        var entry = jar.getEntry(owner + ".class");
        if (entry == null) {
            throw new AssertionError(jar.getName() + " is missing " + owner);
        }
        var type = new ClassNode();
        try (var stream = jar.getInputStream(entry)) {
            new ClassReader(stream).accept(type,
                    ClassReader.SKIP_CODE | ClassReader.SKIP_DEBUG | ClassReader.SKIP_FRAMES);
        }
        return type;
    }

    private static MethodNode method(ZipFile jar, String owner, String name, String descriptor)
            throws IOException {
        for (var method : type(jar, owner).methods) {
            if ((method.access & (Opcodes.ACC_PUBLIC | Opcodes.ACC_STATIC)) == Opcodes.ACC_PUBLIC
                    && method.name.equals(name) && method.desc.equals(descriptor)) {
                return method;
            }
        }
        throw new AssertionError(jar.getName() + " lacks " + owner + "." + name + descriptor);
    }

    private static void require(List<AnnotationNode> annotations, String descriptor, String target) {
        if (annotations == null || annotations.stream().noneMatch(a -> a.desc.equals(descriptor))) {
            throw new AssertionError(target + " is missing " + descriptor);
        }
    }

    public static void main(String[] args) throws Exception {
        int api = Integer.parseInt(args[0]);
        var platform = Path.of(args[1]).getParent();
        try (var http = new ZipFile(platform.resolve("optional/org.apache.http.legacy.jar").toFile());
                var ui = new ZipFile(platform.resolve("uiautomator.jar").toFile())) {
            // HttpHost became assignable to Cloneable in the API 29 SDK.
            var host = type(http, "org/apache/http/HttpHost");
            if (host.interfaces.contains("java/lang/Cloneable") != (api >= 29)) {
                throw new AssertionError("Wrong HttpHost interfaces for API " + api);
            }
            // Method lookup on the owner must preserve synchronized overrides.
            var get = method(http, "org/apache/http/protocol/SyncBasicHttpContext",
                    "getAttribute", "(Ljava/lang/String;)Ljava/lang/Object;");
            var clear = method(http, "org/apache/http/impl/client/BasicCookieStore", "clear", "()V");
            if ((get.access & clear.access & Opcodes.ACC_SYNCHRONIZED) == 0) {
                throw new AssertionError("Missing HTTP synchronization flags for API " + api);
            }
            String device = "com/android/uiautomator/core/UiDevice";
            var width = method(ui, device, "getDisplayWidth", "()I");
            var activity = method(ui, device, "getCurrentActivityName", "()Ljava/lang/String;");
            if (((width.access & Opcodes.ACC_DEPRECATED) != 0) != (api >= 31)
                    || (activity.access & Opcodes.ACC_DEPRECATED) == 0) {
                throw new AssertionError("Wrong UiDevice deprecations for API " + api);
            }
        }
        for (String path : List.of(args).subList(1, args.length)) {
            try (ZipFile jar = new ZipFile(path)) {
                var annotation = jar.getEntry("android/annotation/NonNull.class");
                if (annotation != null) {
                    try (var stream = jar.getInputStream(annotation)) {
                        if ((new ClassReader(stream).getAccess() & Opcodes.ACC_PUBLIC) != 0) {
                            throw new AssertionError("Stub-only NonNull exposed as a public API");
                        }
                    }
                }
                // JNI Zero looks for methods declared on the requested owner.
                method(jar, "java/util/UUID", "toString", "()Ljava/lang/String;");
                method(jar, "java/util/UUID", "equals", "(Ljava/lang/Object;)Z");
                method(jar, "java/util/UUID", "hashCode", "()I");
                // Map.put(Object, Object) alone cannot satisfy this descriptor.
                method(jar, "java/util/EnumMap", "put",
                        "(Ljava/lang/Enum;Ljava/lang/Object;)Ljava/lang/Object;");
                method(jar, "android/animation/AnimatorSet", "cancel", "()V");
                if (api >= 27) {
                    method(jar, "android/net/wifi/aware/PeerHandle", "equals", "(Ljava/lang/Object;)Z");
                }
                if (api >= 31) {
                    method(jar, "android/net/wifi/WifiNetworkSpecifier", "redact",
                            "()Landroid/net/NetworkSpecifier;");
                }
                if (api >= 33) {
                    method(jar, "android/net/EthernetNetworkSpecifier", "canBeSatisfiedBy",
                            "(Landroid/net/NetworkSpecifier;)Z");
                }
                String l2cap = "android/net/L2capNetworkSpecifier";
                if (jar.getEntry(l2cap + ".class") != null) {
                    method(jar, l2cap, "canBeSatisfiedBy", "(Landroid/net/NetworkSpecifier;)Z");
                    method(jar, l2cap, "redact", "()Landroid/net/NetworkSpecifier;");
                }

                // Kotlin uses these annotations to generate null checks in listener lambdas.
                var listener = method(jar, "android/view/View$OnApplyWindowInsetsListener",
                        "onApplyWindowInsets",
                        "(Landroid/view/View;Landroid/view/WindowInsets;)Landroid/view/WindowInsets;");
                String nonNull = "Landroid/annotation/NonNull;";
                // API 33 added non-null annotations to the return value and both parameters.
                if (api >= 33) {
                    require(listener.invisibleAnnotations, nonNull, path + " onApplyWindowInsets");
                    var params = listener.invisibleParameterAnnotations;
                    for (int i = 0; i < 2; i++) {
                        require(params == null ? null : params[i], nonNull,
                                path + " onApplyWindowInsets parameter " + i);
                    }
                } else if (listener.invisibleAnnotations != null
                        || listener.invisibleParameterAnnotations != null) {
                    throw new AssertionError(path + " unexpected onApplyWindowInsets annotations");
                }
                if (api >= 30) {
                    // The superclass exposes these methods only to System API clients.
                    for (String wifi : List.of("android/net/wifi/WifiNetworkSpecifier",
                            "android/net/wifi/aware/WifiAwareNetworkSpecifier")) {
                        method(jar, wifi, "canBeSatisfiedBy", "(Landroid/net/NetworkSpecifier;)Z");
                    }
                    var controller = method(jar, "android/view/View", "getWindowInsetsController",
                            "()Landroid/view/WindowInsetsController;");
                    require(controller.invisibleAnnotations, "Landroid/annotation/Nullable;",
                            path + " getWindowInsetsController");
                }

                // Libcore nullability violations are warnings in the platform SDK.
                if (api >= 28) {
                    var compute = method(jar, "java/util/HashMap", "compute",
                            "(Ljava/lang/Object;Ljava/util/function/BiFunction;)Ljava/lang/Object;");
                    require(compute.invisibleAnnotations, api == 29
                                ? "Landroid/annotation/Nullable;" : "Landroidx/annotation/RecentlyNullable;",
                            path + " HashMap.compute");
                }
                var optString = method(jar, "org/json/JSONObject", "optString",
                        "(Ljava/lang/String;)Ljava/lang/String;");
                if (api >= 29) {
                    require(optString.invisibleAnnotations, "Landroidx/annotation/RecentlyNonNull;",
                            path + " JSONObject.optString");
                }
            }
        }
    }
}
