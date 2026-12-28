[Index](README.md)

# ERI Files: network scanners and printers (research, design, slices)

**Status:** design and build plan. Slice status is in "Slices" at the end. Nothing here has been tried on a physical scanner or printer
(none was available to the agent); every claim about a device is from the protocol documents or from the tests against invented devices.

The camera document scanner (`eri-files-scanner.md`) stays as it is. This adds two things next to it: **acquire from a network scanner
straight into ERI Files**, and **print a file from ERI Files**, with scanners and printers **saved in the app**.

## What a phone can really talk to

| Standard | What it is | Phone can use it? | Our use |
|---|---|---|---|
| **eSCL** ("AirScan", the Mopria scan standard) | HTTP + XML, documents under `/eSCL/...`, discovered by mDNS `_uscan._tcp` (http) and `_uscans._tcp` (https) | **Yes**, on Android and iOS, from plain code | **The scanner protocol.** Capabilities, job create, page fetch, status, cancel, delete |
| **IPP / IPP Everywhere** (AirPrint, Mopria print) | HTTP + a binary attribute encoding (RFC 8010/8011), mDNS `_ipp._tcp` / `_ipps._tcp` (and `_printer._tcp` for legacy LPD) | **Yes** | Status and capabilities (Get-Printer-Attributes) and **direct print** (Print-Job) of PDF/JPEG, when the printer says it accepts that format |
| System print frameworks | Android `PrintManager` + print services (the system "Default Print Service" speaks IPP; vendor plug-ins add more), iOS `UIPrintInteractionController` (AirPrint) | **Yes**, and it is what people expect | **Primary print path**: hand the PDF to the system dialog. It picks the printer, paper, copies and duplex itself, and works with printers we cannot talk to ourselves |
| **WSD** (WS-Scan, WS-Discovery) | SOAP over HTTP, discovery by multicast UDP 3702 | Technically yes, in practice a large amount of SOAP/MTOM work for old Windows-centric devices; nearly every WSD scanner made after about 2015 also speaks eSCL | **Not built.** Listed as a limit; a device that only offers WSD is reported as "not supported" |
| **SANE** (`saned`, net backend, TCP 6566) | The Linux scanner stack | **Not from a phone**: no SANE on Android/iOS, and `saned` is meant for trusted hosts | **Desktop/server route** below |
| **TWAIN / ICA / WIA / vendor drivers** | Driver-based, USB or vendor LAN | **Not from a phone** (needs a native driver and often USB) | Desktop only (ICA on macOS is the system's own); not planned |
| Raw port 9100 / LPD | Raw print streams | Possible but needs per-model page-description languages | **Not built** (IPP covers the same printers) |

Why eSCL and IPP are the whole answer for phones: both are plain HTTP, both are in the common Mopria/AirPrint certification, and any
printer or MFP bought in recent years that advertises scanning on a phone advertises one of them. A device that shows up only under a
vendor name in mDNS, or only as WSD or SANE, is outside what this feature can reach, and the app says so instead of guessing.

### SANE, TWAIN and the desktop or server route (not built here)

A phone cannot reach a SANE scanner. If someone owns a scanner that has no network protocol (USB-only, or driver-only), the route is a
**host that has the driver and re-exposes the device on the LAN**:

- **Server or any Linux box**: run an eSCL bridge in front of SANE (a small daemon that advertises `_uscan._tcp` and translates the eSCL
  calls to `scanimage`/libsane). To the phone it is then an ordinary eSCL scanner, so **this feature needs no change** to use it.
- **The Mac desktop app** (`apps/eri-desktop-files`): macOS has ICA (Image Capture) for USB and network scanners. A later slice could let
  the desktop app act as that bridge, with a local helper process, and offer the same eSCL endpoint on the LAN, or scan itself and drop
  the PDF into the synced folder. This is only an idea here: no code, no promise on timing.

## Discovery

- **mDNS / DNS-SD** is the normal way: browse `_uscan._tcp`, `_uscans._tcp`, `_ipp._tcp`, `_ipps._tcp`. The TXT record carries what we need
  without asking the device: `rs` (the resource root, usually `eSCL`), `ty` (a friendly make and model), `note` (location), `UUID`,
  `pdl` (document formats, for printers), `cs` (colour modes), `is` (input sources), `duplex`. The result is the **same device class**
  as a saved one: host, port, TLS flag, root path, name and the capability hints.
- **Manual add by address** when mDNS does not cross the network (a different subnet or VLAN, Tailscale, a guest Wi-Fi, a router that
  filters multicast): the person types a host or IP (and optionally a port); the app probes `GET /eSCL/ScannerCapabilities` and
  `Get-Printer-Attributes` on the usual ports (80 and 443, 631 for IPP) and shows what answered. Nothing is saved before the probe works
  and the person confirms.
- Saved devices are matched by UUID when there is one, otherwise by host and port, so a device whose address changes (DHCP) is updated
  when it is found again, not duplicated. A saved device is also tried directly (without mDNS) when it is chosen.

### Platform requirements

| | Android | iOS |
|---|---|---|
| Browse | `NsdManager.discoverServices` + `resolveService` (`registerServiceInfoCallback` on API 34+). One resolve at a time on older versions | `NWBrowser` (Network framework) with `NWBrowser.Descriptor.bonjourWithTXTRecord`, or `NetServiceBrowser`; resolving to an address through a short `NWConnection` |
| Multicast | Some devices drop multicast packets to save power; `NsdManager` uses the platform daemon, so a `WifiManager.MulticastLock` is **not** needed for it (it is only for code that opens its own multicast socket, which we do not) | none |
| Permissions | `INTERNET`, `ACCESS_NETWORK_STATE`; from Android 13 the platform may require `NEARBY_WIFI_DEVICES` for Wi-Fi based discovery of nearby devices. mDNS through `NsdManager` does **not** need it today; if a platform build starts to, it is requested at the moment the Devices screen opens, with `usesPermissionFlags="neverForLocation"` | **Local network** permission (`NSLocalNetworkUsageDescription`, the system prompt on first use) and the services declared in `NSBonjourServices`: `_uscan._tcp`, `_uscans._tcp`, `_ipp._tcp`, `_ipps._tcp` |
| Cleartext http to the LAN | Blocked by default since API 28. `android:usesCleartextTraffic="true"` is needed for `http://192.168...`; the Android network security config cannot express "private ranges only", so **the client itself refuses non-LAN hosts** (see Security) | `NSAllowsLocalNetworking` under App Transport Security allows http to local addresses and `.local` names, and nothing else |

## Security

- **LAN only.** The clients refuse any host that is not a LAN address: RFC 1918 (`10/8`, `172.16/12`, `192.168/16`), link-local
  (`169.254/16`, `fe80::/10`), unique-local IPv6 (`fc00::/7`), loopback (tests), the Tailscale/CGNAT range (`100.64/10`), the documentation range `192.0.2.0/24` (never routed; it lets tests and examples use invented
  addresses) and names ending in `.local`. The check is inside the client, not only in the UI, and it is tested. A scanner is never reached through the internet
  and a scan is **never** sent anywhere except to ERI Files by the normal upload path afterwards.
- **No trust-all TLS.** For `_uscans` / `_ipps` devices the system trust store applies; a printer with a self-signed certificate (most
  have one) then fails with a plain "certificate not trusted" message. **Decision for v1:** plain http is allowed on the LAN (that is how
  nearly every device is used and it is what the standards expect), https is used when the device offers it, and **no switch to
  skip certificate checks exists**. A later slice may add trust-on-first-use pinning of the device's certificate fingerprint (shown to
  the person, stored with the saved device, compared at every connection); that needs a per-platform HTTP engine setting and is not
  built yet.
- **No credentials.** v1 supports devices without a password (the default for eSCL/AirScan and IPP on a home network). Devices that
  ask for HTTP authentication report 401 and the app says "needs a password, not supported yet". Nothing secret is stored, so a saved
  device holds only name, address, port, flags and capability hints, kept like the other app preferences (encrypted preferences).
- **No sensitive logging.** Logs and error messages carry the kind of failure and the status code, never a document, a page, an
  address typed by the person, or any header.
- **Redirects and sizes.** The clients do not follow redirects off the device's own host, and cap the size of any XML answer and of a
  scanned page, so a hostile or broken device cannot make the app run out of memory.

## eSCL (scanner), what we implement

Base URL: `http(s)://host:port/<rs>/` with `rs` from TXT (default `eSCL`).

| Step | Request | Notes |
|---|---|---|
| Capabilities | `GET ScannerCapabilities` | XML (`scan:ScannerCapabilities`): make and model, UUID, for each source (`Platen`, `Feeder`, and duplex under the feeder) the supported colour modes (`BlackAndWhite1`, `Grayscale8`, `RGB24`), resolutions (discrete or range), document formats, max and min width and height (in 1/300 inch), max feeder capacity |
| Status | `GET ScannerStatus` | `Idle`, `Processing`, `Testing`, `Stopped`, `Down`; adf state `ScannerAdfLoaded`, `ScannerAdfEmpty`, `ScannerAdfJam`, `ScannerAdfDoorOpen`, `ScannerAdfMultipickDetected`, `ScannerAdfHatchOpen`; the running jobs and their reasons |
| Create job | `POST ScanJobs` with `scan:ScanSettings` XML | `201 Created` and a `Location` header with the job URL. `503` = busy, `409` = conflicting settings or a job exists, `400/415` = settings refused |
| Fetch a page | `GET <job>/NextDocument` | A page (JPEG or PDF) per call; the response body is the image. **`404` when there are no more pages**, `503` while the device is still scanning (wait and retry) |
| Cancel / clean up | `DELETE <job>` | Always at the end and on cancel, also after errors, so the device does not stay busy |

Settings we send: `Version`, `InputSource` (`Platen` or `Feeder`), `ColorMode`, `XResolution`/`YResolution`, `DocumentFormat`
`image/jpeg`, the area as `ScanRegions` (A4 / Letter / the platen maximum), and, when the capabilities list a duplex source,
`Duplex` true for two-sided. We ask for JPEG because the pages are then assembled into **one multi-page PDF** by the existing
dependency-free writer (`ScanPdf`, the same one the camera scanner uses); no platform PDF API is needed, so it behaves identically
on Android and iOS. The page size comes from the JPEG header; no image decoding happens in the shared code.

Errors are mapped, from the status endpoint, the HTTP code or the job reasons, to a small set shown in plain Italian and English:
busy, paper jam, feeder empty, cover open, device stopped, not reachable, timeout, "not supported by this device", and "stopped by the
device". A job that fails halfway keeps the pages already received and offers them.

What is **not** in v1: `ScanRegions` chosen by the person (only paper-size presets), blank page removal, `Intent` presets,
`ScanImageInfo` and the eSCL push notifications (`Subscribe`), and the scanner buttons (scan from the device panel).

## IPP (printer), what we implement

IPP is `POST` of an `application/ipp` body to the printer's `/ipp/print` (the path is in the TXT `rp`) with an operation id, then the
attribute groups (RFC 8010: tag byte, name length, name, value length, value; groups ended by tag `0x03`).

- **Get-Printer-Attributes** (`0x000B`): the name, state (`idle` / `processing` / `stopped`), `printer-state-reasons` (paper jam,
  out of paper, toner low), `document-format-supported` (does it take `application/pdf`, `image/jpeg`, `image/urf`, `image/pwg-raster`),
  `sides-supported`, `media-supported`, `copies-supported`, `print-color-mode-supported`.
- **Print-Job** (`0x0002`): operation attributes `printer-uri`, `requesting-user-name` (a fixed neutral name, not the person's),
  `document-format`, `job-name`; job attributes copies, sides (`one-sided`, `two-sided-long-edge`), `print-color-mode`; then the document bytes.
  **Only sent when the printer lists the format**; with PDF-only support the saved file is sent as is; otherwise the person is sent to
  the system print dialog. Raster formats (URF, PWG) are not produced by us.

**Print from the app, the order:**

1. **System print dialog** (`PrintManager` / `UIPrintInteractionController`): the default, what "Print" means anywhere else on the phone.
   Uses the system's own printer list and settings (not the saved list).
2. **"Print to a saved printer"** (our IPP): one tap for a printer in the Devices list when it supports PDF; shows the job id and the
   printer's answer. The status of the job is read once (`Get-Job-Attributes`), not polled.

## What the app shows

- **Add menu** (the "+" button, both menus): **Scan from a scanner** next to **Scan a document** (the camera). Choose a scanner (or add one),
  then a small preview card of the settings (source, paper size, resolution, colour/grey/black-and-white, two-sided when offered), then
  the scan; pages appear as they arrive and can be removed or reordered; "Add pages" scans again onto the same list;
  **Finish** names the PDF and hands it to the same upload path as every other file, so the space and folder chosen there apply
  (the Da sistemare space is the default for people who have it; the last used one comes first).
- **Print**: an action on a file (PDF and images), "Print...", system dialog; "Print to <saved printer>" when one is saved and can.
- **Devices** (from the profile menu and the pickers): the saved scanners and printers, rename, forget, "Check now" (tries to reach
  it), add by address, and the ones found now on the network (tap to save).
- **Errors in plain language**, English and Italian ("The scanner is busy, try again in a moment", "Paper jam in the feeder",
  "The scanner cannot be reached: are you on the same network?").

## Slices

| # | PR | Content | State |
|---|---|---|---|
| 1 | docs | this document | done |
| 2 | `:core:devices` | KMP module: model, saved devices (encrypted store), LAN guard, XML reader, eSCL client, IPP codec and client, JPEG header reader, discovery interface; Android `NsdManager` and iOS Bonjour implementations; unit tests with invented devices, a mock engine, and a fake scanner and printer on a real local socket | built, tests in CI |
| 3 | UI | Scan-from-a-scanner flow and Print dialog (shared Compose), Scanners and printers screen, both Add menus, Android print (`PrintManager`), iOS print (`UIPrintInteractionController`), `Info.plist` Bonjour keys, strings en + it | built, compiles; see "Not verified" |

## What is built

- **Module `:core:devices`** (`apps/brain-android/core/devices`), commonMain except where noted:
  `Devices.kt` (device model, `LanGuard`, `DeviceError`, `SavedDevices` as one JSON list under one `SecretStorage` key), `Xml.kt` (a small
  reader: no DOCTYPE, depth and size caps, namespaces dropped), `Escl.kt` (capabilities, status, `ScanSettings` XML, job create, page loop with
  503 wait and 404 end, job delete in a `finally`), `Ipp.kt` (RFC 8010 codec, Get-Printer-Attributes, Print-Job), `Jpeg.kt`, `Discovery.kt`
  (TXT to device, merge, `DeviceProbe` for add-by-address), `Http.kt` (no redirects, timeouts, LAN guard and size caps on every call;
  `platformDeviceHttpClient()` is OkHttp on Android and Darwin on iOS), `AndroidDiscovery.kt` (`NsdManager`), `IosDiscovery.kt` (`NSNetServiceBrowser`).
- **Screens** in `:core:filesui`: `NetScanUi.kt` (choose scanner, settings from the scanner's own capabilities, pages with preview and
  remove, finish: name, one PDF with the existing `ScanPdf` writer, then the normal upload queue and space picker), `NetDevicesUi.kt` (saved,
  found, add by address, rename, forget, check), `NetPrintUi.kt` (system dialog or a saved printer).
- **Entry points:** both Add menus ("Scan from a scanner"), the preview top bar (Print), Settings ("Scanners and printers").

## Known caveats

- ERI Files (Android) now has `usesCleartextTraffic="true"`: Android cannot restrict cleartext to private ranges. The device clients refuse
  non-LAN hosts themselves. The app's other HTTP client (the Files server and brain-assist, which carry the tokens) is built with
  `brainHttpClient(lanOnlyCleartext = true)`: a Ktor `SendingRequest` hook refuses plain `http://`/`ws://` to any host that
  `ServerUrlPolicy.isPrivateHost` does not call LAN or VPN, on every hop of a redirect too, before a byte is sent (`CleartextRefused`, whose
  message starts with `CLEARTEXT` so the screens still say "this server needs https"). Verified by `LanOnlyCleartextTest` (JVM, mock engine);
  not verified on a phone.
- TLS to scanners (`_uscans`) and printers (`_ipps`) uses the system trust store only; a self-signed device certificate fails with a plain
  message. Trust-on-first-use pinning is not built.
- Only square resolutions, JPEG pages, no password-protected devices, no WSD, no scanner-panel buttons, no blank-page removal.
- iOS shares the Compose screens; Bonjour discovery and the print dialog are written to the platform documentation and are compiled as
  klibs only, never run.

## Not verified (to read before trusting any of it)

- No physical scanner or printer. The eSCL and IPP code is written to the published protocol descriptions and run against fakes written by
  the same author; real devices differ in small ways (a missing `Location` header, `NextDocument` before the page is ready, odd
  capability XML, a printer that answers `server-error-busy`). The first real test will find some of them.
- Discovery on a real network, the Android `NsdManager` quirks, and the iOS local-network permission flow are written to the platform
  documentation only.
