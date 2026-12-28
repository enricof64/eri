# Emulator lab: smoke tests of the Android apps without a phone

`scripts/dev/emulator-lab.sh` starts a throwaway Android emulator in a container (`tmp-eri-emulator`, `--rm`, KVM,
headless, virtual camera scene) and drives it with `adb`: install the pre-release APKs from the GitHub releases, launch,
screenshot, read the screen texts, look for crashes in the log. No real credentials are involved.

```sh
export ERI_LAB_OUT=<private dir for screenshots>
scripts/dev/emulator-lab.sh up                      # ~2 min to boot, 4 cores / 6 GB at most
scripts/dev/emulator-lab.sh release files-v0.1.6    # gh release download + SHA256SUMS check
scripts/dev/emulator-lab.sh install "$ERI_LAB_SCRATCH"/files-v0.1.6/*.apk
scripts/dev/emulator-lab.sh smoke io.github.enricof64.eri.files   # launch, shot, texts, crash count
scripts/dev/emulator-lab.sh down
```

Rules: one emulator at a time, run it under the shared heavy-job lock and `nice` on the shared server, remove it when
done. Screenshots are private (they can show data): keep `ERI_LAB_OUT` outside the repository.

## Facts learned

* The ERI apps need Android 12 (API 31) or later: the default image is the Android 14 one. On Android 11 the install
  fails with `INSTALL_FAILED_OLDER_SDK`.
* The x86_64 image runs arm64-only apps through a translation layer (slow but works).
* Every app starts with the notification permission dialog, then its sign-in screen. ERI Files also offers
  "Try with demo data": a signed-out run with invented files (no scan or upload menu there).
* **Signing in to a throwaway server needs `https`.** The apps never send plain `http`, even after "Save anyway".
  With `ERI_LAB_NETWORK=<docker network>` the emulator can reach a test server by IP; give it a certificate from a
  throwaway CA and add that CA to the emulator's system store (`adb root`, copy the CA as `<hash>.0` into a copy of
  `/apex/com.android.conscrypt/cacerts`, bind-mount it over the original and into the zygote mount namespaces). The
  ERI Files app also calls `GET /v1/me` on that address, which the files server does not serve: a tiny test proxy
  answers it.
* Permission flows: `revoke <package> android.permission.CAMERA`, then open the screen that needs it and run `crashes`.
  Example: a build that declares CAMERA but starts the system camera app crashes with a `SecurityException` when the
  permission is not granted.
* Chrome in this image rendered nothing in headless mode; for browser-side editor checks use a Playwright container
  on the same Docker network instead.
