// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class XmlAndGuardTest {
    @Test fun readsElementsAttributesEntitiesAndDropsPrefixes() {
        val n = Xml.parse("<?xml version='1.0'?><a:r xmlns:a='u' k=\"v&amp;w\"><!-- c --><a:x>1 &lt; 2</a:x><b><![CDATA[<raw>]]></b><e/></a:r>")
        assertEquals("r", n.name); assertEquals("v&w", n.attrs["k"])
        assertEquals("1 < 2", n.textAt("x")); assertEquals("<raw>", n.child("b")?.text); assertNotNull(n.child("e"))
    }

    @Test fun refusesDoctypeBrokenAndTooDeepInput() {
        assertFailsWith<XmlException> { Xml.parse("<!DOCTYPE x [<!ENTITY a 'b'>]><x>&a;</x>") }
        assertFailsWith<XmlException> { Xml.parse("<a><b></a>") }
        assertFailsWith<XmlException> { Xml.parse("<a>") }
        assertFailsWith<XmlException> { Xml.parse("<a/><b/>") }
        assertFailsWith<XmlException> { Xml.parse("<a>".repeat(60) + "</a>".repeat(60)) }
        assertFailsWith<XmlException> { Xml.parse("<a>" + "x".repeat(Xml.MAX_CHARS) + "</a>") }
    }

    @Test fun lanGuardAcceptsLocalAndRefusesTheInternet() {
        for (h in listOf("10.1.2.3", "172.16.0.9", "172.31.255.1", "192.168.1.20", "169.254.3.4", "100.100.1.1", "127.0.0.1", "192.0.2.77", "nova.local", "[fe80::1]", "fd12::5", "::1", "::ffff:192.168.1.5", "fe80::1%wlan0"))
            assertTrue(LanGuard.isLan(h), h)
        for (h in listOf("8.8.8.8", "172.32.0.1", "172.15.0.1", "100.63.0.1", "100.128.0.1", "192.169.1.1", "192.0.3.1", "198.51.100.4", "203.0.113.5", "example.org", "printer", "2001:db8::1", "::ffff:8.8.8.8", "", "999.1.1.1", "10.1.2"))
            assertFalse(LanGuard.isLan(h), h)
    }

    @Test fun clientsRefuseNonLanHosts() {
        val d = Fixtures.scanner.copy(host = "203.0.113.5")
        assertFailsWith<DeviceError.NotLan> { EsclClient(deviceHttpClient(io.ktor.client.engine.mock.MockEngine { error("never") }), d) }
    }

    @Test fun savedDevicesDeduplicateRenameAndForget() {
        val store = InMemorySecretStorage()
        val s = SavedDevices(store)
        s.save(Fixtures.scanner); s.save(Fixtures.printer)
        assertEquals(2, s.all().size); assertEquals(1, s.of(DeviceKind.PRINTER).size)
        assertTrue(s.rename("d-a1", " Office scanner "))
        // the same device found again at a new address (DHCP): updated, not duplicated, the person's name kept
        s.save(Fixtures.scanner.copy(id = "other", host = "192.0.2.77"))
        assertEquals(2, s.all().size)
        val a = s.all().first { it.kind == DeviceKind.SCANNER }
        assertEquals("Office scanner", a.name); assertEquals("192.0.2.77", a.host); assertEquals("d-a1", a.id)
        assertFalse(s.rename("d-a1", "  "))
        s.forget("d-a1"); s.forget("d-b2")
        assertTrue(s.all().isEmpty()); assertNull(store.get("eri.devices.saved"))
    }

    @Test fun savedDevicesSurviveAGarbledStore() {
        val store = InMemorySecretStorage(); store.put("eri.devices.saved", "{not json")
        assertTrue(SavedDevices(store).all().isEmpty())
    }

    @Test fun urlsAreBuiltWithBracketsForIpv6() {
        assertEquals("http://192.0.2.50:80/eSCL/", Fixtures.scanner.baseUrl)
        assertEquals("ipp://192.0.2.60:631/ipp/print", Fixtures.printer.ippUri)
        assertEquals("https://[fd00::9]:443/eSCL/", Fixtures.scanner.copy(host = "fd00::9", port = 443, tls = true).baseUrl)
    }
}
