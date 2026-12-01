// SPDX-License-Identifier: AGPL-3.0-only
package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"strconv"
	"sync"
	"time"
)

// Queue tiene i messaggi in entrata finché brain-assist non li conferma.
//
// Consegna "almeno una volta": brain-assist chiama GET /messages?after=N e
// tutto ciò che ha seq <= N viene considerato ricevuto e tolto. Se
// brain-assist si riavvia a metà, rilegge da dove si era fermato.
// La coda è in memoria e limitata: un riavvio del bridge perde i messaggi non
// ancora letti (WhatsApp non li riconsegna). È contato in `dropped`.
//
// Anche i media in coda (base64) hanno un tetto in byte, `maxMediaBytes`:
// con brain-assist fermo, 500 immagini da 8 MB sarebbero ~5 GB contro i 256 MB
// del container. Oltre il tetto i media PIÙ VECCHI perdono il payload: il
// messaggio resta, con `media_error`, e brain-assist lo vede comunque.
//
// Dopo un riavvio del bridge il contatore riparte da 0 mentre brain-assist
// tiene il suo `after` (revisione 2026-10-13, B4): un `after` che appartiene a
// un altro processo (`boot` diverso) o che supera il contatore non conferma
// nulla, altrimenti i messaggi nuovi verrebbero scartati senza essere letti.
type Queue struct {
	boot    string
	mu      sync.Mutex
	items   []Inbound
	nextSeq int64
	max     int
	dropped int64
	// media: byte di MediaB64 in coda e tetto (DefaultQueueMediaBytes)
	mediaBytes    int
	maxMediaBytes int
	notify        chan struct{}
}

// DefaultQueueMediaBytes è il tetto predefinito dei media in coda
// (QUEUE_MAX_MEDIA_BYTES): sta largo nei 256 MB del container anche contando
// la copia JSON di GET /messages.
const DefaultQueueMediaBytes = 64 << 20

func NewQueue(max int) *Queue {
	if max <= 0 {
		max = 500
	}
	return &Queue{max: max, maxMediaBytes: DefaultQueueMediaBytes, notify: make(chan struct{}), boot: newBoot()}
}

// SetMaxMediaBytes cambia il tetto dei media in coda (<= 0: predefinito).
func (q *Queue) SetMaxMediaBytes(n int) {
	if n <= 0 {
		n = DefaultQueueMediaBytes
	}
	q.mu.Lock()
	q.maxMediaBytes = n
	q.mu.Unlock()
}

// trimMedia toglie il payload ai media più vecchi finché la coda sta nel tetto
// (il più recente resta sempre intero: un solo media è già <= MAX_MEDIA_BYTES).
func (q *Queue) trimMedia() {
	for i := 0; q.mediaBytes > q.maxMediaBytes && i < len(q.items)-1; i++ {
		if n := len(q.items[i].MediaB64); n > 0 {
			q.items[i].MediaB64 = ""
			q.items[i].MediaError = "media scartato: coda piena (brain-assist non legge)"
			q.mediaBytes -= n
		}
	}
}

func (q *Queue) recount() {
	q.mediaBytes = 0
	for _, m := range q.items {
		q.mediaBytes += len(m.MediaB64)
	}
}

// newBoot identifica questo processo: cambia a ogni avvio del bridge.
func newBoot() string {
	b := make([]byte, 8)
	if _, err := rand.Read(b); err != nil {
		return strconv.FormatInt(time.Now().UnixNano(), 36)
	}
	return hex.EncodeToString(b)
}

// Boot è l'identità del processo (vedi Queue).
func (q *Queue) Boot() string { return q.boot }

// Push assegna il numero di sequenza e sveglia chi aspetta.
func (q *Queue) Push(m Inbound) int64 {
	q.mu.Lock()
	q.nextSeq++
	m.Seq = q.nextSeq
	q.items = append(q.items, m)
	q.mediaBytes += len(m.MediaB64)
	if over := len(q.items) - q.max; over > 0 {
		q.items = q.items[over:]
		q.dropped += int64(over)
		q.recount()
	}
	q.trimMedia()
	ch := q.notify
	q.notify = make(chan struct{})
	q.mu.Unlock()
	close(ch)
	return m.Seq
}

func (q *Queue) ack(after int64) {
	if after > q.nextSeq {
		// contatore di un processo precedente: non si conferma nulla (B4)
		return
	}
	i := 0
	for i < len(q.items) && q.items[i].Seq <= after {
		i++
	}
	if i > 0 {
		q.items = append([]Inbound(nil), q.items[i:]...)
		q.recount()
	}
}

// Wait conferma tutto fino ad `after` e restituisce i messaggi successivi;
// se non ce ne sono aspetta al massimo `wait` (long-poll).
func (q *Queue) Wait(ctx context.Context, after int64, wait time.Duration) []Inbound {
	deadline := time.NewTimer(wait)
	defer deadline.Stop()
	for {
		q.mu.Lock()
		q.ack(after)
		if len(q.items) > 0 {
			out := append([]Inbound(nil), q.items...)
			q.mu.Unlock()
			return out
		}
		ch := q.notify
		q.mu.Unlock()
		select {
		case <-ch:
		case <-deadline.C:
			return nil
		case <-ctx.Done():
			return nil
		}
	}
}

func (q *Queue) Stats() (pending int, dropped int64, last int64) {
	q.mu.Lock()
	defer q.mu.Unlock()
	return len(q.items), q.dropped, q.nextSeq
}
