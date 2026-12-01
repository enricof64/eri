// SPDX-License-Identifier: AGPL-3.0-only
// :app-messaggi — "ERI Message": a unified chat list and conversation over the
// personal Matrix homeserver, bridging the owner's two personal
// WhatsApp accounts and his two SMS/RCS numbers (mautrix-whatsapp +
// mautrix-gmessages, both LAN/Tailscale-only). Login to Matrix, a chronological
// room list across both sources, and a conversation view with send + live sync.
//
// No end-to-end encryption on these rooms (both bridges run with
// `encryption.allow: false`, verified against the live server), so this talks
// to the plain Matrix Client-Server REST API over the `ktor` client already
// used elsewhere in this repo — no need for the matrix-rust-sdk Kotlin
// bindings (`org.matrix.rustcomponents:sdk-android`), which exist on Maven
// Central but pull in native UniFFI bindings and sliding-sync machinery built
// for E2EE clients. See the module README for the full reasoning.
//
// SDK levels, versioning, signing and R8: `brain.android.application`
// (build-logic/), the same as the other apps.
plugins {
    alias(libs.plugins.brain.android.application)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
}

// Everything deployment-specific is a Gradle property or an environment
// variable; nothing personal is baked into the code.
fun setting(property: String, env: String): String? =
    providers.gradleProperty(property).orNull?.takeIf { it.isNotBlank() }
        ?: System.getenv(env)?.takeIf { it.isNotBlank() }

/** This app's id (`.debug` is appended for debug builds). */
val messaggiApplicationId = setting("brain.messaggi.applicationId", "BRAIN_MESSAGGI_APPLICATION_ID") ?: "io.github.enricof64.eri.messaggi"
val messaggiAppName = setting("brain.messaggi.appName", "BRAIN_MESSAGGI_APP_NAME") ?: "ERI Message"
/** Second Brain's id: its profile can be shared with this app (same suffix rule) — the
 * «Usa il profilo di ERI Brain» shortcut in EriOnboarding, same property/env name and default
 * as app-phone's own `secondBrainApplicationId`, read once per app. */
val secondBrainApplicationId = setting("brain.secondBrain.applicationId", "BRAIN_SECOND_BRAIN_APPLICATION_ID") ?: "io.github.enricof64.eri"
/** The Matrix homeserver pre-filled on the login screen; empty = the user types it. */
val defaultHomeserverUrl = setting("brain.messaggi.homeserverUrl", "BRAIN_MESSAGGI_HOMESERVER_URL") ?: ""
/** The ERI/brain-assist server pre-filled in «Collega ERI» (roadmap item 4) — SAME property/env
 * name as every other app (`app-phone`, `app-notes`, ...), not a `messaggi`-prefixed one: it is
 * one server for the whole family, read once per app from this shared setting. Empty = the
 * person types it or scans a QR. */
val defaultServerUrl = setting("brain.defaultServerUrl", "BRAIN_DEFAULT_SERVER_URL") ?: ""

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "io.github.enricof64.eri.messaggi"

    defaultConfig {
        applicationId = messaggiApplicationId
        resValue("string", "app_name", messaggiAppName)
        buildConfigField("String", "DEFAULT_HOMESERVER_URL", quoted(defaultHomeserverUrl))
        buildConfigField("String", "DEFAULT_SERVER_URL", quoted(defaultServerUrl))
    }

    buildTypes {
        getByName("debug") {
            buildConfigField("String", "SECOND_BRAIN_PACKAGE", quoted("$secondBrainApplicationId.debug"))
            manifestPlaceholders["secondBrainPackage"] = "$secondBrainApplicationId.debug"
        }
        getByName("release") {
            buildConfigField("String", "SECOND_BRAIN_PACKAGE", quoted(secondBrainApplicationId))
            manifestPlaceholders["secondBrainPackage"] = secondBrainApplicationId
        }
    }

    buildFeatures {
        compose = true
    }

    // Robolectric needs the merged resources and manifest (Android reference screenshots, src/testDebug/.../parity).
    testOptions.unitTests.isIncludeAndroidResources = true

    packaging {
        resources.excludes += setOf("/META-INF/{AL2.0,LGPL2.1}", "/META-INF/INDEX.LIST", "/META-INF/io.netty.versions.properties")
    }
}

apply(from = "../gradle/parity.gradle.kts")

dependencies {
    // KeystoreSecretStorage/PrefsKeyValueStorage for the Matrix session, and the
    // generic `brainHttpClient()` (OkHttp + kotlinx.serialization JSON, lenient,
    // unknown-keys-tolerant — exactly what the Matrix CS API needs) — no
    // Second-Brain-specific headers are installed unless you pass them in.
    implementation(project(":core:model"))
    implementation(project(":core:network"))
    // SQLite shared with iOS: SQL layer, schemas, store logic and models (SPEC §210).
    implementation(project(":core:store"))
    implementation(project(":core:designsystem"))
    // The shared part of ERI Message: the strings in Compose Multiplatform resources (SPEC 530).
    implementation(project(":core:messaggi"))
    // «Collega ERI» (roadmap item 4): the same account-linking flow (OnboardingScreen/
    // OnboardingViewModel/QR scan) already used by app-phone/app-notes/app-tasks, reused wholesale
    // rather than reimplemented — see MainActivity's `EriOnboarding`. The Matrix login above is
    // this app's own, separate identity and keeps working with no ERI profile at all; the link
    // only unlocks brain-assist-backed features (draft/riassunti, Monica — roadmap items 5/7).
    implementation(project(":core:onboarding"))
    // Real push notifications (SPEC: Matrix pusher -> ntfy's Matrix push gateway): the
    // UnifiedPush connector + channel/permission helpers shared with the rest of the family —
    // see `push/MessaggiPushManager.kt` for why the registration itself is NOT `:core:push`'s
    // own `PushRegistrar` (that one targets a brain-assist-style server, not a Matrix homeserver).
    implementation(project(":core:push"))

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.ktor.client.core)
    implementation(libs.androidx.core.ktx)
    // Optional local-SMS notifications: one cheap periodic job, only enqueued while the person has
    // turned both «Read SMS from this phone» and its notifications on.
    implementation(libs.androidx.work.runtime.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.material3)
    implementation(libs.compose.material.icons)
    implementation(libs.compose.ui.tooling.preview)
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
    // MatrixApiTest: verifies the exact request shape (method/path/headers/body) of a MatrixApi
    // call against a fake transport, same pattern :core:network's own *ApiTest files use for
    // BrainApi — no real network call, no server needed.
    testImplementation(libs.ktor.client.mock)
    // Reference screenshots on the JVM (see src/testDebug/.../parity); skipped unless PARITY_SHOTS_DIR is set.
    testImplementation(libs.robolectric)
    testImplementation(libs.roborazzi)
    testImplementation(libs.roborazzi.compose)
    testImplementation(libs.compose.ui.test.junit4)
}
