// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { LocalPolicy, agentDirRefsWin, canonPath, looksWindows } from "../src/winpath.ts";

const o = { platform: "win32" as const, home: "C:\\Users\\Ann", env: { USERPROFILE: "C:\\Users\\Ann", TEMP: "C:\\Users\\Ann\\AppData\\Local\\Temp" }, tmp: "C:\\Users\\Ann\\AppData\\Local\\Temp" };

describe("winpath: canonical form", () => {
  it("spells every Windows form the same way", () => {
    for (const p of ["C:\\Users\\Ann\\Proj", "c:/users/ann/proj", "\\\\?\\C:\\Users\\Ann\\Proj", "C:\\Users\\Ann\\..\\Ann\\Proj\\", "C:/Users\\Ann/Proj", "%USERPROFILE%\\Proj", "~/Proj", "$env:USERPROFILE\\PROJ"]) {
      assert.equal(canonPath(p, o), "/c/users/ann/proj", p);
    }
    assert.equal(canonPath("\\\\srv\\Share\\x", o), "/unc/srv/share/x");
    assert.equal(canonPath("\\\\?\\UNC\\srv\\share\\x", o), "/unc/srv/share/x");
    assert.equal(canonPath("src\\a.ts", o), "src/a.ts");
    assert.ok(looksWindows("D:\\x") && looksWindows("\\\\srv\\s") && !looksWindows("/home/a") && !looksWindows("src/a"));
  });
});

describe("winpath: the policy on a Windows machine", () => {
  const mk = () =>
    new LocalPolicy(
      {
        workspace: "C:\\Users\\Ann\\Proj",
        agentDir: "C:\\Users\\Ann\\.eri\\agent",
        fullAccess: true,
        writeOutside: "ask",
        denyAsAsk: true,
      },
      o,
    );
  const p = mk();

  it("a write inside the project passes, whatever the spelling", () => {
    for (const path of ["C:\\Users\\Ann\\Proj\\src\\a.ts", "c:/users/ann/proj/src/a.ts", "src\\a.ts", "src/a.ts", "\\\\?\\C:\\Users\\Ann\\Proj\\x", "%USERPROFILE%\\Proj\\x"]) {
      assert.equal(p.decide("write", { path }).action, "allow", path);
      assert.equal(p.decide("edit", { file_path: path }).action, "allow", path);
    }
  });

  it("outside the project asks; .. cannot climb out; the temp folder passes", () => {
    for (const path of ["C:\\Users\\Ann\\Other\\a.ts", "D:\\Proj\\a.ts", "..\\Other\\a.ts", "C:\\Users\\Ann\\Proj\\..\\Other\\a", "\\\\srv\\share\\a", "C:\\Users\\Ann\\Proj2\\a"]) {
      assert.equal(p.decide("write", { path }).action, "ask", path);
    }
    assert.equal(p.decide("write", { path: "C:\\Users\\Ann\\AppData\\Local\\Temp\\x.txt" }).action, "allow");
  });

  it("direct writes into .git are refused, in any letter case", () => {
    assert.equal(p.decide("write", { path: "C:\\Users\\Ann\\Proj\\.GIT\\config" }).action, "deny");
  });

  it("never lets the file tools touch the token folder", () => {
    for (const path of ["C:\\Users\\Ann\\.eri\\agent\\eri-credentials.json", "C:/Users/Ann/.eri/agent/eri-credentials.json", "c:\\USERS\\ann\\.ERI\\agent\\auth.json", "~/.eri/agent/eri-credentials.json", "%USERPROFILE%\\.eri\\agent\\eri-credentials.json", "\\\\?\\C:\\Users\\Ann\\.eri\\agent\\eri-credentials.json"]) {
      assert.equal(p.decide("write", { path }).action, "deny", `write ${path}`);
      assert.equal(p.decide("read", { path }).action, "deny", `read ${path}`);
    }
    assert.equal(p.decide("grep", { path: "C:\\Users\\Ann\\.eri\\agent" }).action, "deny");
    assert.equal(p.decide("read", { path: "C:\\Users\\Ann\\.eri\\agent\\AGENTS.md" }).action, "allow");
  });

  it("denies a command that names the token folder, in every Windows spelling", () => {
    for (const command of [
      "type %USERPROFILE%\\.eri\\agent\\eri-credentials.json",
      "type C:\\Users\\Ann\\.eri\\agent\\eri-credentials.json",
      "cat C:/Users/Ann/.eri/agent/eri-credentials.json",
      "cat /c/Users/Ann/.eri/agent/eri-credentials.json",
      "cat ~/.eri/agent/eri-credentials.json",
      "cat $HOME/.eri/agent/eri-credentials.json",
      "Get-Content $env:USERPROFILE\\.eri\\agent\\eri-credentials.json",
      "type c:\\users\\ANN\\.ERI\\Agent\\eri-credentials.json",
      'type "C:\\\\Users\\\\Ann\\\\.eri\\\\agent\\\\eri-credentials.json"',
    ]) {
      assert.equal(p.decide("bash", { command }).action, "deny", command);
    }
    assert.equal(p.decide("bash", { command: "npm test" }).action, "allow");
    assert.equal(p.decide("bash", { command: "type C:\\Users\\Ann\\Proj\\README.md" }).action, "allow");
  });

  it("the refs are built from the agent dir, with the home spellings only under home", () => {
    assert.equal(agentDirRefsWin("C:\\Users\\Ann\\.eri\\agent", o).length, 2);
    assert.equal(agentDirRefsWin("D:\\tools\\eri", o).length, 1);
  });

  it("leaves a posix machine alone", () => {
    const lx = new LocalPolicy({ workspace: "/home/a/p", agentDir: "/home/a/.eri/agent", fullAccess: true, writeOutside: "ask", denyAsAsk: true }, { platform: "linux" });
    assert.equal(lx.decide("write", { path: "src/a.ts" }).action, "allow");
    assert.equal(lx.decide("write", { path: "/home/a/x" }).action, "ask");
    assert.equal(lx.decide("write", { path: "/home/a/.eri/agent/eri-credentials.json" }).action, "deny");
  });
});
