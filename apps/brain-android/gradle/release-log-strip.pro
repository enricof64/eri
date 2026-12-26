# Release builds drop verbose, debug and info logging (intent data, URLs and exception texts must not reach logcat or bug reports).
# Warnings and errors stay. Shared by every app through the convention plugin.
-assumenosideeffects class android.util.Log {
    public static int v(...);
    public static int d(...);
    public static int i(...);
}
