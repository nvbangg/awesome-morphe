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
import java.util.jar.JarFile
import java.util.jar.JarOutputStream
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

@Suppress("unused")
val sampleAppPatch =
    patch(
        name = "Sample App Patch",
        description = "Configures sample app behavior.",
        default = true,
    ) {
        compatibleWith(
            Compatibility(
                name = "Sample App",
                packageName = "com.example.sample",
                appIconColor = 0x12AB34,
                targets =
                    listOf(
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
val universalSamplePatch =
    patch(
        name = "Alpha Universal Patch",
        description = "Applies universally.",
        default = false,
    ) {}

@Suppress("unused")
val unnamedHelperPatch =
    patch(
        description = "Internal helper without a public name.",
    ) {}

class BundleParserTest {
    private fun createWorkspace(): File = Files.createTempDirectory("bundle-parser-test-").toFile()

    private fun createJar(
        target: File,
        entries: Map<String, ByteArray>,
    ): File {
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
        val entries =
            linkedMapOf(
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

    private fun dummyJvmClass(internalName: String): ByteArray =
        ClassWriter(0)
            .apply {
                visit(Opcodes.V1_8, Opcodes.ACC_PUBLIC, internalName, null, "java/lang/Object", null)
                visitEnd()
            }.toByteArray()

    private fun assembleDex(
        smaliSource: String,
        workspace: File,
    ): ByteArray {
        val smaliFile = File(workspace, "Fixture.smali")
        smaliFile.writeText(smaliSource)
        val dexFile = File(workspace, "classes.dex")
        val optionsClass = Class.forName("com.android.tools.smali.smali.SmaliOptions")
        val options = optionsClass.getDeclaredConstructor().newInstance()
        optionsClass.getField("outputDexFile").set(options, dexFile.absolutePath)
        val assemble =
            Class
                .forName("com.android.tools.smali.smali.Smali")
                .getMethod("assemble", optionsClass, List::class.java)
        val assembled = assemble.invoke(null, options, listOf(smaliFile.absolutePath)) as Boolean
        assertTrue(assembled)
        return dexFile.readBytes()
    }

    @Test
    fun extractsMorpheMetadataFiltersUnnamedAndSortsByName() {
        val workspace = createWorkspace()
        try {
            val bundleFile = createJar(File(workspace, "sample.mpp"), fixtureClassEntries())
            val root = JsonParser.parseString(extractBundleJson(bundleFile)).asJsonObject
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
            val hybrid =
                createJar(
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
    fun translatesDexOnlyBundleAndExtractsPatchMetadataEndToEnd() {
        val workspace = createWorkspace()
        try {
            val dexBytes =
                assembleDex(
                    """
                    .class public final Lfixture/DexSamplePatchesKt;
                    .super Ljava/lang/Object;

                    .field private static final dexSamplePatch:Lapp/morphe/patcher/patch/Patch;

                    .method static constructor <clinit>()V
                        .registers 6
                        const-string v0, "Dex Sample Patch"
                        const-string v1, "Loaded from DEX fallback."
                        const/4 v2, 0x0
                        const/4 v3, 0x0
                        const/16 v4, 0x8
                        const/4 v5, 0x0
                        invoke-static/range {v0 .. v5}, Lapp/morphe/patcher/patch/PatchKt;->patch${"$"}default(Ljava/lang/String;Ljava/lang/String;ZLkotlin/jvm/functions/Function1;ILjava/lang/Object;)Lapp/morphe/patcher/patch/Patch;
                        move-result-object v0
                        sput-object v0, Lfixture/DexSamplePatchesKt;->dexSamplePatch:Lapp/morphe/patcher/patch/Patch;
                        return-void
                    .end method

                    .method public static final getDexSamplePatch()Lapp/morphe/patcher/patch/Patch;
                        .registers 1
                        sget-object v0, Lfixture/DexSamplePatchesKt;->dexSamplePatch:Lapp/morphe/patcher/patch/Patch;
                        return-object v0
                    .end method
                    """.trimIndent(),
                    workspace,
                )
            val bundleFile =
                createJar(
                    File(workspace, "dex-only.mpp"),
                    mapOf(
                        "META-INF/MANIFEST.MF" to "Manifest-Version: 1.0\nVersion: 2.0.0\n".toByteArray(),
                        "META-INF/TEST.SF" to "Signature-Version: 1.0\n".toByteArray(),
                        "classes.dex" to dexBytes,
                    ),
                )

            lateinit var convertedDir: File
            prepareLoadableJar(bundleFile).use { prepared ->
                assertTrue(prepared.usedDexFallback)
                convertedDir = checkNotNull(prepared.jarFile.parentFile)
                JarFile(prepared.jarFile).use { converted ->
                    assertNotNull(converted.getEntry("fixture/DexSamplePatchesKt.class"))
                    assertNotNull(converted.getEntry("META-INF/MANIFEST.MF"))
                    assertNull(converted.getEntry("META-INF/TEST.SF"))
                    assertNull(converted.getEntry("classes.dex"))
                }
            }
            assertFalse(convertedDir.exists())

            val root = JsonParser.parseString(extractBundleJson(bundleFile)).asJsonObject
            assertEquals("2.0.0", root.get("version").asString)
            val patches = root.getAsJsonArray("patches")
            assertEquals(1, patches.size())
            val patch = patches[0].asJsonObject
            assertEquals("Dex Sample Patch", patch.get("name").asString)
            assertEquals("Loaded from DEX fallback.", patch.get("description").asString)
            assertFalse(patch.get("default").asBoolean)
            assertTrue(patch.get("compatiblePackages").isJsonNull)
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

            val invalidDex =
                createJar(
                    File(workspace, "invalid-dex.mpp"),
                    mapOf("classes.dex" to ByteArray(200) { 0x41 }),
                )
            assertFailsWith<IllegalArgumentException> { prepareLoadableJar(invalidDex) }
        } finally {
            workspace.deleteRecursively()
        }
    }

    @Test
    fun rejectsMissingAndBrokenBundles() {
        val workspace = createWorkspace()
        try {
            assertFailsWith<IllegalArgumentException> {
                extractBundleJson(File(workspace, "missing.mpp"))
            }
            val brokenBundle = createJar(File(workspace, "broken.mpp"), mapOf("README.txt" to "broken".toByteArray()))
            assertFailsWith<IllegalArgumentException> {
                extractBundleJson(brokenBundle)
            }
        } finally {
            workspace.deleteRecursively()
        }
    }
}
