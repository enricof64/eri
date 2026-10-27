# R8 rules for the ERI Task release build (debug builds skip R8).
# Optional references from libraries to classes that are not in the APK.
-dontwarn org.slf4j.**
-dontwarn javax.annotation.**

# Jetpack Glance creates ActionCallback classes BY REFLECTION from their name
# (actionRunCallback<T>): nothing calls the constructor directly, so R8 dropped it
# and every widget button run as a callback silently did nothing in release builds
# (news widget: section chips, Aggiorna, Leggi). Keep the no-arg constructor.
-keep class * implements androidx.glance.appwidget.action.ActionCallback { <init>(); }
