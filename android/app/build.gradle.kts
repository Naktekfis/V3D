import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val local = Properties().apply {
    val file = rootProject.file("local.properties")
    if (file.isFile) file.inputStream().use { load(it) }
}

fun quoted(value: String) = buildString {
    append('"')
    value.forEach { character ->
        when (character) {
            '\\' -> append("\\\\")
            '"' -> append("\\\"")
            '\n' -> append("\\n")
            '\r' -> append("\\r")
            '\t' -> append("\\t")
            else -> append(character)
        }
    }
    append('"')
}

android {
    namespace = "id.v3d.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "id.v3d.app"
        minSdk = 26
        targetSdk = 35
        versionCode = 7
        versionName = "2.0-beta1"

        mapOf(
            "SERVER_URL" to "server.url",
            "VPN_URL" to "server.vpnUrl",
            "PHONE_TOKEN" to "server.token",
            "CERT_SHA256" to "server.fingerprint"
        ).forEach { (field, key) ->
            buildConfigField("String", field, quoted(local.getProperty(key, "")))
        }
    }

    signingConfigs {
        create("release") {
            local.getProperty("release.store")?.let { storeFile = file(it) }
            storePassword = local.getProperty("release.password")
            // Keep this alias for the existing signing key.
            keyAlias = "vt3d"
            keyPassword = local.getProperty("release.password")
        }
    }

    buildTypes {
        release {
            signingConfig = signingConfigs["release"]
            // Shared with others, so it must never carry the owner's own access.
            buildConfigField("String", "PHONE_TOKEN", quoted(""))
        }
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    val cameraVersion = "1.4.2"
    implementation("androidx.camera:camera-camera2:$cameraVersion")
    implementation("androidx.camera:camera-lifecycle:$cameraVersion")
    implementation("androidx.camera:camera-video:$cameraVersion")
    implementation("androidx.camera:camera-view:$cameraVersion")
    implementation("androidx.core:core:1.13.0")
    implementation("androidx.work:work-runtime:2.10.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}

tasks.register<Copy>("exportApk") {
    dependsOn("assembleDebug")
    from(layout.buildDirectory.file("outputs/apk/debug/app-debug.apk"))
    into(rootProject.layout.buildDirectory)
    rename { "v3d-debug.apk" }
}

tasks.register<Copy>("exportRelease") {
    dependsOn("assembleRelease")
    from(layout.buildDirectory.file("outputs/apk/release/app-release.apk"))
    into(rootProject.layout.buildDirectory)
    rename { "v3d.apk" }
}
