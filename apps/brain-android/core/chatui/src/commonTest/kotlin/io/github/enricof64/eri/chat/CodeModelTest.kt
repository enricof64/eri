// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeApprovalUi
import io.github.enricof64.eri.chat.code.CodeApprovals
import io.github.enricof64.eri.chat.code.CodeLive
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.chat.code.CodeText
import io.github.enricof64.eri.chat.code.DiffKind
import io.github.enricof64.eri.chat.code.DiffParser
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only.
private fun ev(json: String): JsonObject = BrainJson.parseToJsonElement(json).jsonObject

class CodeReducerTest {
    private val run = listOf(
        """{"seq":1,"type":"created","mode":"worktree","branch":"eri/code/demo"}""",
        """{"seq":2,"type":"user_message","text":"Add a slugify helper","delivery":"prompt"}""",
        """{"seq":3,"type":"status","status":"running"}""",
        """{"seq":4,"type":"text_delta","delta":"Looking "}""",
        """{"seq":5,"type":"text_delta","delta":"around."}""",
        """{"seq":6,"type":"step","step":{"id":"t5","kind":"text","text":"Looking around."}}""",
        """{"seq":7,"type":"step","step":{"id":"c1","kind":"tool","name":"bash","args":"pytest -q","status":"running"}}""",
        """{"seq":8,"type":"terminal","tool_call_id":"c1","text":"..F"}""",
        """{"seq":9,"type":"step","step":{"id":"c1","kind":"tool","name":"bash","args":"pytest -q","status":"error","ms":900,"error":"1 failed"}}""",
        """{"seq":10,"type":"terminal","tool_call_id":"c1","text":"..F\n1 failed","final":true}""",
        """{"seq":11,"type":"file_changed","path":"src/text.py","added":4,"removed":1,"status":"modified"}""",
        """{"seq":12,"type":"usage","llm_calls":3,"input":1200,"output":300,"cache_read":800}""",
    ).map(::ev)

    @Test fun buildsTheTurnFromTheStream() {
        val s = CodeReducer.applyAll(CodeLive(), run)
        assertEquals(12, s.seq)
        assertEquals("running", s.status)
        val t = s.turns.single()
        assertEquals("Add a slugify helper", t.user)
        // the streamed text was flushed into a text step when the tool started
        assertEquals("", t.text)
        assertEquals(listOf("text", "tool"), t.steps.map { it.kind })
        assertEquals("error", t.steps[1].status)
        assertTrue(s.running)
        val term = s.terminals.single()
        assertEquals("pytest -q", term.command)
        assertTrue(term.final)
        assertEquals("..F\n1 failed", term.text)
        assertEquals(4, s.files["src/text.py"]?.added)
        assertEquals(3, s.usage?.llmCalls)
    }

    @Test fun replayedEventsAreIgnored() {
        val once = CodeReducer.applyAll(CodeLive(), run)
        val twice = CodeReducer.applyAll(once, run.takeLast(4))
        assertEquals(once, twice)
    }

    @Test fun approvalsAndDone() {
        var s = CodeReducer.applyAll(CodeLive(), run)
        s = CodeReducer.apply(s, ev("""{"seq":13,"type":"status","status":"waiting_approval"}"""))
        s = CodeReducer.apply(s, ev("""{"seq":14,"type":"approval_pending","request_id":"r1","reason":"package install","tool":"bash","args":"pip install rich"}"""))
        assertEquals("r1", s.pending.single().requestId)
        assertEquals("waiting_approval", s.status)
        s = CodeReducer.apply(s, ev("""{"seq":15,"type":"approval_resolved","request_id":"r1","approved":false,"reason":"denied on the phone"}"""))
        assertTrue(s.pending.isEmpty())
        assertEquals(false, s.resolved["r1"])
        s = CodeReducer.apply(s, ev("""{"seq":16,"type":"step","step":{"id":"loop-bash","kind":"loop_detected","tool":"bash","count":3}}"""))
        s = CodeReducer.apply(s, ev("""{"seq":17,"type":"done","status":"loop","text":"I stopped.","files":[{"path":"src/text.py","added":5,"removed":1,"status":"modified"},{"path":"tests/test_text.py","added":9,"removed":0,"status":"added"}]}"""))
        s = CodeReducer.apply(s, ev("""{"seq":18,"type":"status","status":"idle"}"""))
        val t = s.turns.single()
        assertEquals("loop", t.outcome)
        assertEquals("I stopped.", t.text)
        assertEquals("loop_detected", t.steps.last().kind)
        assertEquals(setOf("src/text.py", "tests/test_text.py"), s.files.keys)
        assertEquals("idle", s.status)
        assertFalse(s.running)
    }

    @Test fun followUpStartsANewTurnAndCheckAndFinish() {
        var s = CodeReducer.applyAll(CodeLive(), run)
        s = CodeReducer.apply(s, ev("""{"seq":13,"type":"user_message","text":"also handle accents","delivery":"follow_up"}"""))
        assertEquals(CodeReducer.CONTINUED, s.turns[0].outcome)
        assertNull(s.turns[1].outcome)
        s = CodeReducer.apply(s, ev("""{"seq":14,"type":"done","status":"ok","text":"Done.","files":[]}"""))
        s = CodeReducer.apply(s, ev("""{"seq":15,"type":"check","ok":true,"rc":0,"output":"5 passed"}"""))
        assertEquals(true, s.check?.ok)
        s = CodeReducer.apply(s, ev("""{"seq":16,"type":"finished","action":"keep","branch":"eri/code/demo","commit":"abc123"}"""))
        assertEquals("finished", s.status)
        assertEquals("abc123", s.finished?.commit)
    }
}

class DiffParserTest {
    private val diff = """
diff --git a/src/text.py b/src/text.py
index 1111111..2222222 100644
--- a/src/text.py
+++ b/src/text.py
@@ -1,3 +1,4 @@
 import re
-def slug(s):
+def slugify(s):
+    s = s.lower()
     return s
diff --git a/tests/test_text.py b/tests/test_text.py
new file mode 100644
index 0000000..3333333
--- /dev/null
+++ b/tests/test_text.py
@@ -0,0 +1,2 @@
+def test_slugify():
+    assert True
diff --git a/old.txt b/old.txt
deleted file mode 100644
--- a/old.txt
+++ /dev/null
@@ -1 +0,0 @@
-bye
\ No newline at end of file
diff --git a/logo.png b/logo.png
Binary files a/logo.png and b/logo.png differ
""".trimIndent()

    @Test fun filesStatusesAndCounts() {
        val files = DiffParser.parse(diff)
        assertEquals(listOf("src/text.py", "tests/test_text.py", "old.txt", "logo.png"), files.map { it.path })
        assertEquals(listOf("modified", "added", "deleted", "modified"), files.map { it.status })
        assertEquals(2 to 1, files[0].added to files[0].removed)
        assertEquals(2 to 0, files[1].added to files[1].removed)
        assertEquals(0 to 1, files[2].added to files[2].removed)
        assertTrue(files[3].binary)
    }

    @Test fun lineNumbersFollowTheHunk() {
        val f = DiffParser.parse(diff)[0]
        assertEquals(DiffKind.HUNK, f.lines[0].kind)
        val ctx = f.lines[1]
        assertEquals(DiffKind.CONTEXT, ctx.kind)
        assertEquals(1, ctx.oldNo); assertEquals(1, ctx.newNo)
        val del = f.lines[2]
        assertEquals(DiffKind.DEL, del.kind); assertEquals(2, del.oldNo); assertEquals("def slug(s):", del.text)
        val add = f.lines[3]
        assertEquals(DiffKind.ADD, add.kind); assertEquals(2, add.newNo)
        assertEquals(4, f.lines.last().newNo)
        // a deleted file's "\ No newline" note stays a meta line
        assertEquals(DiffKind.META, DiffParser.parse(diff)[2].lines.last().kind)
    }

    @Test fun hugeFileIsCut() {
        val big = "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -0,0 +1,5000 @@\n" + (1..5000).joinToString("\n") { "+l$it" }
        val f = DiffParser.parse(big).single()
        assertEquals(5000, f.added)
        assertEquals(DiffParser.MAX_LINES_PER_FILE, f.lines.size)
        assertEquals(5001 - DiffParser.MAX_LINES_PER_FILE, f.hidden)
    }

    @Test fun emptyDiff() = assertTrue(DiffParser.parse("").isEmpty())
}

class CodeApprovalsTest {
    private val now = 1_000_000L

    @Test fun states() {
        assertEquals(CodeApprovalUi.Preparing, CodeApprovals.state(null, null, false, now))
        // the token cannot read the request (403): another phone answers
        assertIs<CodeApprovalUi.WaitingPhone>(CodeApprovals.state("a1", null, true, now))
        val pending = ApprovalRequest(id = "a1", status = "pending", expires = 2_000.0, nonce = "n".repeat(32), text = "Code: bash")
        val can = CodeApprovals.state("a1", pending, false, now)
        assertIs<CodeApprovalUi.CanDecide>(can)
        assertEquals("n".repeat(32), can.nonce)
        assertIs<CodeApprovalUi.WaitingPhone>(CodeApprovals.state("a1", pending.copy(nonce = null), false, now))
        assertEquals(CodeApprovalUi.Decided("approved"), CodeApprovals.state("a1", pending.copy(status = "approved"), false, now))
        assertEquals(CodeApprovalUi.Decided("expired"), CodeApprovals.state("a1", pending.copy(expires = 500.0), false, now))
    }

    @Test fun slugs() {
        assertEquals("my-new-tool", CodeText.slug("  My New Tool! "))
        assertTrue(CodeText.validSlug("demo-2"))
        assertFalse(CodeText.validSlug("-demo"))
        assertFalse(CodeText.validSlug(""))
    }
}
