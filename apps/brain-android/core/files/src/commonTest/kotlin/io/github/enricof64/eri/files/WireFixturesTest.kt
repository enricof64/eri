// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Shapes copied from the server's handlers (`api.rs`, `browse.rs`, `share.rs`), with invented values. */
class WireFixturesTest {
    private fun <T> dec(s: kotlinx.serialization.KSerializer<T>, json: String) = FilesJson.decodeFromString(s, json)

    @Test fun spaces() {
        val r = dec(SpacesResponse.serializer(), """{"spaces":[{"name":"alice","kind":"personal","scope":"alice","writable":true,"manage":true,
            "role":"owner","quota_bytes":10000000,"used_bytes":1200,"versions_bytes":0,"epoch":1,"head":42,"root":"0190c0de-0000-7000-8000-000000000001"},
            {"name":"family","kind":"family","scope":"family","writable":false,"manage":false,"role":"read","quota_bytes":null,"used_bytes":0,"versions_bytes":0,"epoch":2,"head":0,"root":null}]}""")
        assertEquals(SpaceRole.OWNER, r.spaces[0].spaceRole)
        assertEquals(10_000_000L, r.spaces[0].quotaBytes)
        assertNull(r.spaces[1].quotaBytes)
        assertEquals(SpaceRole.READ, FilesGate.roleOf(r.spaces[1]))
    }

    @Test fun treePage() {
        val p = dec(FolderPage.serializer(), """{"parent":"0190c0de-0000-7000-8000-000000000001","etag":"d17","next":"report.pdf","items":[
            {"id":"0190c0de-0000-7000-8000-000000000002","name":"Taxes","is_dir":true,"size":0,"mtime":1800000000,"content_rev":1,"place_rev":1,"etag":"d9","hash":null,
             "parent":"0190c0de-0000-7000-8000-000000000001","index_policy":"index","dir_rev":9},
            {"id":"0190c0de-0000-7000-8000-000000000003","name":"a.txt","is_dir":false,"size":5,"mtime":1800000001,"content_rev":3,"place_rev":2,"etag":"3-00aa11bb22cc33dd","hash":"00aa11bb22cc33dd44ee55ff66778899",
             "parent":"0190c0de-0000-7000-8000-000000000001","index_policy":"nobrain","dir_rev":null}]}""")
        assertEquals("report.pdf", p.next)
        assertTrue(p.items[0].isDir && p.items[0].dirRev == 9L)
        assertEquals("nobrain", p.items[1].indexPolicy)
        assertNull(p.items[1].path, "a tree page has no paths: the browser carries them")
    }

    @Test fun itemGetWithDocAndLock() {
        val i = dec(FileItem.serializer(), """{"id":"0190c0de-0000-7000-8000-000000000003","name":"invoice.pdf","is_dir":false,"size":10,"mtime":1,"content_rev":1,"place_rev":1,
            "etag":"1-aa","hash":"aa","parent":"p","index_policy":"index","dir_rev":null,"path":"Taxes/invoice.pdf",
            "doc":{"doc_type":"invoice","correspondent":"Acme Garage","title":null,"doc_date":"2026-05-02","lang":"en","amount":"120.50","currency":"EUR","status":"done","confidence":0.91,"duplicate_of":null,"summary":"s","source":"rules",
                   "tags":["car"],"deadlines":[{"id":1,"due":"2026-06-01","kind":"payment","description":"pay","done":false}]},
            "versions":2,"locked_by":{"owner":"bob","expires":1800003600}}""")
        assertEquals("Taxes/invoice.pdf", i.path)
        assertEquals("invoice", i.doc?.docType)
        assertEquals(1, i.doc?.deadlines?.size)
        assertEquals("bob", i.lockedBy?.owner)
        assertEquals(2, i.versions)
    }

    @Test fun searchHitCarriesPathAndSpace() {
        val r = dec(SearchResponse.serializer(), """{"items":[{"id":"x","name":"menu.txt","is_dir":false,"size":1,"mtime":1,"content_rev":1,"place_rev":1,"etag":"1-a","hash":"a","parent":"p","index_policy":"index","dir_rev":null,"path":"Notes/menu.txt","space":"alice"}],"limit":50}""")
        assertEquals("alice", r.items[0].space)
    }

    @Test fun changesPage() {
        val c = dec(ChangesPage.serializer(), """{"epoch":3,"cursor":"3.12","head":15,"more":true,"changes":[
            {"seq":11,"op":"create","id":"x","is_dir":false,"parent":"p","name":"n.txt","content_rev":1,"place_rev":1,"size":3,"hash":"ab","ts":1800000000,"actor":"api"},
            {"seq":12,"op":"delete","id":"y","is_dir":true,"parent":null,"name":"old","content_rev":1,"place_rev":1,"size":0,"hash":null,"ts":1800000001,"actor":"api"}]}""")
        assertTrue(c.more)
        assertEquals("3.12", c.cursor)
        assertNull(c.changes[1].hash)
    }

    @Test fun opsResultsOkAndFailed() {
        val r = dec(OpsResponse.serializer(), """{"results":[
            {"ok":true,"item":{"id":"x","name":"New","is_dir":true,"size":0,"mtime":1,"content_rev":1,"place_rev":1,"etag":"d1","hash":null,"parent":"p","index_policy":"index","dir_rev":1}},
            {"ok":false,"status":409,"error":{"code":"name_exists","message":"a name with the same key exists in the folder","current":null}},
            {"ok":false,"status":412,"error":{"code":"stale_revision","message":"m","current":{"id":"z","name":"a.txt","is_dir":false,"size":1,"mtime":1,"content_rev":5,"place_rev":1,"etag":"5-b","hash":"b","parent":"p","index_policy":"index","dir_rev":null}}}]}""")
        assertTrue(r.results[0].ok)
        assertEquals("name_exists", r.results[1].error?.code)
        assertEquals(5L, FilesJson.decodeFromJsonElement(FileItem.serializer(), r.results[2].error?.current!!).contentRev)
    }

    @Test fun opLookupApplied() {
        val r = dec(OpRecord.serializer(), """{"op_id":"0190c0de-0000-4000-8000-0000000000aa","kind":"upload","item":"0190c0de-0000-7000-8000-000000000003","content_rev":2,"place_rev":1,"hash":"ab","deleted":false,"ts":1800000000}""")
        assertEquals("upload", r.kind)
    }

    @Test fun versionsTrashMembers() {
        assertEquals(2, dec(VersionsResponse.serializer(), """{"versions":[{"id":1,"rev":1,"size":3,"ts":1},{"id":2,"rev":2,"size":4,"ts":2}]}""").versions.size)
        assertEquals("Notes/old.md", dec(TrashResponse.serializer(), """{"trash":[{"id":7,"path":"Notes/old.md","size":9,"is_dir":false,"ts":5}]}""").trash[0].path)
        val m = dec(MembersResponse.serializer(), """{"owner":"alice","members":[{"member":"bob","role":"read","granted_by":"alice","ts":3}]}""")
        assertEquals("bob", m.members[0].member)
    }

    @Test fun uploadHandleAndUnknownFieldsAreIgnored() {
        assertEquals(0L, dec(UploadHandle.serializer(), """{"id":"u1","offset":0,"future_field":1}""").offset)
    }
}
