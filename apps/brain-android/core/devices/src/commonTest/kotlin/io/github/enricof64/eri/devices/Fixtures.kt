// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

/** Invented devices only: "Nova Scan 500" and "Luna Jet 20" on documentation addresses (192.0.2.x). */
object Fixtures {
    const val CAPS = """<?xml version="1.0" encoding="UTF-8"?>
<scan:ScannerCapabilities xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm" xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03">
  <pwg:Version>2.63</pwg:Version>
  <pwg:MakeAndModel>Nova Scan 500</pwg:MakeAndModel>
  <scan:UUID>00000000-0000-4000-8000-0000000000a1</scan:UUID>
  <!-- a comment the reader must skip -->
  <scan:Platen>
    <scan:PlatenInputCaps>
      <scan:MinWidth>16</scan:MinWidth><scan:MaxWidth>2550</scan:MaxWidth>
      <scan:MinHeight>16</scan:MinHeight><scan:MaxHeight>3507</scan:MaxHeight>
      <scan:SettingProfiles><scan:SettingProfile>
        <scan:ColorModes><scan:ColorMode>BlackAndWhite1</scan:ColorMode><scan:ColorMode>Grayscale8</scan:ColorMode><scan:ColorMode>RGB24</scan:ColorMode></scan:ColorModes>
        <scan:DocumentFormats><pwg:DocumentFormat>application/pdf</pwg:DocumentFormat><pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat></scan:DocumentFormats>
        <scan:SupportedResolutions><scan:DiscreteResolutions>
          <scan:DiscreteResolution><scan:XResolution>150</scan:XResolution><scan:YResolution>150</scan:YResolution></scan:DiscreteResolution>
          <scan:DiscreteResolution><scan:XResolution>300</scan:XResolution><scan:YResolution>300</scan:YResolution></scan:DiscreteResolution>
          <scan:DiscreteResolution><scan:XResolution>600</scan:XResolution><scan:YResolution>600</scan:YResolution></scan:DiscreteResolution>
        </scan:DiscreteResolutions></scan:SupportedResolutions>
      </scan:SettingProfile></scan:SettingProfiles>
    </scan:PlatenInputCaps>
  </scan:Platen>
  <scan:Adf>
    <scan:AdfSimplexInputCaps>
      <scan:MaxWidth>2550</scan:MaxWidth><scan:MaxHeight>4200</scan:MaxHeight>
      <scan:SettingProfiles><scan:SettingProfile>
        <scan:ColorModes><scan:ColorMode>Grayscale8</scan:ColorMode><scan:ColorMode>RGB24</scan:ColorMode></scan:ColorModes>
        <scan:DocumentFormats><pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat></scan:DocumentFormats>
        <scan:SupportedResolutions><scan:ResolutionRange>
          <scan:XResolutionRange><scan:Min>100</scan:Min><scan:Max>300</scan:Max></scan:XResolutionRange>
          <scan:YResolutionRange><scan:Min>100</scan:Min><scan:Max>300</scan:Max></scan:YResolutionRange>
        </scan:ResolutionRange></scan:SupportedResolutions>
      </scan:SettingProfile></scan:SettingProfiles>
    </scan:AdfSimplexInputCaps>
    <scan:AdfDuplexInputCaps>
      <scan:MaxWidth>2550</scan:MaxWidth><scan:MaxHeight>4200</scan:MaxHeight>
      <scan:SettingProfiles><scan:SettingProfile>
        <scan:ColorModes><scan:ColorMode>RGB24</scan:ColorMode></scan:ColorModes>
        <scan:DocumentFormats><pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat></scan:DocumentFormats>
      </scan:SettingProfile></scan:SettingProfiles>
    </scan:AdfDuplexInputCaps>
  </scan:Adf>
</scan:ScannerCapabilities>"""

    fun status(state: String = "Idle", adf: String = "ScannerAdfLoaded", reason: String? = null) = """<?xml version="1.0"?>
<scan:ScannerStatus xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm" xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03">
<pwg:Version>2.63</pwg:Version><pwg:State>$state</pwg:State><scan:AdfState>$adf</scan:AdfState>
${if (reason != null) "<scan:Jobs><scan:JobInfo><pwg:JobUri>/eSCL/ScanJobs/1</pwg:JobUri><pwg:JobState>Aborted</pwg:JobState><pwg:JobStateReasons><pwg:JobStateReason>$reason</pwg:JobStateReason></pwg:JobStateReasons></scan:JobInfo></scan:Jobs>" else ""}
</scan:ScannerStatus>"""

    val scanner = NetDevice(id = "d-a1", kind = DeviceKind.SCANNER, name = "Nova Scan 500", host = "192.0.2.50", port = 80,
        uuid = "00000000-0000-4000-8000-0000000000a1", model = "Nova Scan 500")
    val printer = NetDevice(id = "d-b2", kind = DeviceKind.PRINTER, name = "Luna Jet 20", host = "192.0.2.60", port = 631,
        uuid = "00000000-0000-4000-8000-0000000000b2", formats = listOf("application/pdf", "image/jpeg"))

    /** A minimal JPEG header with a frame of [w] x [h]; enough for a size reader and for a fake scanner's page. */
    fun jpeg(w: Int, h: Int, extra: Int = 0): ByteArray {
        val head = byteArrayOf(0xFF.toByte(), 0xD8.toByte(),
            0xFF.toByte(), 0xE0.toByte(), 0, 4, 0x4A, 0x46, // APP0 (length 4: two bytes of payload)
            0xFF.toByte(), 0xC0.toByte(), 0, 11, 8, (h shr 8).toByte(), h.toByte(), (w shr 8).toByte(), w.toByte(), 1, 1, 0x11, 0)
        return head + ByteArray(extra) + byteArrayOf(0xFF.toByte(), 0xD9.toByte())
    }
}
