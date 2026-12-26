// Copyright (c) 2026 nvbangg (github.com/nvbangg)

package parser

import com.googlecode.d2j.Method
import com.googlecode.d2j.dex.Dex2jar
import com.googlecode.d2j.dex.DexExceptionHandler
import com.googlecode.d2j.node.DexMethodNode
import com.googlecode.d2j.reader.BaseDexFileReader
import com.googlecode.d2j.reader.DexFileReader
import com.googlecode.d2j.reader.MultiDexFileReader
import com.googlecode.d2j.visitors.DexFileVisitor
import org.objectweb.asm.ClassReader
import org.objectweb.asm.ClassVisitor
import org.objectweb.asm.ClassWriter
import org.objectweb.asm.MethodVisitor
import org.objectweb.asm.Opcodes
import java.io.File
import java.nio.file.Files
import java.util.Locale
import java.util.jar.JarEntry
import java.util.jar.JarFile
import java.util.jar.JarOutputStream

private val ROOT_DEX_PATTERN = Regex("^classes(?:[2-9]|[1-9][0-9]+)?\\.dex$")
private val DEX_MAGIC = byteArrayOf(0x64, 0x65, 0x78, 0x0A)
private const val MIN_DEX_HEADER_BYTES = 112
private const val MAX_DEX_FILES = 64
private const val MAX_DEX_BYTES = 64 * 1024 * 1024
private const val MAX_TRANSLATED_BYTES = 128 * 1024 * 1024
private const val MAX_RESOURCE_BYTES = 512L * 1024 * 1024
private const val META_INF_PREFIX = "META-INF/"
private const val CLASS_EXTENSION = ".class"
private val JAR_SIGNATURE_SUFFIXES = listOf(".SF", ".RSA", ".DSA", ".EC")
private const val JAR_SIGNATURE_PREFIX = "SIG-"

internal class PreparedJar(
    val jarFile: File,
    private val tempDir: File?,
) : AutoCloseable {
    val usedDexFallback: Boolean
        get() = tempDir != null

    override fun close() {
        val directory = tempDir ?: return
        if (!directory.deleteRecursively()) {
            directory.walkBottomUp().forEach(File::deleteOnExit)
        }
    }
}

internal fun prepareLoadableJar(bundleFile: File): PreparedJar {
    JarFile(bundleFile).use { archive ->
        val dexEntries = mutableListOf<JarEntry>()
        for (entry in archive.entries()) {
            if (entry.isDirectory) continue
            val name = entry.name
            if (name.endsWith(CLASS_EXTENSION) && !name.startsWith(META_INF_PREFIX)) {
                return PreparedJar(bundleFile, null)
            }
            if (ROOT_DEX_PATTERN.matches(name)) {
                dexEntries.add(entry)
            }
        }
        require(dexEntries.isNotEmpty()) { "Bundle contains neither JVM classes nor root DEX files" }
        return translateDexBundle(archive, dexEntries)
    }
}

private fun translateDexBundle(
    archive: JarFile,
    dexEntries: List<JarEntry>,
): PreparedJar {
    require(dexEntries.size <= MAX_DEX_FILES) {
        "Invalid root DEX file count: ${dexEntries.size}"
    }
    val expectedClasses = mutableSetOf<String>()
    val dexReaders = mutableListOf<DexFileReader>()
    var totalDexBytes = 0
    for (entry in dexEntries) {
        val remaining = MAX_DEX_BYTES - totalDexBytes
        val bytes = archive.getInputStream(entry).use { it.readNBytes(remaining + 1) }
        require(bytes.size <= remaining) { "Total DEX size exceeds limit" }
        require(bytes.size >= MIN_DEX_HEADER_BYTES && bytes.copyOf(DEX_MAGIC.size).contentEquals(DEX_MAGIC)) {
            "Invalid DEX header in ${entry.name}"
        }
        totalDexBytes += bytes.size
        val dexReader = DexFileReader(bytes)
        for (className in dexReader.classNames) {
            val classPath = className.removePrefix("L").removeSuffix(";") + CLASS_EXTENSION
            require(expectedClasses.add(classPath)) { "Duplicate class in DEX files: $classPath" }
        }
        dexReaders.add(dexReader)
    }
    require(expectedClasses.isNotEmpty()) { "Root DEX contains no classes" }

    val workspace = Files.createTempDirectory("morphe-dex-").toFile()
    try {
        val translatedJar = File(workspace, "translated.jar")
        val reader = MultiDexFileReader(dexReaders)
        val strictReader =
            object : BaseDexFileReader by reader {
                override fun accept(
                    visitor: DexFileVisitor,
                    flags: Int,
                ) {
                    reader.accept(visitor, flags and DexFileReader.IGNORE_READ_EXCEPTION.inv())
                }
            }
        Dex2jar
            .from(strictReader)
            .dontSanitizeNames(true)
            .computeFrames(true)
            .withExceptionHandler(
                object : DexExceptionHandler {
                    override fun handleFileException(error: Exception): Unit =
                        throw IllegalStateException("Failed to translate patch DEX", error)

                    override fun handleMethodTranslateException(
                        method: Method,
                        node: DexMethodNode,
                        visitor: MethodVisitor,
                        error: Exception,
                    ): Unit = throw IllegalStateException("Failed to translate DEX method $method", error)
                },
            ).to(translatedJar.toPath())

        val convertedJar = File(workspace, "converted.jar")
        JarFile(translatedJar).use { translated ->
            check(expectedClasses.all { translated.getJarEntry(it)?.isDirectory == false }) {
                "DEX translation omitted expected patch classes"
            }
            JarOutputStream(convertedJar.outputStream()).use { output ->
                val writtenNames = mutableSetOf<String>()
                var translatedBytes = 0
                for (entry in translated.entries()) {
                    if (entry.isDirectory || !entry.name.endsWith(CLASS_EXTENSION)) continue
                    val remaining = MAX_TRANSLATED_BYTES - translatedBytes
                    val classBytes = translated.getInputStream(entry).use { it.readNBytes(remaining + 1) }
                    require(classBytes.size <= remaining) { "Translated classes exceed size limit" }
                    translatedBytes += classBytes.size
                    require(writtenNames.add(entry.name)) { "Duplicate translated class: ${entry.name}" }
                    output.putNextEntry(JarEntry(entry.name))
                    output.write(fixTranslatedBytecode(classBytes))
                    output.closeEntry()
                }
                var resourceBytes = 0L
                val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
                for (entry in archive.entries()) {
                    if (entry.isDirectory || ROOT_DEX_PATTERN.matches(entry.name) || isJarSignature(entry.name)) {
                        continue
                    }
                    if (!writtenNames.add(entry.name)) continue
                    output.putNextEntry(JarEntry(entry.name))
                    archive.getInputStream(entry).use { input ->
                        while (true) {
                            val bytesRead = input.read(buffer)
                            if (bytesRead < 0) break
                            resourceBytes += bytesRead
                            require(resourceBytes <= MAX_RESOURCE_BYTES) { "Bundle resources exceed size limit" }
                            output.write(buffer, 0, bytesRead)
                        }
                    }
                    output.closeEntry()
                }
            }
        }
        translatedJar.delete()
        return PreparedJar(convertedJar, workspace)
    } catch (error: Throwable) {
        workspace.deleteRecursively()
        throw error
    }
}

private fun isJarSignature(entryName: String): Boolean {
    if (!entryName.startsWith(META_INF_PREFIX, ignoreCase = true)) return false
    val fileName = entryName.substringAfter('/').uppercase(Locale.ROOT)
    return fileName.startsWith(JAR_SIGNATURE_PREFIX) || JAR_SIGNATURE_SUFFIXES.any(fileName::endsWith)
}

private fun fixTranslatedBytecode(classBytes: ByteArray): ByteArray {
    val writer = ClassWriter(0)
    ClassReader(classBytes).accept(
        object : ClassVisitor(Opcodes.ASM9, writer) {
            override fun visit(
                version: Int,
                access: Int,
                name: String,
                signature: String?,
                superName: String?,
                interfaces: Array<out String>?,
            ) {
                val fixedVersion =
                    if ((access and Opcodes.ACC_INTERFACE) != 0 && version < Opcodes.V1_8) {
                        Opcodes.V1_8
                    } else {
                        version
                    }
                super.visit(fixedVersion, access, name, signature, superName, interfaces)
            }
        },
        0,
    )
    return writer.toByteArray()
}
