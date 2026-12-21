import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import java.util.Properties

plugins {
    alias(libs.plugins.kotlin)
    application
}

val localProperties: Properties = Properties().apply {
    sequenceOf(rootDir.resolve("local.properties"), rootDir.parentFile?.resolve("local.properties"))
        .firstOrNull { it?.isFile == true }
        ?.inputStream()
        ?.use(::load)
}

val githubPackagesUser: String? =
    providers.gradleProperty("gpr.user").orNull?.takeIf(String::isNotBlank)
        ?: localProperties.getProperty("gpr.user")?.takeIf(String::isNotBlank)
        ?: System.getenv("GITHUB_ACTOR")?.takeIf(String::isNotBlank)

val githubPackagesToken: String? =
    providers.gradleProperty("gpr.key").orNull?.takeIf(String::isNotBlank)
        ?: localProperties.getProperty("gpr.key")?.takeIf(String::isNotBlank)
        ?: sequenceOf("GITHUB_PACKAGES_TOKEN", "GITHUB_TOKEN", "GIT_TOKEN")
            .mapNotNull { System.getenv(it)?.takeIf(String::isNotBlank) }
            .firstOrNull()

repositories {
    mavenCentral()
    google()
    maven {
        url = uri("https://jitpack.io")
        content {
            includeGroup("com.github.MorpheApp")
            includeGroup("com.github.MorpheApp.smali")
        }
    }
    mapOf(
        "MorphePackages" to "https://maven.pkg.github.com/MorpheApp/morphe-patcher",
        "MorpheRegistryPackages" to "https://maven.pkg.github.com/MorpheApp/registry",
    ).forEach { repoName, repoUrl ->
        maven {
            name = repoName
            url = uri(repoUrl)
            content {
                includeGroup("app.morphe")
            }
            credentials {
                username = githubPackagesUser
                password = githubPackagesToken
            }
            authentication {
                create<org.gradle.authentication.http.BasicAuthentication>("basic")
            }
        }
    }
}

dependencies {
    implementation(libs.morphe.patcher)
    implementation(libs.gson)
    implementation(libs.dex.translator)
    implementation(libs.asm)
    testImplementation(kotlin("test"))
}

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin {
    jvmToolchain(21)
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
        allWarningsAsErrors.set(true)
        freeCompilerArgs.add("-Xskip-prerelease-check")
    }
}

application {
    mainClass.set("parser.MainKt")
}

tasks.named<JavaExec>("run") {
    val inputPath = providers.gradleProperty("input").orNull
    val outputPath = providers.gradleProperty("output").orNull
    if (inputPath != null && outputPath != null) {
        args(inputPath, outputPath)
    }
}
