// SPDX-License-Identifier: AGPL-3.0-only
package main

import (
	"context"
	"testing"

	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/proto/waE2E"
	"google.golang.org/protobuf/proto"
)

// Un media che dichiara una dimensione oltre il limite non viene scaricato.
func TestFetchMediaRejectsDeclaredSizeBeforeDownload(t *testing.T) {
	called := false
	dl := func(context.Context, whatsmeow.DownloadableMessage) ([]byte, error) {
		called = true
		return make([]byte, 10), nil
	}
	var m Inbound
	fetchMedia(&m, &waE2E.ImageMessage{FileLength: proto.Uint64(9_000_000)}, 8_000_000, dl)
	if called {
		t.Fatal("download avviato per un media dichiarato troppo grande")
	}
	if m.MediaError == "" || m.MediaB64 != "" {
		t.Fatalf("atteso errore senza payload: %+v", m)
	}
}

func TestFetchMediaChecksRealSize(t *testing.T) {
	dl := func(context.Context, whatsmeow.DownloadableMessage) ([]byte, error) { return make([]byte, 20), nil }
	var m Inbound
	// dichiara 5 byte, ne arrivano 20: conta la dimensione reale
	fetchMedia(&m, &waE2E.AudioMessage{FileLength: proto.Uint64(5)}, 10, dl)
	if m.MediaB64 != "" || m.MediaError == "" {
		t.Fatalf("atteso rifiuto: %+v", m)
	}
	var ok Inbound
	fetchMedia(&ok, &waE2E.AudioMessage{FileLength: proto.Uint64(5)}, 100, dl)
	if ok.MediaB64 == "" || ok.MediaError != "" {
		t.Fatalf("atteso payload: %+v", ok)
	}
}
