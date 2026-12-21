// Copyright (c) 2026 nvbangg (github.com/nvbangg)

package parser

import java.io.BufferedReader
import java.io.BufferedWriter
import java.io.File
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.io.PrintStream
import java.nio.file.Files
import java.util.Locale
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicInteger
import kotlin.system.exitProcess

private const val WORKER_FLAG = "--worker"
private const val MAIN_CLASS_NAME = "parser.MainKt"
private const val MPP_EXTENSION = "mpp"
private const val JSON_EXTENSION = "json"
private const val MAX_WORKERS = 4
private const val WORKER_MAX_HEAP = "-Xmx512m"
private const val WORKER_TIMEOUT_SECONDS = 90L
private const val WORKER_SHUTDOWN_SECONDS = 5L
private const val MAX_JOBS_PER_WORKER = 50
private const val PROTOCOL_OK = "OK"
private const val PROTOCOL_ERR_PREFIX = "ERR "
private const val PROTOCOL_DELIMITER = '\t'
private const val USAGE_MESSAGE = "Usage: bundle-parser <input-mpp-or-dir> <output-json-or-dir>"
private val ALLOWED_WORKER_ENV_VARS = setOf(
    "PATH",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "TEMP",
    "TMP",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
)

internal data class ParseTarget(val inputFile: File, val outputFile: File)

fun main(args: Array<String>) {
    if (args.size == 1 && args[0] == WORKER_FLAG) {
        runWorkerLoop()
        return
    }
    if (args.size != 2) {
        System.err.println(USAGE_MESSAGE)
        exitProcess(1)
    }
    val targets = resolveTargets(File(args[0]), File(args[1]))
    if (targets.isEmpty()) {
        println("Parsed 0/0 targets.")
        return
    }
    val parsedCount = runBatchWithWorkers(targets)
    println("Parsed $parsedCount/${targets.size} targets.")
}

internal fun resolveTargets(inputPath: File, outputPath: File): List<ParseTarget> {
    if (inputPath.isDirectory) {
        check(outputPath.isDirectory || outputPath.mkdirs()) { "Cannot create output directory: $outputPath" }
        val files = inputPath.listFiles()
            ?.filter { it.isFile && it.extension.equals(MPP_EXTENSION, ignoreCase = true) }
            ?.sortedBy { it.name.lowercase(Locale.ROOT) }
            .orEmpty()
        return files.map { file -> ParseTarget(file, File(outputPath, "${file.nameWithoutExtension}.$JSON_EXTENSION")) }
    }
    require(inputPath.isFile && inputPath.extension.equals(MPP_EXTENSION, ignoreCase = true)) {
        "Input must be an .$MPP_EXTENSION file or a directory: $inputPath"
    }
    val resolvedOutput =
        if (outputPath.isDirectory || !outputPath.extension.equals(JSON_EXTENSION, ignoreCase = true)) {
            check(outputPath.isDirectory || outputPath.mkdirs()) { "Cannot create output directory: $outputPath" }
            File(outputPath, "${inputPath.nameWithoutExtension}.$JSON_EXTENSION")
        } else {
            outputPath.parentFile?.let { parent ->
                check(parent.isDirectory || parent.mkdirs()) { "Cannot create output directory: $parent" }
            }
            outputPath
        }
    return listOf(ParseTarget(inputPath, resolvedOutput))
}

internal fun runBatchWithWorkers(
    targets: List<ParseTarget>,
    timeoutSeconds: Long = WORKER_TIMEOUT_SECONDS,
    maxWorkers: Int = MAX_WORKERS,
    maxJobsPerWorker: Int = MAX_JOBS_PER_WORKER,
): Int {
    if (targets.isEmpty()) return 0
    val queue = ConcurrentLinkedQueue(targets)
    val workerCount = minOf(maxWorkers, Runtime.getRuntime().availableProcessors().coerceAtLeast(1), targets.size)
    val parsedCount = AtomicInteger(0)
    val threads = (0 until workerCount).map {
        Thread {
            WorkerSession(timeoutSeconds, maxJobsPerWorker).use { session ->
                while (true) {
                    val target = queue.poll() ?: break
                    val errorMessage = session.parse(target)
                    if (errorMessage == null) {
                        parsedCount.incrementAndGet()
                        println("${target.inputFile.name}: Parsed successfully")
                    } else {
                        System.err.println("${target.inputFile.name}: $errorMessage")
                    }
                }
            }
        }.apply { start() }
    }
    threads.forEach { it.join() }
    return parsedCount.get()
}

private fun runWorkerLoop() {
    val protocolOut = PrintStream(System.out, true, Charsets.UTF_8)
    System.setOut(System.err)
    val reader = BufferedReader(InputStreamReader(System.`in`, Charsets.UTF_8))
    while (true) {
        val line = reader.readLine() ?: break
        val separatorIndex = line.indexOf(PROTOCOL_DELIMITER)
        if (separatorIndex <= 0 || separatorIndex >= line.lastIndex) {
            protocolOut.println("${PROTOCOL_ERR_PREFIX}Malformed worker request")
            continue
        }
        val inputFile = File(line.substring(0, separatorIndex))
        val outputFile = File(line.substring(separatorIndex + 1))
        try {
            extractBundle(inputFile, outputFile)
            protocolOut.println(PROTOCOL_OK)
        } catch (error: Throwable) {
            val summary = formatErrorSummary(error)
            protocolOut.println("$PROTOCOL_ERR_PREFIX$summary")
        }
    }
    exitProcess(0)
}

private fun formatErrorSummary(error: Throwable): String {
    val message = error.message?.replace('\r', ' ')?.replace('\n', ' ')?.trim().orEmpty()
    val typeName = error::class.simpleName ?: error::class.java.name
    return if (message.isNotEmpty()) "$typeName: $message" else typeName
}

private fun resolveJavaExecutable(): String {
    val isWindows = System.getProperty("os.name").lowercase(Locale.ROOT).contains("win")
    val binaryName = if (isWindows) "java.exe" else "java"
    return File(System.getProperty("java.home"), "bin/$binaryName").absolutePath
}

internal fun sanitizeWorkerEnvironment(environment: MutableMap<String, String>) {
    val allowed = environment.filterKeys { key -> key.uppercase(Locale.ROOT) in ALLOWED_WORKER_ENV_VARS }
    environment.clear()
    environment.putAll(allowed)
}

private class WorkerSession(
    private val timeoutSeconds: Long,
    private val maxJobsPerWorker: Int,
) : AutoCloseable {
    private val workDir: File = Files.createTempDirectory("bundle-parser-worker-").toFile()
    private var process: Process? = null
    private var writer: BufferedWriter? = null
    private var reader: BufferedReader? = null
    private var jobsHandled = 0
    private val readerExecutor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "bundle-parser-worker-reader").apply { isDaemon = true }
    }

    fun parse(target: ParseTarget): String? {
        if (jobsHandled >= maxJobsPerWorker) {
            stopProcess(graceful = true)
        }
        ensureStarted()
        val activeWriter = writer ?: return "Worker failed to start"
        val activeReader = reader ?: return "Worker failed to start"
        val request = "${target.inputFile.absolutePath}$PROTOCOL_DELIMITER${target.outputFile.absolutePath}"
        val response = try {
            activeWriter.write(request)
            activeWriter.newLine()
            activeWriter.flush()
            val responseFuture = readerExecutor.submit<String?> { activeReader.readLine() }
            try {
                responseFuture.get(timeoutSeconds, TimeUnit.SECONDS)
            } catch (_: TimeoutException) {
                responseFuture.cancel(true)
                stopProcess(graceful = false)
                return "Timed out after ${timeoutSeconds}s"
            }
        } catch (error: Exception) {
            stopProcess(graceful = false)
            return formatErrorSummary(error)
        }
        if (response == null) {
            stopProcess(graceful = false)
            return "Worker exited unexpectedly"
        }
        jobsHandled++
        return when {
            response == PROTOCOL_OK -> null
            response.startsWith(PROTOCOL_ERR_PREFIX) -> response.removePrefix(PROTOCOL_ERR_PREFIX)
            else -> {
                stopProcess(graceful = false)
                "Unexpected worker response: $response"
            }
        }
    }

    private fun ensureStarted() {
        val current = process
        if (current != null && current.isAlive) return
        stopProcess(graceful = false)
        val builder = ProcessBuilder(
            resolveJavaExecutable(),
            WORKER_MAX_HEAP,
            "-Djava.io.tmpdir=${workDir.absolutePath}",
            "-cp",
            System.getProperty("java.class.path"),
            MAIN_CLASS_NAME,
            WORKER_FLAG,
        )
            .directory(workDir)
            .redirectError(ProcessBuilder.Redirect.INHERIT)
        sanitizeWorkerEnvironment(builder.environment())
        val launched = builder.start()
        process = launched
        writer = BufferedWriter(OutputStreamWriter(launched.outputStream, Charsets.UTF_8))
        reader = BufferedReader(InputStreamReader(launched.inputStream, Charsets.UTF_8))
        jobsHandled = 0
    }

    private fun stopProcess(graceful: Boolean) {
        val current = process
        closeQuietly(writer)
        closeQuietly(reader)
        writer = null
        reader = null
        process = null
        jobsHandled = 0
        if (current == null) return
        if (graceful) {
            val exited = runCatching { current.waitFor(WORKER_SHUTDOWN_SECONDS, TimeUnit.SECONDS) }.getOrDefault(false)
            if (!exited) {
                current.destroyForcibly()
            }
        } else {
            current.destroyForcibly()
        }
    }

    private fun closeQuietly(resource: AutoCloseable?) {
        try {
            resource?.close()
        } catch (_: Exception) {
        }
    }

    override fun close() {
        stopProcess(graceful = true)
        readerExecutor.shutdownNow()
        if (!workDir.deleteRecursively()) {
            workDir.walkBottomUp().forEach(File::deleteOnExit)
        }
    }
}
