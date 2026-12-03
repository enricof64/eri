// SPDX-License-Identifier: AGPL-3.0-only
package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func TestEmptyTokenFailsClosed(t *testing.T) {
	h := (&API{wa: &fakeWA{st: Status{State: "connected"}}, queue: NewQueue(10), token: ""}).Handler()
	for _, hdr := range []string{"", "Bearer ", "Bearer", "Bearer  "} {
		req := httptest.NewRequest("GET", "/status", nil)
		if hdr != "" {
			req.Header.Set("Authorization", hdr)
		}
		rr := httptest.NewRecorder()
		h.ServeHTTP(rr, req)
		if rr.Code != 401 {
			t.Fatalf("empty configured token, header %q: got %d", hdr, rr.Code)
		}
	}
}

func TestTokenNeedsBearerPrefixAndExactMatch(t *testing.T) {
	h := (&API{wa: &fakeWA{st: Status{State: "connected"}}, queue: NewQueue(10), token: testToken}).Handler()
	for hdr, want := range map[string]int{
		testToken: 401, "Basic " + testToken: 401, "Bearer " + testToken + "x": 401, "Bearer " + testToken[:len(testToken)-1]: 401,
		"Bearer " + testToken: 200,
	} {
		req := httptest.NewRequest("GET", "/status", nil)
		req.Header.Set("Authorization", hdr)
		rr := httptest.NewRecorder()
		h.ServeHTTP(rr, req)
		if rr.Code != want {
			t.Fatalf("header %q: got %d want %d", hdr, rr.Code, want)
		}
	}
}

func TestControlEndpointsHaveSmallBodyLimit(t *testing.T) {
	f := &fakeWA{st: Status{State: "connected"}}
	h := (&API{wa: f, queue: NewQueue(10), token: testToken}).Handler()
	big := map[string]string{"chat": "x@s.whatsapp.net", "text": strings.Repeat("a", maxBody+10)}
	if rr := do(t, h, "POST", "/send", testToken, big); rr.Code == 200 || len(f.sent) != 0 {
		t.Fatalf("a body over %d bytes must be refused, got %d", maxBody, rr.Code)
	}
}

func TestSendAudioLimitsAndMime(t *testing.T) {
	f := &fakeWA{st: Status{State: "connected"}}
	h := (&API{wa: f, queue: NewQueue(10), token: testToken}).Handler()
	small := base64.StdEncoding.EncodeToString([]byte("RIFFxxxx"))
	if rr := do(t, h, "POST", "/send-audio", testToken, map[string]any{"chat": "x@s.whatsapp.net", "audio_b64": small, "mime": "text/html"}); rr.Code != 422 {
		t.Fatalf("non-audio mime: %d", rr.Code)
	}
	huge := base64.StdEncoding.EncodeToString(make([]byte, maxAudio+1))
	if rr := do(t, h, "POST", "/send-audio", testToken, map[string]any{"chat": "x@s.whatsapp.net", "audio_b64": huge, "mime": "audio/wav"}); rr.Code != 413 {
		t.Fatalf("oversized audio: %d", rr.Code)
	}
	over := strings.Repeat("A", maxAudioBody+10)
	if rr := do(t, h, "POST", "/send-audio", testToken, map[string]any{"chat": "x@s.whatsapp.net", "audio_b64": over}); rr.Code == 200 {
		t.Fatalf("body over the route limit must fail: %d", rr.Code)
	}
}

func TestSendImageRejectsNonImageAndOversize(t *testing.T) {
	f := &fakeWA{st: Status{State: "connected"}}
	h := (&API{wa: f, queue: NewQueue(10), token: testToken}).Handler()
	html := base64.StdEncoding.EncodeToString([]byte("<html><script>alert(1)</script></html>"))
	if rr := do(t, h, "POST", "/send-image", testToken, map[string]any{"chat": "x@s.whatsapp.net", "image_b64": html, "mime": "image/png"}); rr.Code != 422 {
		t.Fatalf("non-image bytes with a lying mime: %d", rr.Code)
	}
	png := append([]byte("\x89PNG\r\n\x1a\n"), make([]byte, maxImage)...)
	if rr := do(t, h, "POST", "/send-image", testToken, map[string]any{"chat": "x@s.whatsapp.net", "image_b64": base64.StdEncoding.EncodeToString(png)}); rr.Code != 413 {
		t.Fatalf("oversized image: %d", rr.Code)
	}
}

func TestFfmpegArgsAreFixedAndLocked(t *testing.T) {
	args := strings.Join(ffmpegArgs(), " ")
	for _, want := range []string{"-nostdin", "-protocol_whitelist pipe -i pipe:0", "-fs ", "-t ", "pipe:1"} {
		if !strings.Contains(args, want) {
			t.Fatalf("missing %q in %s", want, args)
		}
	}
	if strings.Contains(args, "file:") || strings.Contains(args, "http") {
		t.Fatalf("no file/network in args: %s", args)
	}
}

// A crafted playlist must not make ffmpeg read a local file or the network.
func TestToOggOpusDoesNotFollowPlaylistToLocalFile(t *testing.T) {
	if _, err := exec.LookPath("ffmpeg"); err != nil {
		t.Skip("ffmpeg not installed")
	}
	secret := filepath.Join(t.TempDir(), "secret.txt")
	if err := os.WriteFile(secret, []byte("TOP-SECRET-CONTENT"), 0o600); err != nil {
		t.Fatal(err)
	}
	for _, evil := range []string{
		"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nfile://" + secret + "\n#EXT-X-ENDLIST\n",
		"ffconcat version 1.0\nfile " + secret + "\n",
		"#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1:9/x\n",
	} {
		out, err := toOggOpus(context.Background(), []byte(evil), "audio/x-mpegurl")
		if err == nil || bytes.Contains(out, []byte("TOP-SECRET")) {
			t.Fatalf("playlist must be refused, got err=%v out=%d bytes", err, len(out))
		}
	}
}

func TestHardenSessionFilesChmods0600(t *testing.T) {
	db := filepath.Join(t.TempDir(), "session.db")
	for _, sfx := range []string{"", "-wal", "-shm"} {
		if err := os.WriteFile(db+sfx, []byte("x"), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	hardenSessionFiles(db)
	for _, sfx := range []string{"", "-wal", "-shm"} {
		st, _ := os.Stat(db + sfx)
		if st.Mode().Perm() != 0o600 {
			t.Fatalf("%s: %v", sfx, st.Mode())
		}
	}
	hardenSessionFiles(filepath.Join(t.TempDir(), "absent.db")) // missing files are fine
}
