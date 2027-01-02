import java.io.IOException;
import java.util.List;
import java.util.zip.ZipFile;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.Opcodes;
import org.objectweb.asm.tree.AnnotationNode;
import org.objectweb.asm.tree.ClassNode;
import org.objectweb.asm.tree.MethodNode;

class DeclaredMethods {
    private static MethodNode method(ZipFile jar, String owner, String name, String descriptor)
            throws IOException {
        var entry = jar.getEntry(owner + ".class");
        if (entry == null) {
            throw new AssertionError(jar.getName() + " is missing " + owner);
        }
        var type = new ClassNode();
        try (var stream = jar.getInputStream(entry)) {
            new ClassReader(stream).accept(type,
                    ClassReader.SKIP_CODE | ClassReader.SKIP_DEBUG | ClassReader.SKIP_FRAMES);
        }
        for (var method : type.methods) {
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
                method(jar, "android/animation/AnimatorSet", "cancel", "()V");
                method(jar, "android/net/wifi/aware/PeerHandle", "equals", "(Ljava/lang/Object;)Z");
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
                var compute = method(jar, "java/util/HashMap", "compute",
                        "(Ljava/lang/Object;Ljava/util/function/BiFunction;)Ljava/lang/Object;");
                if (api >= 28) {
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
