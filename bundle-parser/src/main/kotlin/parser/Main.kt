// Copyright (c) 2026 nvbangg (github.com/nvbangg)

package parser

import java.io.File
import java.io.PrintStream
import kotlin.system.exitProcess

private const val MPP_EXTENSION = "mpp"
private const val USAGE_MESSAGE = "Usage: morphe-bundle-parser <input-mpp>"

fun main(args: Array<String>) {
    if (args.size != 1) {
        System.err.println(USAGE_MESSAGE)
        exitProcess(1)
    }
    val inputFile = File(args[0])
    if (!inputFile.isFile || !inputFile.extension.equals(MPP_EXTENSION, ignoreCase = true)) {
        System.err.println("Input must be an .$MPP_EXTENSION file: $inputFile")
        exitProcess(1)
    }
    val outputStream = PrintStream(System.out, true, Charsets.UTF_8)
    System.setOut(System.err)
    try {
        outputStream.println(extractBundleJson(inputFile))
        outputStream.flush()
    } catch (error: Throwable) {
        System.err.println(formatErrorSummary(error))
        exitProcess(1)
    }
    exitProcess(0)
}

private fun formatErrorSummary(error: Throwable): String {
    val message =
        error.message
            ?.replace('\r', ' ')
            ?.replace('\n', ' ')
            ?.trim()
            .orEmpty()
    val typeName = error::class.simpleName ?: error::class.java.name
    return if (message.isNotEmpty()) "$typeName: $message" else typeName
}
