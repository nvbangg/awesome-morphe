package parser

import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.patch
import app.morphe.patcher.patch.stringOption
import com.google.gson.JsonParser
import org.objectweb.asm.ClassWriter
import org.objectweb.asm.Opcodes
import java.io.File
import java.nio.file.Files
import java.util.jar.JarEntry
import java.util.jar.JarOutputStream
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

@Suppress("unused")
val sampleAppPatch = patch(
    name = "Sample App Patch",
    description = "Configures sample app behavior.",
    default = true,
) {
    compatibleWith(
        Compatibility(
            name = "Sample App",
            packageName = "com.example.sample",
            appIconColor = 0x12AB34,
            targets = listOf(
                AppTarget(version = "2.0.0", isExperimental = true, minSdk = 28),
                AppTarget(version = "1.5.0", isExperimental = false, minSdk = 26),
            ),
        ),
    )
    stringOption(
        key = "mode",
        default = "auto",
        values = mapOf("Auto" to "auto", "Manual" to "manual"),
        title = "Mode",
        description = "Execution mode",
        required = true,
    )
}

@Suppress("unused")
val universalSamplePatch = patch(
    name = "Alpha Universal Patch",
    description = "Applies universally.",
    default = false,
) {}

@Suppress("unused")
val unnamedHelperPatch = patch(
    description = "Internal helper without a public name.",
) {}

class BundleParserTest {
    private fun createWorkspace(): File = Files.createTempDirectory("bundle-parser-test-").toFile()

    private fun createJar(target: File, entries: Map<String, ByteArray>): File {
        JarOutputStream(target.outputStream()).use { output ->
            entries.forEach { (name, content) ->
                output.putNextEntry(JarEntry(name))
                output.write(content)
                output.closeEntry()
            }
        }
        return target
    }

    private fun fixtureClassEntries(): Map<String, ByteArray> {
        val loader = BundleParserTest::class.java.classLoader
        val primaryClass = "parser/BundleParserTestKt.class"
        val entries = linkedMapOf(
            "META-INF/MANIFEST.MF" to "Manifest-Version: 1.0\nVersion: 1.2.3\n".toByteArray(),
            primaryClass to checkNotNull(loader.getResourceAsStream(primaryClass)).use { it.readBytes() },
        )
        for (index in 1..10) {
            val nested = "parser/BundleParserTestKt\$$index.class"
            val stream = loader.getResourceAsStream(nested) ?: continue
            entries[nested] = stream.use { it.readBytes() }
        }
        return entries
    }

    private fun dummyJvmClass(internalName: String): ByteArray = ClassWriter(0).apply {
        visit(Opcodes.V1_8, Opcodes.ACC_PUBLIC, internalName, null, "java/lang/Object", null)
        visitEnd()
    }.toByteArray()

    @Test
    fun extractsMorpheMetadataFiltersUnnamedAndSortsByName() {
        val workspace = createWorkspace()
        try {
            val bundleFile = createJar(File(workspace, "sample.mpp"), fixtureClassEntries())
            val outputFile = File(workspace, "sample.json")
            extractBundle(bundleFile, outputFile)

            val root = JsonParser.parseString(outputFile.readText(Charsets.UTF_8)).asJsonObject
            assertEquals("1.2.3", root.get("version").asString)
            val patches = root.getAsJsonArray("patches")
            assertEquals(2, patches.size())

            val first = patches[0].asJsonObject
            assertEquals("Alpha Universal Patch", first.get("name").asString)
            assertFalse(first.get("default").asBoolean)
            assertTrue(first.get("compatiblePackages").isJsonNull)

            val second = patches[1].asJsonObject
            assertEquals("Sample App Patch", second.get("name").asString)
            assertTrue(second.get("default").asBoolean)
            val compatibility = second.getAsJsonArray("compatiblePackages")[0].asJsonObject
            assertEquals("com.example.sample", compatibility.get("packageName").asString)
            assertEquals("Sample App", compatibility.get("name").asString)
            assertEquals("#12AB34", compatibility.get("appIconColor").asString)
            val targets = compatibility.getAsJsonArray("targets")
            assertEquals(2, targets.size())
            assertEquals("2.0.0", targets[0].asJsonObject.get("version").asString)
            assertTrue(targets[0].asJsonObject.get("isExperimental").asBoolean)

            val option = second.getAsJsonArray("options")[0].asJsonObject
            assertEquals("mode", option.get("key").asString)
            assertEquals("auto", option.get("default").asString)
            assertTrue(option.get("required").asBoolean)
            assertEquals("manual", option.getAsJsonObject("values").get("Manual").asString)
        } finally {
            workspace.deleteRecursively()
        }
    }

    @Test
    fun hybridBundleUsesJvmFastPathWithoutRunningDexFallback() {
        val workspace = createWorkspace()
        try {
            val hybrid = createJar(
                File(workspace, "hybrid.mpp"),
                mapOf(
                    "fixture/Sample.class" to dummyJvmClass("fixture/Sample"),
                    "classes.dex" to "not-a-valid-dex".toByteArray(),
                ),
            )
            prepareLoadableJar(hybrid).use { prepared ->
                assertFalse(prepared.usedDexFallback)
                assertEquals(hybrid, prepared.jarFile)
            }
        } finally {
            workspace.deleteRecursively()
        }
    }

    @Test
    fun rejectsArchivesWithoutClassesOrWithInvalidDexHeader() {
        val workspace = createWorkspace()
        try {
            val emptyArchive = createJar(File(workspace, "empty.mpp"), mapOf("README.txt" to "empty".toByteArray()))
            assertFailsWith<IllegalArgumentException> { prepareLoadableJar(emptyArchive) }

            val invalidDex = createJar(
                File(workspace, "invalid-dex.mpp"),
                mapOf("classes.dex" to ByteArray(200) { 0x41 }),
            )
            assertFailsWith<IllegalArgumentException> { prepareLoadableJar(invalidDex) }
        } finally {
            workspace.deleteRecursively()
        }
    }

    @Test
    fun batchWorkerIsolatesFailedBundlesAndResolvesDirectoryTargets() {
        val workspace = createWorkspace()
        try {
            val inputDir = File(workspace, "in").apply { mkdirs() }
            val outputDir = File(workspace, "out")
            createJar(File(inputDir, "valid.mpp"), fixtureClassEntries())
            createJar(File(inputDir, "broken.mpp"), mapOf("README.txt" to "broken".toByteArray()))

            val targets = resolveTargets(inputDir, outputDir)
            assertEquals(2, targets.size)
            val parsedCount = runBatchWithWorkers(targets, maxWorkers = 2)
            assertEquals(1, parsedCount)
            assertTrue(File(outputDir, "valid.json").isFile)
            assertFalse(File(outputDir, "broken.json").exists())
        } finally {
            workspace.deleteRecursively()
        }
    }

    @Test
    fun sanitizeWorkerEnvironmentStripsSecretsAndKeepsSystemVariables() {
        val environment = linkedMapOf(
            "PATH" to "/usr/bin",
            "SystemRoot" to "C:\\Windows",
            "TMPDIR" to "/tmp",
            "GITHUB_TOKEN" to "ghp_secret",
            "CLOUDFLARE_DEPLOY_HOOK" to "https://hooks.example.com/secret",
            "TG_TOKEN" to "bot-secret",
        )
        sanitizeWorkerEnvironment(environment)
        assertEquals(
            mapOf(
                "PATH" to "/usr/bin",
                "SystemRoot" to "C:\\Windows",
                "TMPDIR" to "/tmp",
            ),
            environment,
        )
    }
}
