// Copyright (c) 2026 nvbangg (github.com/nvbangg)

package parser

import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.Option
import app.morphe.patcher.patch.Patch
import app.morphe.patcher.patch.loadPatchesFromJar
import com.google.gson.Gson
import com.google.gson.GsonBuilder
import java.io.File
import java.util.Locale
import java.util.jar.JarFile

private val MANIFEST_VERSION_ATTRIBUTES = listOf("Version", "Bundle-Version", "Implementation-Version")
private const val RGB_COLOR_MASK = 0xFFFFFF
private val GSON: Gson =
    GsonBuilder()
        .disableHtmlEscaping()
        .serializeNulls()
        .create()

internal fun extractBundleJson(mppFile: File): String {
    require(mppFile.isFile) { "Bundle file not found: $mppFile" }
    val bundleVersion = readManifestVersion(mppFile)
    val serializedPatches =
        prepareLoadableJar(mppFile).use { prepared ->
            val loadedPatches = loadPatchesFromJar(setOf(prepared.jarFile))
            val namedPatches =
                loadedPatches
                    .filter { !it.name.isNullOrBlank() }
                    .sortedWith(
                        compareBy<Patch>(
                            { it.name },
                            {
                                it.compatibility
                                    ?.firstOrNull()
                                    ?.packageName
                                    .orEmpty()
                            },
                            { it.description.orEmpty() },
                        ),
                    )
            check(namedPatches.isNotEmpty()) { "No patches found" }
            namedPatches.map(::serializePatch)
        }
    return GSON.toJson(mapOf("version" to bundleVersion, "patches" to serializedPatches))
}

private fun readManifestVersion(mppFile: File): String =
    JarFile(mppFile).use { archive ->
        val attributes = archive.manifest?.mainAttributes ?: return@use ""
        MANIFEST_VERSION_ATTRIBUTES
            .firstNotNullOfOrNull { key ->
                attributes.getValue(key)?.trim()?.takeIf(String::isNotEmpty)
            }.orEmpty()
    }

private fun serializePatch(patch: Patch): Map<String, Any?> =
    mapOf(
        "name" to patch.name,
        "description" to patch.description,
        "default" to patch.default,
        "category" to normalizeValue(patch.category),
        "compatiblePackages" to patch.compatibility?.takeIf { it.isNotEmpty() }?.map(::serializeCompatibility),
        "options" to patch.options.values.map(::serializeOption),
    )

private fun serializeCompatibility(compatibility: Compatibility): Map<String, Any?> =
    mapOf(
        "packageName" to compatibility.packageName,
        "name" to compatibility.name,
        "description" to compatibility.description,
        "apkFileType" to compatibility.apkFileType?.name,
        "appIconColor" to
            compatibility.appIconColor?.let { color ->
                String.format(Locale.ROOT, "#%06X", RGB_COLOR_MASK and color)
            },
        "signatures" to compatibility.signatures,
        "targets" to compatibility.targets.map(::serializeTarget),
    )

private fun serializeTarget(target: AppTarget): Map<String, Any?> =
    mapOf(
        "version" to target.version,
        "versionCodes" to target.versionCodes,
        "isExperimental" to target.isExperimental,
        "minSdk" to target.minSdk,
        "description" to target.description,
    )

private fun serializeOption(option: Option<*>): Map<String, Any?> =
    mapOf(
        "key" to option.key,
        "title" to option.title,
        "description" to option.description,
        "required" to option.required,
        "type" to option.type.toString(),
        "default" to normalizeValue(option.default),
        "values" to normalizeValue(option.values),
    )

private fun normalizeValue(value: Any?): Any? =
    when (value) {
        null, is String, is Number, is Boolean -> value
        is Enum<*> -> value.name
        is Map<*, *> ->
            buildMap {
                value.forEach { (rawKey, rawValue) ->
                    val key = rawKey?.toString()?.takeIf(String::isNotBlank) ?: return@forEach
                    put(key, normalizeValue(rawValue))
                }
            }

        is Iterable<*> -> value.map(::normalizeValue)
        else ->
            if (value.javaClass.isArray) {
                List(
                    java.lang.reflect.Array
                        .getLength(value),
                ) { index ->
                    normalizeValue(
                        java.lang.reflect.Array
                            .get(value, index),
                    )
                }
            } else {
                value.toString()
            }
    }
