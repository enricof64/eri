// SPDX-License-Identifier: AGPL-3.0-only
// Build di radice: dichiara i plugin senza applicarli.
//
// Tutti i plugin (AGP compreso) sono dichiarati QUI, una volta, e i moduli li
// applicano senza versione. Lezione di apps/care-android: KGP fa reflection
// sulle classi di AGP, e se AGP fosse caricato solo nel classloader di un
// sottoprogetto la build morirebbe in configurazione
// («Could not generate a decorated class for type KotlinAndroidTarget»).
plugins {
    alias(libs.plugins.android.application) apply false
    alias(libs.plugins.android.library) apply false
    alias(libs.plugins.kotlin.multiplatform) apply false
    alias(libs.plugins.kotlin.android) apply false
    alias(libs.plugins.kotlin.serialization) apply false
    alias(libs.plugins.compose.compiler) apply false
}
