// :app-messaggi — "ERI Messaggi": a unified chat list and conversation over the
// personal Matrix homeserver, bridging Enrico's two personal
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
val messaggiAppName = setting("brain.messaggi.appName", "BRAIN_MESSAGGI_APP_NAME") ?: "ERI Messaggi"
/** The Matrix homeserver pre-filled on the login screen; empty = the user types it. */
val defaultHomeserverUrl = setting("brain.messaggi.homeserverUrl", "BRAIN_MESSAGGI_HOMESERVER_URL") ?: ""
/** The UnifiedPush/Matrix push-gateway's own notify endpoint (e.g. ntfy's own
 * `/_matrix/push/v1/notify`) — a fork with a different gateway (or none) sets this; empty means
 * `MessaggiPushManager` never registers a pusher (see its own doc). */
val pushGatewayUrl = setting("brain.messaggi.pushGatewayUrl", "BRAIN_MESSAGGI_PUSH_GATEWAY_URL") ?: ""

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "io.github.enricof64.eri.messaggi"

    defaultConfig {
        applicationId = messaggiApplicationId
        resValue("string", "app_name", messaggiAppName)
        buildConfigField("String", "DEFAULT_HOMESERVER_URL", quoted(defaultHomeserverUrl))
        buildConfigField("String", "PUSH_GATEWAY_URL", quoted(pushGatewayUrl))
    }

    buildFeatures {
        compose = true
    }

    packaging {
        resources.excludes += setOf("/META-INF/{AL2.0,LGPL2.1}", "/META-INF/INDEX.LIST", "/META-INF/io.netty.versions.properties")
    }
}

dependencies {
    // KeystoreSecretStorage/PrefsKeyValueStorage for the Matrix session, and the
    // generic `brainHttpClient()` (OkHttp + kotlinx.serialization JSON, lenient,
    // unknown-keys-tolerant — exactly what the Matrix CS API needs) — no
    // Second-Brain-specific headers are installed unless you pass them in.
    implementation(project(":core:model"))
    implementation(project(":core:network"))
    implementation(project(":core:designsystem"))
    // Real push notifications (SPEC: Matrix pusher -> ntfy's Matrix push gateway): the
    // UnifiedPush connector + channel/permission helpers shared with the rest of the family —
    // see `push/MessaggiPushManager.kt` for why the registration itself is NOT `:core:push`'s
    // own `PushRegistrar` (that one targets a brain-assist-style server, not a Matrix homeserver).
    implementation(project(":core:push"))

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.ktor.client.core)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.material3)
    implementation(libs.compose.material.icons)
    debugImplementation(libs.compose.ui.tooling)

    testImplementation(kotlin("test"))
    testImplementation(libs.kotlinx.coroutines.test)
}
