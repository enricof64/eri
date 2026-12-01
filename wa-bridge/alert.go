// SPDX-License-Identifier: AGPL-3.0-only
package main

import (
	"bytes"
	"context"
	"log"
	"net/http"
	"sync"
	"time"
)

// Alerter avvisa direttamente su ntfy quando il collegamento si perde, SENZA
// passare da brain-assist: se brain-assist è giù nello stesso momento, il
// bridge parla da solo. (brain-assist ha il suo controllo e il suo notify():
// i due avvisi sono ridondanti apposta: un collegamento perso senza avviso
// può restare tale per giorni senza che nessuno lo sappia.)
//
// Configurazione facoltativa: ALERT_NTFY_URL (es. http://ntfy.example.com/second-brain)
// e ALERT_NTFY_TOKEN. Senza URL l'avviso resta solo nel log e in /health.
type Alerter struct {
	url, token string
	repeat     time.Duration
	client     *http.Client

	mu   sync.Mutex
	last map[string]time.Time
}

func NewAlerter(url, token string, repeat time.Duration) *Alerter {
	if repeat <= 0 {
		repeat = 6 * time.Hour
	}
	return &Alerter{url: url, token: token, repeat: repeat,
		client: &http.Client{Timeout: 10 * time.Second}, last: map[string]time.Time{}}
}

// Alert manda al più un avviso per `key` ogni `repeat`. Restituisce true se
// l'avviso è partito (o, senza URL, se è stato registrato nel log).
func (a *Alerter) Alert(key, title, body string) bool {
	a.mu.Lock()
	if t, ok := a.last[key]; ok && time.Since(t) < a.repeat {
		a.mu.Unlock()
		return false
	}
	a.last[key] = time.Now()
	a.mu.Unlock()
	log.Printf("ALLARME %s: %s — %s", key, title, body)
	if a.url == "" {
		return true
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, a.url, bytes.NewBufferString(body))
	if err != nil {
		log.Printf("allarme non inviato: %v", err)
		return false
	}
	req.Header.Set("Title", title)
	req.Header.Set("Priority", "high")
	req.Header.Set("Tags", "warning")
	if a.token != "" {
		req.Header.Set("Authorization", "Bearer "+a.token)
	}
	resp, err := a.client.Do(req)
	if err != nil {
		log.Printf("allarme non inviato: %v", err)
		return false
	}
	resp.Body.Close()
	if resp.StatusCode >= 300 {
		log.Printf("allarme rifiutato da ntfy: HTTP %d", resp.StatusCode)
		return false
	}
	return true
}

// Clear dimentica l'ultimo avviso per `key` (es. quando torna `connected`),
// così il prossimo guasto avvisa subito.
func (a *Alerter) Clear(key string) {
	a.mu.Lock()
	delete(a.last, key)
	a.mu.Unlock()
}
