import com.sun.source.tree.ClassTree;
import com.sun.source.tree.CompilationUnitTree;
import com.sun.source.tree.MethodTree;
import com.sun.source.util.JavacTask;
import com.sun.source.util.TreePathScanner;
import com.sun.source.util.Trees;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;
import java.util.zip.ZipFile;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.Modifier;
import javax.lang.model.element.TypeElement;
import javax.lang.model.type.ArrayType;
import javax.lang.model.type.DeclaredType;
import javax.lang.model.type.TypeMirror;
import javax.lang.model.util.ElementFilter;
import javax.lang.model.util.Elements;
import javax.lang.model.util.Types;
import javax.tools.JavaFileObject;
import javax.tools.ToolProvider;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.ClassVisitor;
import org.objectweb.asm.FieldVisitor;
import org.objectweb.asm.MethodVisitor;
import org.objectweb.asm.Opcodes;

class DeclaredOverrides {
    private record Method(String name, String descriptor) {}

    private record Field(String name, String descriptor, int access, Object value) {}

    private record ApiClass(int access, String signature, List<String> parents,
            Map<Method, Integer> methods, Set<Field> fields) {
        boolean sameDeclaration(ApiClass other) {
            return other != null && access == other.access()
                    && Objects.equals(signature, other.signature())
                    && parents.equals(other.parents());
        }
    }

    // A preview can also differ in qualifiers on unrelated classes. Accept the
    // source snapshot as a unit only when its API matches the frozen signatures.
    private static boolean matches(ApiClass expected, ApiClass candidate,
            Map<String, ApiClass> hierarchy) {
        if (!expected.sameDeclaration(candidate)
                || !expected.fields().equals(candidate.fields())) {
            return false;
        }
        int mask = Opcodes.ACC_PUBLIC | Opcodes.ACC_PROTECTED | Opcodes.ACC_STATIC;
        for (var entry : expected.methods().entrySet()) {
            Integer actual = candidate.methods().get(entry.getKey());
            if (actual == null || ((actual ^ entry.getValue()) & mask) != 0) {
                return false;
            }
        }
        for (var entry : candidate.methods().entrySet()) {
            Method method = entry.getKey();
            if (!expected.methods().containsKey(method)
                    && ((entry.getValue() & Opcodes.ACC_STATIC) != 0
                        || method.name().equals("<init>")
                        || !isInherited(hierarchy, expected, method, new HashSet<>()))) {
                return false;
            }
        }
        return true;
    }

    // Some SDK sources omit overrides present in the framework implementation.
    // Only restore methods that also resolve through the released API hierarchy.
    private static void restoreOverrides(String[] args, Map<String, ApiClass> snapshot,
            Map<String, ApiClass> hierarchy) throws IOException {
        var compiler = ToolProvider.getSystemJavaCompiler();
        try (var files = compiler.getStandardFileManager(null, null, null)) {
            var options = List.of("-proc:none", "-source", "8", "-target", "8",
                    "-bootclasspath", args[4], "-classpath", args[2]);
            var sources = files.getJavaFileObjectsFromStrings(Arrays.asList(args).subList(8, args.length));
            var task = (JavacTask) compiler.getTask(null, files, diagnostic -> {}, options, null, sources);
            var units = task.parse();
            task.analyze();
            var root = Path.of(args[1]);
            boolean doclava = Files.isDirectory(root.resolve("src"));
            if (doclava) root = root.resolve("src");
            var stubs = new ArrayList<Path>();
            var additions = new HashMap<String, StringBuilder>();
            var finals = new HashMap<String, Set<Method>>();
            for (var unit : units) {
                String file = Path.of(unit.getSourceFile().toUri()).getFileName().toString();
                String qualified = unit.getPackageName() + "." + file.replace(".java", "");
                var owner = task.getElements().getTypeElement(qualified);
                stubs.add(root.resolve(qualified.replace('.', '/') + ".java"));
                var owners = new ArrayList<TypeElement>();
                owners.add(owner);
                for (int i = 0; i < owners.size(); i++) {
                    var current = owners.get(i);
                    String name = internalName(task.getElements(), current);
                    var type = snapshot.get(name);
                    if (type == null) continue;
                    owners.addAll(ElementFilter.typesIn(current.getEnclosedElements()));
                    for (var method : ElementFilter.methodsIn(current.getEnclosedElements())) {
                        if (!doclava && method.getAnnotation(Override.class) == null) continue;
                        var modifiers = method.getModifiers();
                        boolean isPublic = modifiers.contains(Modifier.PUBLIC);
                        if (!isPublic && !modifiers.contains(Modifier.PROTECTED)) continue;
                        String desc = descriptor(task, method);
                        if (desc == null) continue;
                        var member = new Method(method.getSimpleName().toString(), desc);
                        var access = type.methods().get(member);
                        if (access != null) {
                            if (doclava && modifiers.contains(Modifier.FINAL)
                                    && (access & Opcodes.ACC_FINAL) == 0) {
                                finals.computeIfAbsent(name, k -> new HashSet<>()).add(member);
                            }
                            continue;
                        }
                        if (modifiers.contains(Modifier.STATIC)) continue;
                        if (!isInherited(hierarchy, type, member, new HashSet<>())) {
                            // A bounded type variable can narrow the erased parameter
                            // of an override, as in EnumMap.put(K, V).
                            boolean inherited = false;
                            for (var parent : task.getTypes().directSupertypes(current.asType())) {
                                var element = task.getTypes().asElement(parent);
                                if (!(element instanceof TypeElement base)) continue;
                                for (var candidate : ElementFilter.methodsIn(task.getElements().getAllMembers(base))) {
                                    if (!task.getElements().overrides(method, candidate, current)) continue;
                                    var erased = new Method(member.name(), descriptor(task, candidate));
                                    if (isInherited(hierarchy, type, erased, new HashSet<>())) {
                                        inherited = true;
                                        break;
                                    }
                                }
                                if (inherited) break;
                            }
                            if (!inherited) continue;
                        }
                        String doc = task.getElements().getDocComment(method);
                        if (doclava && doc != null && (doc.contains("@hide") || doc.contains("@removed"))) continue;
                        var params = new ArrayList<String>();
                        for (var param : method.getParameters()) {
                            var parameterType = param.asType().toString();
                            if (method.isVarArgs() && param.equals(method.getParameters().getLast())) {
                                parameterType = parameterType.substring(0, parameterType.length() - 2) + "...";
                            }
                            params.add(parameterType + " " + param.getSimpleName());
                        }
                        var body = additions.computeIfAbsent(name, k -> new StringBuilder());
                        body.append(isPublic ? "public " : "protected ");
                        if (modifiers.contains(Modifier.FINAL)) body.append("final ");
                        if (modifiers.contains(Modifier.ABSTRACT)) body.append("abstract ");
                        if (!method.getTypeParameters().isEmpty()) {
                            var parameters = new ArrayList<String>();
                            for (var variable : method.getTypeParameters()) {
                                var bounds = variable.getBounds().stream().map(Object::toString).toList();
                                parameters.add(variable + " extends " + String.join(" & ", bounds));
                            }
                            body.append("<").append(String.join(", ", parameters)).append("> ");
                        }
                        body.append(method.getReturnType()).append(" ").append(member.name())
                                .append("(").append(String.join(", ", params)).append(")");
                        if (!method.getThrownTypes().isEmpty()) {
                            body.append(" throws ").append(String.join(", ",
                                    method.getThrownTypes().stream().map(Object::toString).toList()));
                        }
                        body.append(modifiers.contains(Modifier.ABSTRACT) ? ";\n"
                                : " { throw new RuntimeException(\"Stub!\"); }\n\n");
                    }
                }
            }
            var edit = (JavacTask) compiler.getTask(null, files, diagnostic -> {}, options, null,
                    files.getJavaFileObjectsFromPaths(stubs));
            var targets = edit.parse();
            edit.analyze();
            var trees = Trees.instance(edit);
            var positions = trees.getSourcePositions();
            for (var unit : targets) {
                var edits = new TreeMap<Integer, String>();
                new TreePathScanner<Void, Void>() {
                    @Override
                    public Void visitClass(ClassTree tree, Void unused) {
                        if (trees.getElement(getCurrentPath()) instanceof TypeElement owner) {
                            var body = additions.get(internalName(edit.getElements(), owner));
                            if (body != null) {
                                edits.put(Math.toIntExact(positions.getEndPosition(unit, tree)) - 1, body.toString());
                            }
                        }
                        return super.visitClass(tree, unused);
                    }

                    @Override
                    public Void visitMethod(MethodTree tree, Void unused) {
                        if (tree.getReturnType() != null
                                && trees.getElement(getCurrentPath()) instanceof ExecutableElement method
                                && method.getEnclosingElement() instanceof TypeElement owner) {
                            var members = finals.get(internalName(edit.getElements(), owner));
                            if (members != null && members.contains(new Method(
                                    method.getSimpleName().toString(), descriptor(edit, method)))) {
                                edits.put(Math.toIntExact(positions.getStartPosition(unit, tree.getReturnType())), "final ");
                            }
                        }
                        return null;
                    }
                }.scan(unit, null);
                if (!edits.isEmpty()) {
                    var source = new StringBuilder(unit.getSourceFile().getCharContent(false));
                    edits.descendingMap().forEach((at, body) -> source.insert(at.intValue(), body));
                    Files.writeString(Path.of(unit.getSourceFile().toUri()), source);
                }
            }
        }
    }

    public static void main(String[] args) throws IOException {
        Map<String, ApiClass> api = readApi(Path.of(args[0]));
        Map<String, ApiClass> combined = readApi(Path.of(args[4]));
        var snapshot = readApi(Path.of(args[5]));
        boolean released = args[7].equals("public-api-sources");
        boolean compatible = api.keySet().equals(snapshot.keySet()) && api.entrySet().stream()
                .allMatch(item -> matches(item.getValue(), snapshot.get(item.getKey()), combined));
        Files.writeString(Path.of(args[6]), Boolean.toString(compatible));
        // Keep public owners and inheritance edges while resolving overrides of
        // System-only parent methods. Exclude System-only declarations on the owner.
        var extended = new HashSet<String>();
        api.forEach((name, type) -> {
            var system = combined.get(name);
            // Unchanged classes already come directly from the released snapshot.
            if (released && !type.equals(system)) extended.add(name);
            type.methods().putAll(system.methods());
        });
        if (args.length > 8) restoreOverrides(args, snapshot, combined);
        var restored = new TreeMap<String, String>();
        var compiler = ToolProvider.getSystemJavaCompiler();
        // The snapshot has documentation annotations and release-specific APIs outside our scope.
        // Only fully resolved instance methods in the selected API hierarchy are used below.
        try (var files = compiler.getStandardFileManager(null, null, null);
                var paths = Files.walk(Path.of(args[1]))) {
            var sources = paths.filter(path -> path.toString().endsWith(".java")).sorted().toList();
            var options = List.of("-proc:none", "-source", "8", "-target", "8", "-Xlint:-options",
                    "-bootclasspath", args[0], "-classpath", args[2]);
            var task = (JavacTask) compiler.getTask(null, files, diagnostic -> {}, options, null,
                    files.getJavaFileObjectsFromPaths(sources));
            var units = task.parse();
            task.analyze();
            var trees = Trees.instance(task);
            for (CompilationUnitTree unit : units) {
                String source = unit.getSourceFile().getCharContent(false).toString();
                new TreePathScanner<Void, Void>() {
                    @Override
                    public Void visitMethod(MethodTree tree, Void unused) {
                        if (tree.getReturnType() == null
                                || !(trees.getElement(getCurrentPath()) instanceof ExecutableElement method)
                                || !(method.getEnclosingElement() instanceof TypeElement owner)
                                || !(method.getModifiers().contains(Modifier.PUBLIC)
                                        || method.getModifiers().contains(Modifier.PROTECTED))
                                || method.getModifiers().contains(Modifier.STATIC)) {
                            return null;
                        }
                        String name = internalName(task.getElements(), owner);
                        ApiClass type = api.get(name);
                        if (type == null) {
                            return null;
                        }
                        String descriptor = descriptor(task, method);
                        if (descriptor == null) {
                            return null;
                        }
                        var member = new Method(method.getSimpleName().toString(), descriptor);
                        if (type.methods().containsKey(member)) {
                            return null;
                        }
                        var sourceType = snapshot.get(name);
                        if (isInherited(api, type, member, new HashSet<>())) {
                            if (!type.sameDeclaration(sourceType)) return null;
                        } else if (!extended.contains(name) || sourceType == null
                                || !sourceType.methods().containsKey(member)) {
                            // A released public method may be absent from the entire
                            // signature hierarchy. Keep it when adding System APIs.
                            return null;
                        }
                        var positions = trees.getSourcePositions();
                        int start = Math.toIntExact(positions.getStartPosition(unit, tree));
                        int end = Math.toIntExact(tree.getBody() == null
                                ? positions.getEndPosition(unit, tree)
                                : positions.getStartPosition(unit, tree.getBody()));
                        String declaration = source.substring(start, end).strip()
                                .replaceAll("\\s+", " ").replaceFirst(";$", "");
                        // Keep the source-built API's existing ability to override these members.
                        declaration = declaration.replaceFirst("\\bpublic final ", "public ");
                        restored.put(name + "\t" + member.name() + "\t" + descriptor, declaration);
                        return null;
                    }
                }.scan(unit, null);
            }
        }
        try (var output = Files.newBufferedWriter(Path.of(args[3]))) {
            for (var entry : restored.entrySet()) {
                output.write(entry.getKey() + "\t" + entry.getValue() + "\n");
            }
        }
        System.out.println("Restored " + restored.size() + " declared overrides");
    }

    private static Map<String, ApiClass> readApi(Path jar) throws IOException {
        var classes = new HashMap<String, ApiClass>();
        try (var zip = new ZipFile(jar.toFile())) {
            for (var entry : zip.stream().filter(item -> item.getName().endsWith(".class")).toList()) {
                try (var stream = zip.getInputStream(entry)) {
                    var reader = new ClassReader(stream);
                    var parents = new ArrayList<>(Arrays.asList(reader.getInterfaces()));
                    if (reader.getSuperName() != null) {
                        parents.add(reader.getSuperName());
                    }
                    var methods = new HashMap<Method, Integer>();
                    var fields = new HashSet<Field>();
                    reader.accept(new ClassVisitor(Opcodes.ASM9) {
                        @Override
                        public void visit(int version, int access, String name, String signature,
                                String superName, String[] interfaces) {
                            classes.put(name, new ApiClass(access & (Opcodes.ACC_PUBLIC | Opcodes.ACC_FINAL
                                    | Opcodes.ACC_ABSTRACT | Opcodes.ACC_INTERFACE), signature,
                                    parents, methods, fields));
                        }

                        @Override
                        public FieldVisitor visitField(int access, String name, String descriptor,
                                String signature, Object value) {
                            if ((access & (Opcodes.ACC_PUBLIC | Opcodes.ACC_PROTECTED)) != 0) {
                                fields.add(new Field(name, descriptor, access, value));
                            }
                            return null;
                        }

                        @Override
                        public MethodVisitor visitMethod(int access, String name, String descriptor,
                                String signature, String[] exceptions) {
                            if ((access & (Opcodes.ACC_PUBLIC | Opcodes.ACC_PROTECTED)) != 0
                                    && (access & Opcodes.ACC_SYNTHETIC) == 0) {
                                methods.put(new Method(name, descriptor), access);
                            }
                            return null;
                        }
                    }, ClassReader.SKIP_CODE | ClassReader.SKIP_DEBUG | ClassReader.SKIP_FRAMES);
                }
            }
        }
        return classes;
    }

    private static boolean isInherited(Map<String, ApiClass> api, ApiClass type, Method method,
            Set<String> visited) {
        for (String name : type.parents()) {
            ApiClass parent = api.get(name);
            if (parent == null || !visited.add(name)) {
                continue;
            }
            Integer access = parent.methods().get(method);
            if (access != null) {
                if ((access & (Opcodes.ACC_STATIC | Opcodes.ACC_FINAL)) == 0
                        && (access & (Opcodes.ACC_PUBLIC | Opcodes.ACC_PROTECTED)) != 0) {
                    return true;
                }
            } else if (isInherited(api, parent, method, visited)) {
                return true;
            }
        }
        return false;
    }

    private static String descriptor(JavacTask task, ExecutableElement method) {
        var result = new StringBuilder("(");
        for (var parameter : method.getParameters()) {
            String type = descriptor(task.getTypes(), task.getElements(), parameter.asType());
            if (type == null) {
                return null;
            }
            result.append(type);
        }
        String type = descriptor(task.getTypes(), task.getElements(), method.getReturnType());
        return type == null ? null : result.append(')').append(type).toString();
    }

    private static String descriptor(Types types, Elements elements, TypeMirror type) {
        TypeMirror erased = types.erasure(type);
        return switch (erased.getKind()) {
            case BOOLEAN -> "Z";
            case BYTE -> "B";
            case SHORT -> "S";
            case CHAR -> "C";
            case INT -> "I";
            case LONG -> "J";
            case FLOAT -> "F";
            case DOUBLE -> "D";
            case VOID -> "V";
            case ARRAY -> {
                var component = descriptor(types, elements, ((ArrayType) erased).getComponentType());
                yield component == null ? null : "[" + component;
            }
            case DECLARED -> "L" + internalName(elements, (TypeElement) ((DeclaredType) erased).asElement()) + ";";
            default -> null;
        };
    }

    private static String internalName(Elements elements, TypeElement type) {
        return elements.getBinaryName(type).toString().replace('.', '/');
    }
}
