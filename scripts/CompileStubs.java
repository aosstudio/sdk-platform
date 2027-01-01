import com.sun.source.tree.ClassTree;
import com.sun.source.util.JavacTask;
import com.sun.source.util.TreePathScanner;
import com.sun.source.util.Trees;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.StringJoiner;
import java.util.TreeMap;
import javax.lang.model.element.Element;
import javax.lang.model.element.ExecutableElement;
import javax.lang.model.element.Modifier;
import javax.lang.model.element.TypeElement;
import javax.lang.model.type.DeclaredType;
import javax.lang.model.type.ExecutableType;
import javax.lang.model.util.ElementFilter;
import javax.lang.model.util.Types;
import javax.tools.Diagnostic;
import javax.tools.DiagnosticCollector;
import javax.tools.JavaFileObject;
import javax.tools.ToolProvider;

// Older signature files omit overrides when they repeat an inherited API.
// A concrete stub must still implement each abstract method.
class CompileStubs {
    // An interface can repeat a concrete superclass method (e.g. Object.equals).
    // Check the nearest class declaration after substituting type arguments.
    private static boolean implemented(Types types, DeclaredType owner,
            ExecutableElement method, ExecutableType signature) {
        for (var type = (TypeElement) owner.asElement(); type != null;
                type = (TypeElement) types.asElement(type.getSuperclass())) {
            for (var member : ElementFilter.methodsIn(type.getEnclosedElements())) {
                if (member.getSimpleName().equals(method.getSimpleName())
                        && types.isSubsignature((ExecutableType) types.asMemberOf(owner, member), signature)) {
                    return !member.getModifiers().contains(Modifier.ABSTRACT);
                }
            }
        }
        return false;
    }

    private static String annotations(Element element) {
        var result = new StringBuilder();
        for (var annotation : element.getAnnotationMirrors()) {
            var name = annotation.getAnnotationType().asElement().getSimpleName().toString();
            if (name.endsWith("NonNull") || name.endsWith("Nullable")) {
                result.append(annotation).append(' ');
            }
        }
        return result.toString();
    }

    private static String implementations(JavacTask task, TypeElement owner) {
        var declarations = new StringBuilder();
        var type = (DeclaredType) owner.asType();
        var types = task.getTypes();
        var methods = ElementFilter.methodsIn(task.getElements().getAllMembers(owner));
        boolean isInterface = owner.getKind().isInterface();
        for (var method : methods) {
            if (!method.getModifiers().contains(Modifier.ABSTRACT)) continue;
            var signature = (ExecutableType) types.asMemberOf(type, method);
            if (isInterface) {
                // An interface inheriting both a default and an abstract method
                // must redeclare the shared signature to disambiguate them.
                if (methods.stream().noneMatch(other -> other.isDefault()
                        && other.getSimpleName().equals(method.getSimpleName())
                        && types.isSubsignature(signature, (ExecutableType) types.asMemberOf(type, other)))) {
                    continue;
                }
            } else if (implemented(types, type, method, signature)) {
                continue;
            }
            var parameters = new StringJoiner(", ");
            int index = 0;
            for (var param : method.getParameters()) {
                parameters.add(annotations(param) + signature.getParameterTypes().get(index++)
                        + " " + param.getSimpleName());
            }
            declarations.append("@Override ").append(annotations(method))
                    .append(method.getModifiers().contains(Modifier.PUBLIC) ? "public " : "protected ")
                    .append(signature.getReturnType()).append(' ').append(method.getSimpleName())
                    .append('(').append(parameters)
                    .append(isInterface ? ");\n" : ") { throw new RuntimeException(\"Stub!\"); }\n");
        }
        return declarations.toString();
    }

    public static void main(String[] args) throws IOException {
        var compiler = ToolProvider.getSystemJavaCompiler();
        var options = Arrays.asList(args).subList(1, args.length);
        try (var files = compiler.getStandardFileManager(null, null, null);
                var paths = Files.walk(Path.of(args[0]))) {
            var sources = paths.filter(p -> p.toString().endsWith(".java")).sorted().toList();
            var diagnostics = new DiagnosticCollector<JavaFileObject>();
            var task = (JavacTask) compiler.getTask(null, files, diagnostics, options, null,
                    files.getJavaFileObjectsFromPaths(sources));
            var units = task.parse();
            task.analyze();
            var errors = diagnostics.getDiagnostics().stream()
                    .filter(d -> d.getKind() == Diagnostic.Kind.ERROR).toList();
            if (errors.isEmpty()) {
                task.generate();
                for (var diagnostic : diagnostics.getDiagnostics()) {
                    if (diagnostic.getKind() == Diagnostic.Kind.ERROR) {
                        throw new IllegalStateException(diagnostic.toString());
                    }
                }
                return;
            }
            if (errors.stream().anyMatch(d -> !d.getCode().equals("compiler.err.does.not.override.abstract")
                    && !d.getCode().equals("compiler.err.types.incompatible"))) {
                errors.forEach(System.err::println);
                throw new IllegalStateException("Invalid stubs");
            }
            var trees = Trees.instance(task);
            var positions = trees.getSourcePositions();
            for (var unit : units) {
                var file = unit.getSourceFile();
                var missing = errors.stream().filter(d -> file.equals(d.getSource())).toList();
                if (missing.isEmpty()) continue;
                var text = new StringBuilder(file.getCharContent(false));
                var edits = new TreeMap<Integer, String>();
                new TreePathScanner<Void, Void>() {
                    @Override
                    public Void visitClass(ClassTree node, Void unused) {
                        String code = node.getKind() == ClassTree.Kind.INTERFACE
                                ? "compiler.err.types.incompatible" : "compiler.err.does.not.override.abstract";
                        if (missing.stream().anyMatch(d -> d.getCode().equals(code)
                                && d.getStartPosition() == positions.getStartPosition(unit, node))) {
                            var owner = (TypeElement) trees.getElement(getCurrentPath());
                            int end = Math.toIntExact(positions.getEndPosition(unit, node));
                            edits.put(end - 1, implementations(task, owner));
                        }
                        return super.visitClass(node, unused);
                    }
                }.scan(unit, null);
                edits.descendingMap().forEach((offset, value) -> text.insert(offset.intValue(), value));
                Files.writeString(Path.of(file.toUri()), text);
            }
            if (!compiler.getTask(null, files, null, options, null,
                    files.getJavaFileObjectsFromPaths(sources)).call()) {
                throw new IllegalStateException("Stub compilation failed");
            }
        }
    }
}
