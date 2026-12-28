// SPDX-License-Identifier: MPL-2.0
// P4b: per scaricare e verificare l'AAR di sherpa-onnx (sotto).
import java.net.URI
import java.security.MessageDigest

// Modulo :androidApp — l'APK "Second Brain" (app completa + Assist).
// SDK, versione, firma e tipi di build: plugin `brain.android.application`
// (build-logic/). applicationId is `io.github.enricof64.eri` (`.debug` for debug)
// since #384: keep it stable from now on, the installed
// app only upgrades while it stays the same.
plugins {
    alias(libs.plugins.brain.android.application)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
}

// P4 «voce offline»: sherpa-onnx (k2-fsa, Apache-2.0) per STT/TTS/KWS sul telefono.
//
// Perché un AAR scaricato e non una dipendenza Maven: sherpa-onnx NON è su
// Maven Central, e su JitPack il pom punta a coordinate che non esistono
// (verificato il 06/10/2026: .aar 404). Si usa la variante
// `static-link-onnxruntime`: onnxruntime è DENTRO libsherpa-onnx-jni.so, così
// non si scontra con il libonnxruntime.so che porta android-vad (Silero, P1) —
// due librerie con lo stesso nome nell'APK e versioni diverse sarebbero un
// crash a runtime, non un errore di build.
//
// Il file si scarica UNA volta (CI e build locali) in third_party/, si
// verifica con SHA-256 e non entra nel repository (38 MB, 4 ABI; nell'APK
// restano solo arm64-v8a e x86_64 per gli abiFilters del modulo).

val sherpaVersion = "1.13.8"
val sherpaSha256 = "b22c3fc1b6a45666d28892bb2f7694beeb77a8362d7ebd77c1a5431ec9435471"
val sherpaAar = rootProject.file("third_party/sherpa-onnx-static-link-onnxruntime-$sherpaVersion.aar")

fun sherpaSha256Of(f: File): String {
    val md = MessageDigest.getInstance("SHA-256")
    f.inputStream().use { input ->
        val buf = ByteArray(1 shl 16)
        while (true) {
            val n = input.read(buf)
            if (n < 0) break
            md.update(buf, 0, n)
        }
    }
    return md.digest().joinToString("") { "%02x".format(it) }
}

if (!sherpaAar.isFile || sherpaSha256Of(sherpaAar) != sherpaSha256) {
    sherpaAar.parentFile.mkdirs()
    val url = "https://github.com/k2-fsa/sherpa-onnx/releases/download/v$sherpaVersion/" +
        "sherpa-onnx-static-link-onnxruntime-$sherpaVersion.aar"
    logger.lifecycle("sherpa-onnx: scarico $url")
    val tmp = File(sherpaAar.path + ".part")
    URI(url).toURL().openStream().use { input -> tmp.outputStream().use { input.copyTo(it) } }
    val got = sherpaSha256Of(tmp)
    if (got != sherpaSha256) {
        tmp.delete()
        throw GradleException("sherpa-onnx: SHA-256 $got diverso da $sherpaSha256 — file scartato")
    }
    tmp.renameTo(sherpaAar)
}

// "Continue in the chat app" (Assist pill, notifications): the chat app's id and
// name are deployment settings, like in app-chat/build.gradle.kts.
fun setting(property: String, env: String): String? =
    providers.gradleProperty(property).orNull?.takeIf { it.isNotBlank() }
        ?: System.getenv(env)?.takeIf { it.isNotBlank() }

val chatApplicationId = setting("brain.chat.applicationId", "BRAIN_CHAT_APPLICATION_ID") ?: "io.github.enricof64.eri.chat"
// SPEC §189.31: the `call` tool hands calls to ERI Phone of the same build type
// an invitation to ERI Files (a share offered to the person) is answered in ERI Files, which owns the inbox
val filesApplicationId = setting("brain.files.applicationId", "BRAIN_FILES_APPLICATION_ID") ?: "io.github.enricof64.eri.files"
// a new-mail notification (`brain://mail...`) is opened by ERI Mail, which owns mail notifications
val mailApplicationId = setting("brain.mail.applicationId", "BRAIN_MAIL_APPLICATION_ID") ?: "io.github.enricof64.eri.mail"
val phoneApplicationId = setting("brain.phone.applicationId", "BRAIN_PHONE_APPLICATION_ID") ?: "io.github.enricof64.eri.phone"
val chatAppName = setting("brain.chat.appName", "BRAIN_CHAT_APP_NAME") ?: "ERI Chat"
/** Server pre-filled in onboarding and used by invites without one; empty = the user types it or scans a QR. */
val defaultServerUrl = setting("brain.defaultServerUrl", "BRAIN_DEFAULT_SERVER_URL") ?: ""
/**
 * Offline wake word (sherpa-onnx KWS): the label is what the user SAYS (shown in
 * the UI), the keywords are the KWS model's BPE tokens, lines separated by `;`.
 * Empty = the user's choice in the settings (VoicePacks.WAKE_WORDS); keywords set
 * = this build's own word, no choice offered.
 */
val wakeWordLabel = setting("brain.wakeWord.label", "BRAIN_WAKE_WORD_LABEL") ?: ""
val wakeWordKeywords = setting("brain.wakeWord.keywords", "BRAIN_WAKE_WORD_KEYWORDS") ?: ""

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "io.github.enricof64.eri"

    defaultConfig {
        applicationId = "io.github.enricof64.eri"

        // onnxruntime (per Silero VAD) porta librerie native per 4 ABI: si
        // tengono solo arm64 (telefoni) e x86_64 (emulatore).
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }

        resValue("string", "chat_app_name", chatAppName)
        buildConfigField("String", "DEFAULT_SERVER_URL", quoted(defaultServerUrl))
        buildConfigField("String", "WAKE_WORD_LABEL", quoted(wakeWordLabel))
        buildConfigField("String", "WAKE_WORD_KEYWORDS", quoted(wakeWordKeywords))
    }

    buildTypes {
        // A debug Second Brain hands off to a debug chat app, a release one to a release one.
        getByName("debug") {
            buildConfigField("String", "CHAT_PACKAGE", quoted("$chatApplicationId.debug"))
            manifestPlaceholders["chatPackage"] = "$chatApplicationId.debug"
            buildConfigField("String", "PHONE_PACKAGE", quoted("$phoneApplicationId.debug"))
            manifestPlaceholders["phonePackage"] = "$phoneApplicationId.debug"
            buildConfigField("String", "FILES_PACKAGE", quoted("$filesApplicationId.debug"))
            manifestPlaceholders["filesPackage"] = "$filesApplicationId.debug"
            buildConfigField("String", "MAIL_PACKAGE", quoted("$mailApplicationId.debug"))
            manifestPlaceholders["mailPackage"] = "$mailApplicationId.debug"
        }
        getByName("release") {
            buildConfigField("String", "CHAT_PACKAGE", quoted(chatApplicationId))
            manifestPlaceholders["chatPackage"] = chatApplicationId
            buildConfigField("String", "PHONE_PACKAGE", quoted(phoneApplicationId))
            manifestPlaceholders["phonePackage"] = phoneApplicationId
            buildConfigField("String", "FILES_PACKAGE", quoted(filesApplicationId))
            manifestPlaceholders["filesPackage"] = filesApplicationId
            buildConfigField("String", "MAIL_PACKAGE", quoted(mailApplicationId))
            manifestPlaceholders["mailPackage"] = mailApplicationId
        }
    }

    buildFeatures {
        compose = true
    }

    packaging {
        resources.excludes += setOf("/META-INF/{AL2.0,LGPL2.1}", "/META-INF/INDEX.LIST", "/META-INF/io.netty.versions.properties")
        // libonnxruntime.so (Silero VAD) pesa ~20 MB per ABI non compressa:
        // compressa nell'APK, scompattata all'installazione. Scaricare con
        // Obtainium ~25 MB in meno vale qualche MB su disco.
        jniLibs.useLegacyPackaging = true
        // P4b: l'AAR di sherpa-onnx porta un libonnxruntime.so dinamico SOLO per x86
        // (32 bit), che si scontra con quello di android-vad durante il merge, prima
        // che gli abiFilters lo scartino. x86 e armeabi-v7a non vanno comunque nell'APK.
        jniLibs.excludes += setOf("lib/x86/**", "lib/armeabi-v7a/**")
    }
}

// Robolectric needs the merged resources and manifest (Android reference screenshots, src/testDebug/.../parity).
android.testOptions.unitTests.isIncludeAndroidResources = true

apply(from = "../gradle/parity.gradle.kts")

dependencies {
    implementation(project(":core:assist"))
    implementation(project(":core:designsystem"))
    implementation(project(":core:onboarding"))
    // the shared screens and strings of ERI Brain (SPEC 520): the strings of this app live in their Compose resources
    implementation(project(":core:brainshell"))
    // the person page (written once in common code) takes its types from here
    implementation(project(":core:phone"))
    implementation(project(":core:today"))
    implementation(project(":core:tasks"))
    implementation(project(":core:wiki"))

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)

    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.ui.graphics)
    implementation(libs.compose.foundation)
    implementation(libs.compose.material3)
    implementation(libs.compose.material.icons)
    implementation(libs.compose.ui.tooling.preview)
    debugImplementation(libs.compose.ui.tooling)

    // Notifiche (UnifiedPush, distributore = app ntfy) e QR del profilo (ZXing).
    implementation(project(":core:push"))
    implementation(libs.zxing.android.embedded)
    // Voce (P1): VAD sul telefono per fine del parlato e barge-in.
    implementation(libs.android.vad.silero)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
    // Reference screenshots on the JVM (see src/testDebug/.../parity); only run by ./gradlew recordParityShots.
    testImplementation(libs.robolectric)
    testImplementation(libs.roborazzi)
    testImplementation(libs.roborazzi.compose)
    testImplementation(libs.compose.ui.test.junit4)

    // Sezioni dell'app: mappa OpenStreetMap (Mappa + Foto)
    implementation(libs.osmdroid.android)

    // P3 «Occhi»: videochiamata a turni (anteprima + ultimo fotogramma)
    implementation(libs.camera.camera2)
    implementation(libs.camera.lifecycle)
    implementation(libs.camera.view)

    // P4 «Locale»: LLM sul telefono (Gemma 4 E2B/E4B in .litertlm, scaricato a richiesta)
    implementation(libs.litertlm.android)
    // P4 «voce offline»: STT/TTS/KWS sul telefono (sherpa-onnx, onnxruntime
    // statico dentro la sua .so) + estrazione dei pacchetti dei modelli.
    implementation(fileTree(rootProject.file("third_party")) { include("sherpa-onnx-static-link-onnxruntime-*.aar") })
    implementation(libs.commons.compress)
    // Guava in compilazione: ListenableFuture di CameraX (CameraFrames.kt). Android Auto
    // vive solo in ERI Chat (SPEC §179); car-app arriva qui solo a runtime via core:assist.
    implementation(libs.guava.android)
    // P7 «Chiamate»: recupero periodico delle registrazioni (WorkManager)
    implementation(libs.androidx.work.runtime.ktx)
    // ERI News: home-screen widget (Glance) and articles in Custom Tabs
    implementation(libs.androidx.glance.appwidget)
    implementation(libs.androidx.glance.material3)
    implementation(libs.androidx.browser)
}
