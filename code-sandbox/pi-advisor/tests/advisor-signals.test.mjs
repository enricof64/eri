// SPDX-License-Identifier: AGPL-3.0-only
// node --test code-sandbox/pi-advisor/tests/*.test.mjs  (Node >= 22.18 strips types)
import test from "node:test";
import assert from "node:assert/strict";
import {
	detectExecutorCrash, parseOfferAnswer, errorTail, isVerificationCommand, scrubSecrets, summarizeToolResult, buildExecutorSignals,
} from "../src/advisor-signals.ts";

const ev = (toolName, isError, command) => ({ toolName, summary: `${toolName} ${command ?? ""}`.trim(), command, isError, timestamp: 0 });

test("gradle is a verification command", () => {
	assert.ok(isVerificationCommand("./gradlew test"));
	assert.ok(isVerificationCommand("gradlew assembleDebug"));
	assert.ok(!isVerificationCommand("cat gradlew.bat"));
});

test("scrubSecrets masks tokens and key=value secrets", () => {
	const out = scrubSecrets("Authorization: Bearer abcdef123456 and token=hunter2 sk-abcdefgh1234 ok");
	assert.ok(!/abcdef123456|hunter2|sk-abcdefgh1234/.test(out), out);
	assert.ok(out.includes("ok"));
});

test("errorTail keeps the END of the output, bounded", () => {
	const text = Array.from({ length: 40 }, (_, i) => `line ${i}`).join("\n") + "\nAssertionError: boom";
	const t = errorTail(text);
	assert.ok(t.endsWith("AssertionError: boom"));
	assert.ok(t.length <= 240);
});

test("a failed bash keeps errTail, a passing one does not", () => {
	const bad = summarizeToolResult({ toolName: "bash", input: { command: "pytest -x" }, isError: true,
		content: [{ type: "text", text: "FAILED test_a\nCommand exited with code 1" }] });
	assert.equal(bad.isError, true);
	assert.match(bad.errTail, /FAILED test_a/);
	const ok = summarizeToolResult({ toolName: "bash", input: { command: "ls" }, isError: false, content: [{ type: "text", text: "a b" }] });
	assert.equal(ok.errTail, undefined);
});

test("errTail reaches the advisor through recentFailures", () => {
	const bad = summarizeToolResult({ toolName: "bash", input: { command: "pytest" }, isError: true,
		content: [{ type: "text", text: "AssertionError: x\nCommand exited with code 1" }] });
	assert.match(buildExecutorSignals([bad]).recentFailures[0], /AssertionError: x/);
});

test("routine non-zero bash exits are NOT a crash", () => {
	const events = [ev("bash", true, "grep foo x"), ev("bash", true, "test -f y"), ev("bash", true, "git diff --exit-code")];
	assert.equal(detectExecutorCrash(events), null);
});

test("three failed edits/test runs in a row ARE a crash", () => {
	const events = [ev("edit", true), ev("bash", true, "pytest"), ev("edit", true)];
	assert.match(detectExecutorCrash(events), /3 failed/);
});

test("a passing test run in between resets the streak", () => {
	const events = [ev("edit", true), ev("bash", true, "pytest"), ev("bash", false, "pytest"), ev("edit", true)];
	assert.equal(detectExecutorCrash(events), null);
});

test("four failures in six with no passing test is a crash", () => {
	const events = [ev("edit", true), ev("edit", false), ev("bash", true, "pytest"), ev("edit", true), ev("edit", false), ev("edit", true)];
	assert.match(detectExecutorCrash(events), /4 failures/);
});

test("the runner's answer to the crash offer: only an explicit yes or none counts, anything else is no", () => {
	assert.equal(parseOfferAnswer('{"answer":"yes"}'), "yes");
	assert.equal(parseOfferAnswer('{"answer":"none"}'), "none");
	assert.equal(parseOfferAnswer("yes"), "yes");           // a bare string is tolerated
	assert.equal(parseOfferAnswer('"yes"'), "yes");
	assert.equal(parseOfferAnswer('{"answer":"maybe"}'), "no");
	assert.equal(parseOfferAnswer('{"answer":true}'), "no");
	assert.equal(parseOfferAnswer("not json"), "no");
	assert.equal(parseOfferAnswer(undefined), "no");        // cancelled or timed out
});
