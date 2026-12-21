// Copyright (c) 2026 nvbangg (github.com/nvbangg)

package parser

import app.morphe.patcher.patch.AppTarget
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.Option
import app.morphe.patcher.patch.Patch
import app.morphe.patcher.patch.loadPatchesFromJar
import com.google.gson.Gson
import com.google.gson.GsonBuilder
import com.google.gson.JsonArray
import com.google.gson.JsonElement
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.google.gson.JsonPrimitive
import java.io.File
import java.nio.file.AtomicMoveNotSupportedException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.Locale
import java.util.jar.JarFile

private val MANIFEST_VERSION_ATTRIBUTES = listOf("Version", "Bundle-Version", "Implementation-Version")
private const val RGB_COLOR_MASK = 0xFFFFFF
private const val TEMP_FILE_SUFFIX = ".tmp"
private val PRETTY_GSON: Gson = GsonBuilder()
    .setPrettyPrinting()
    .disableHtmlEscaping()
    .serializeNulls()
    .create()

internal fun extractBundle(mppFile: File, outputFile: File) {
    require(mppFile.isFile) { "Bundle file not found: $mppFile" }
    val bundleVersion = readManifestVersion(mppFile)
    val serializedPatches = prepareLoadableJar(mppFile).use { prepared ->
        val loadedPatches = loadPatchesFromJar(setOf(prepared.jarFile))
        val namedPatches = loadedPatches
            .filter { !it.name.isNullOrBlank() }
            .sortedWith(
                compareBy<Patch>(
                    { it.name },
                    { it.compatibility?.firstOrNull()?.packageName.orEmpty() },
                    { it.description.orEmpty() },
                ),
            )
        check(namedPatches.isNotEmpty()) { "No patches found" }
        JsonArray().apply {
            namedPatches.forEach { patch -> add(serializePatch(patch)) }
        }
    }
    val payload = JsonObject().apply {
        addProperty("version", bundleVersion)
        add("patches", serializedPatches)
    }
    writeTextAtomically(outputFile, PRETTY_GSON.toJson(payload))
}

private fun readManifestVersion(mppFile: File): String = JarFile(mppFile).use { archive ->
    val attributes = archive.manifest?.mainAttributes ?: return@use ""
    MANIFEST_VERSION_ATTRIBUTES.firstNotNullOfOrNull { key ->
        attributes.getValue(key)?.trim()?.takeIf(String::isNotEmpty)
    }.orEmpty()
}

private fun serializePatch(patch: Patch): JsonObject = JsonObject().apply {
    add("name", toJsonElement(patch.name))
    add("description", toJsonElement(patch.description))
    addProperty("default", patch.default)
    add("category", toJsonElement(patch.category))
    val compatibilityList = patch.compatibility
    add(
        "compatiblePackages",
        if (compatibilityList.isNullOrEmpty()) JsonNull.INSTANCE else serializeCompatibilities(compatibilityList),
    )
    add(
        "options",
        JsonArray().apply {
            patch.options.values.forEach { option -> add(serializeOption(option)) }
        },
    )
}

private fun serializeCompatibilities(compatibilities: List<Compatibility>): JsonArray = JsonArray().apply {
    compatibilities.forEach { compatibility ->
        add(
            JsonObject().apply {
                add("packageName", toJsonElement(compatibility.packageName))
                add("name", toJsonElement(compatibility.name))
                add("description", toJsonElement(compatibility.description))
                add("apkFileType", toJsonElement(compatibility.apkFileType?.name))
                add(
                    "appIconColor",
                    toJsonElement(
                        compatibility.appIconColor?.let { color ->
                            String.format(Locale.ROOT, "#%06X", RGB_COLOR_MASK and color)
                        },
                    ),
                )
                add("signatures", toJsonElement(compatibility.signatures))
                add(
                    "targets",
                    JsonArray().apply {
                        compatibility.targets.forEach { target -> add(serializeTarget(target)) }
                    },
                )
            },
        )
    }
}

private fun serializeTarget(target: AppTarget): JsonObject = JsonObject().apply {
    add("version", toJsonElement(target.version))
    add("versionCodes", toJsonElement(target.versionCodes))
    addProperty("isExperimental", target.isExperimental)
    add("minSdk", toJsonElement(target.minSdk))
    add("description", toJsonElement(target.description))
}

private fun serializeOption(option: Option<*>): JsonObject = JsonObject().apply {
    addProperty("key", option.key)
    add("title", toJsonElement(option.title))
    add("description", toJsonElement(option.description))
    addProperty("required", option.required)
    addProperty("type", option.type.toString())
    add("default", toJsonElement(option.default))
    add("values", toJsonElement(option.values))
}

private fun toJsonElement(value: Any?): JsonElement = when (value) {
    null -> JsonNull.INSTANCE
    is String -> JsonPrimitive(value)
    is Number -> JsonPrimitive(value)
    is Boolean -> JsonPrimitive(value)
    is Enum<*> -> JsonPrimitive(value.name)
    is Map<*, *> -> JsonObject().apply {
        value.entries.forEach { (rawKey, rawValue) ->
            val key = rawKey?.toString()?.takeIf(String::isNotBlank) ?: return@forEach
            add(key, toJsonElement(rawValue))
        }
    }

    is Iterable<*> -> JsonArray().apply {
        value.forEach { item -> add(toJsonElement(item)) }
    }

    else -> if (value.javaClass.isArray) {
        JsonArray().apply {
            val length = java.lang.reflect.Array.getLength(value)
            for (index in 0 until length) {
                add(toJsonElement(java.lang.reflect.Array.get(value, index)))
            }
        }
    } else {
        JsonPrimitive(value.toString())
    }
}

private fun writeTextAtomically(destination: File, content: String) {
    val resolvedDestination = destination.absoluteFile
    val parentDir = checkNotNull(resolvedDestination.parentFile) { "Cannot resolve output directory: $destination" }
    parentDir.mkdirs()
    val tempFile = Files.createTempFile(parentDir.toPath(), resolvedDestination.name, TEMP_FILE_SUFFIX)
    try {
        Files.writeString(tempFile, content, Charsets.UTF_8)
        try {
            Files.move(
                tempFile,
                resolvedDestination.toPath(),
                StandardCopyOption.REPLACE_EXISTING,
                StandardCopyOption.ATOMIC_MOVE,
            )
        } catch (_: AtomicMoveNotSupportedException) {
            Files.move(tempFile, resolvedDestination.toPath(), StandardCopyOption.REPLACE_EXISTING)
        }
    } catch (error: Throwable) {
        Files.deleteIfExists(tempFile)
        throw error
    }
}
