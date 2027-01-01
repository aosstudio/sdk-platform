import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;
import java.util.zip.ZipOutputStream;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.ClassWriter;
import org.objectweb.asm.Opcodes;
import org.objectweb.asm.tree.ClassNode;

// Stub sources need public annotations during compilation. SDK clients should
// see the annotations on APIs without being able to import the support types.
class StubAnnotations {
    public static void main(String[] args) throws IOException {
        try (var input = new ZipFile(args[0]);
                var output = new ZipOutputStream(Files.newOutputStream(Path.of(args[1])))) {
            for (int i = 2; i < args.length; i++) {
                var entry = input.getEntry(args[i]);
                var type = new ClassNode();
                try (var stream = input.getInputStream(entry)) {
                    new ClassReader(stream).accept(type, 0);
                }
                type.access &= ~Opcodes.ACC_PUBLIC;
                var writer = new ClassWriter(0);
                type.accept(writer);
                var target = new ZipEntry(entry.getName());
                target.setTime(entry.getTime());
                output.putNextEntry(target);
                output.write(writer.toByteArray());
                output.closeEntry();
            }
        }
    }
}
