// SPDX-License-Identifier: AGPL-3.0-only
// wa-bridge: dispositivo associato WhatsApp di ERI (whatsmeow) esposto come
// piccola API HTTP sulla rete interna, per brain-assist.
//
// Uso:
//
//	wa-bridge                      avvia il servizio (default)
//	wa-bridge qr                   apre l'associazione e stampa il QR nel terminale
//	wa-bridge pair-code +39...     apre l'associazione e stampa il codice da digitare sul telefono
//	wa-bridge health               controllo per HEALTHCHECK (exit 0 se il processo risponde)
//
// I sottocomandi parlano col servizio già in esecuzione nello stesso
// container (http://127.0.0.1:$PORT) con BRIDGE_TOKEN: si lanciano con
// `docker exec -it wa-bridge wa-bridge qr`.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"

	"github.com/mdp/qrterminal/v3"
	_ "modernc.org/sqlite" // driver "sqlite" in Go puro (niente cgo)
)

var version = "dev"

func env(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}

func main() {
	if len(os.Args) > 1 {
		os.Exit(subcommand(os.Args[1], os.Args[2:]))
	}
	syscall.Umask(0o077) // session.db and its -wal/-shm: owner only
	token := os.Getenv("BRIDGE_TOKEN")
	if len(token) < 16 {
		// Fail-closed: senza token chiunque sulla rete docker potrebbe
		// mandare messaggi a nome di ERI.
		log.Fatal("BRIDGE_TOKEN mancante o troppo corto (>= 16 caratteri)")
	}
	maxMedia, _ := strconv.Atoi(env("MAX_MEDIA_BYTES", "8000000"))
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	q := NewQueue(500)
	queueMedia, _ := strconv.Atoi(env("QUEUE_MAX_MEDIA_BYTES", strconv.Itoa(DefaultQueueMediaBytes)))
	q.SetMaxMediaBytes(queueMedia)
	al := NewAlerter(os.Getenv("ALERT_NTFY_URL"), os.Getenv("ALERT_NTFY_TOKEN"), 6*time.Hour)
	b, err := NewBridge(ctx, env("SESSION_DB", "/data/session.db"), q, al, maxMedia, env("LOG_LEVEL", "INFO"))
	if err != nil {
		log.Fatal(err)
	}
	if err := b.Start(ctx); err != nil {
		log.Fatal(err)
	}
	api := &API{wa: b, queue: q, token: token, version: version}
	srv := &http.Server{Addr: ":" + env("PORT", "3000"), Handler: api.Handler(),
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       60 * time.Second, // headers + body: the slowest upload is a 16 MB base64
		WriteTimeout:      90 * time.Second, // /messages long-poll waits at most 55 s
		IdleTimeout:       120 * time.Second,
		MaxHeaderBytes:    1 << 16}
	go func() {
		<-ctx.Done()
		sctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = srv.Shutdown(sctx)
		b.Close()
	}()
	log.Printf("wa-bridge %s in ascolto su %s", version, srv.Addr)
	if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal(err)
	}
}

func local(method, path string, body any) (map[string]any, int, error) {
	var rd *bytes.Reader
	if body != nil {
		raw, _ := json.Marshal(body)
		rd = bytes.NewReader(raw)
	} else {
		rd = bytes.NewReader(nil)
	}
	req, _ := http.NewRequest(method, "http://127.0.0.1:"+env("PORT", "3000")+path, rd)
	req.Header.Set("Authorization", "Bearer "+os.Getenv("BRIDGE_TOKEN"))
	req.Header.Set("Content-Type", "application/json")
	resp, err := (&http.Client{Timeout: 30 * time.Second}).Do(req)
	if err != nil {
		return nil, 0, err
	}
	defer resp.Body.Close()
	out := map[string]any{}
	_ = json.NewDecoder(resp.Body).Decode(&out)
	return out, resp.StatusCode, nil
}

func subcommand(name string, args []string) int {
	switch name {
	case "health":
		_, code, err := local("GET", "/health", nil)
		if err != nil || code != 200 {
			return 1
		}
		return 0
	case "pair-code":
		if len(args) != 1 {
			fmt.Fprintln(os.Stderr, "uso: wa-bridge pair-code +39XXXXXXXXXX  (numero di ERI)")
			return 2
		}
		out, code, err := local("POST", "/pair/code", map[string]string{"phone": args[0]})
		if err != nil || code != 200 {
			fmt.Fprintln(os.Stderr, "errore:", err, out)
			return 1
		}
		fmt.Printf("Codice: %v\nSul telefono di ERI: WhatsApp → Dispositivi collegati → Collega un dispositivo → Collega con numero di telefono. Hai ~2 minuti.\n", out["code"])
		return 0
	case "qr":
		if out, code, err := local("POST", "/pair/start", nil); err != nil || code != 200 {
			fmt.Fprintln(os.Stderr, "errore:", err, out)
			return 1
		}
		last := ""
		deadline := time.Now().Add(170 * time.Second)
		for time.Now().Before(deadline) {
			st, _, _ := local("GET", "/health", nil)
			if st["state"] == "connected" {
				fmt.Println("Associato e collegato.")
				return 0
			}
			out, code, _ := local("GET", "/pair/qr", nil)
			if code == 200 {
				if qr, _ := out["qr"].(string); qr != "" && qr != last {
					last = qr
					fmt.Print("\033[H\033[2J")
					qrterminal.GenerateHalfBlock(qr, qrterminal.L, os.Stdout)
					fmt.Println("Scansiona dal telefono di ERI: WhatsApp → Dispositivi collegati → Collega un dispositivo.")
				}
			} else if st["state"] == "logged_out" {
				fmt.Fprintln(os.Stderr, "finestra chiusa senza associazione:", st["detail"])
				return 1
			}
			time.Sleep(time.Second)
		}
		fmt.Fprintln(os.Stderr, "tempo scaduto")
		return 1
	}
	fmt.Fprintln(os.Stderr, "sottocomando sconosciuto:", name)
	return 2
}
