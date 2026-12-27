// SPDX-License-Identifier: MPL-2.0
package main

import (
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"encoding/json"
	"errors"
	"log"
	"net/http"
	"strconv"
	"strings"
	"time"
)

// WA è ciò che l'API HTTP chiede al client WhatsApp. In produzione è
// *Bridge (whatsmeow); nei test è un finto.
type WA interface {
	Status() Status
	SendText(ctx context.Context, chat, text string, mentions []string) (string, error)
	LookupNumber(ctx context.Context, phone string) (string, bool, error)
	SendAudio(ctx context.Context, chat string, audio []byte, mime string, seconds uint32) (string, error)
	SendImage(ctx context.Context, chat string, img []byte, mime, caption string) (string, error)
	Typing(ctx context.Context, chat string, on, audio bool) error
	MarkRead(ctx context.Context, chat, sender string, ids []string) error
	SetArchived(ctx context.Context, chat string, archived bool) error
	StartPairing(ctx context.Context) error
	PairCode(ctx context.Context, phone string) (string, error)
	CurrentQR() string
	Participants(ctx context.Context, chat string) ([]Participant, error)
}

// Status è lo stato del collegamento. State:
//
//	starting    processo appena partito
//	connected   collegato e autenticato
//	disconnected caduto, whatsmeow riprova da solo
//	pairing     finestra di associazione aperta (QR o codice)
//	logged_out  nessuna sessione valida: serve un'associazione (ALLARME)
//	banned      ban temporaneo dichiarato da WhatsApp (ALLARME)
type Status struct {
	State     string    `json:"state"`
	Since     time.Time `json:"since"`
	LoggedIn  bool      `json:"logged_in"`
	Connected bool      `json:"connected"`
	Detail    string    `json:"detail,omitempty"`
	LastEvent time.Time `json:"last_event_at"`
	SelfJID   string    `json:"-"`
	SelfLID   string    `json:"-"`
}

var ErrNotConnected = errors.New("whatsapp not connected")

// Tetti del corpo per rotta: gli endpoint di controllo sono piccoli (JSON di
// poche righe), solo audio e immagini portano base64.
const (
	maxBody      = 64 << 10 // default: /send, /typing, /read, /pair/*
	maxAudioBody = 17 << 20 // /send-audio (base64 of <= maxAudio, plus JSON)
	maxImageBody = 8 << 20  // /send-image (base64 di <= maxImage)
	maxAudio     = 12 << 20 // audio decodificato
)

// Immagini in uscita (le card OpenUI di ERI disegnate in PNG): un tetto
// prudente, sotto il limite di WhatsApp, e una didascalia corta.
const (
	maxImage   = 5 << 20
	maxCaption = 1024
)

type API struct {
	wa      WA
	queue   *Queue
	token   string
	version string
}

func (a *API) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", a.health)
	mux.HandleFunc("GET /status", a.auth(a.status))
	mux.HandleFunc("GET /messages", a.auth(a.messages))
	mux.HandleFunc("POST /send", a.auth(a.send))
	mux.HandleFunc("POST /lookup-number", a.auth(a.lookupNumber))
	mux.HandleFunc("POST /send-to-number", a.auth(a.sendToNumber))
	mux.HandleFunc("POST /send-audio", a.authLimit(maxAudioBody, a.sendAudio))
	mux.HandleFunc("POST /send-image", a.authLimit(maxImageBody, a.sendImage))
	mux.HandleFunc("POST /typing", a.auth(a.typing))
	mux.HandleFunc("POST /read", a.auth(a.read))
	mux.HandleFunc("POST /archive", a.auth(a.archive))
	mux.HandleFunc("POST /pair/start", a.auth(a.pairStart))
	mux.HandleFunc("POST /pair/code", a.auth(a.pairCode))
	mux.HandleFunc("GET /pair/qr", a.auth(a.pairQR))
	mux.HandleFunc("GET /groups/participants", a.auth(a.participants))
	return mux
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

func fail(w http.ResponseWriter, code int, kind, msg string) {
	writeJSON(w, code, map[string]any{"error": map[string]string{"code": kind, "message": msg}})
}

func (a *API) auth(h http.HandlerFunc) http.HandlerFunc { return a.authLimit(maxBody, h) }

// tokenOK confronta in tempo costante, anche rispetto alla lunghezza (si
// confrontano gli hash). Un token vuoto non passa mai (fail-closed).
func tokenOK(got, want string) bool {
	if want == "" || got == "" {
		return false
	}
	g, w := sha256.Sum256([]byte(got)), sha256.Sum256([]byte(want))
	return subtle.ConstantTimeCompare(g[:], w[:]) == 1
}

func (a *API) authLimit(limit int64, h http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		raw, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
		if !ok || !tokenOK(strings.TrimSpace(raw), a.token) {
			fail(w, http.StatusUnauthorized, "auth.invalid", "missing or wrong bridge token")
			return
		}
		r.Body = http.MaxBytesReader(w, r.Body, limit)
		h(w, r)
	}
}

// /health è senza autenticazione e senza dati personali: stato e contatori.
func (a *API) health(w http.ResponseWriter, _ *http.Request) {
	st := a.wa.Status()
	pending, dropped, last := a.queue.Stats()
	writeJSON(w, http.StatusOK, map[string]any{
		"state": st.State, "since": st.Since, "logged_in": st.LoggedIn, "connected": st.Connected,
		"detail": st.Detail, "last_event_at": st.LastEvent, "queue": pending, "dropped": dropped,
		"last_seq": last, "boot": a.queue.Boot(), "version": a.version,
	})
}

func (a *API) status(w http.ResponseWriter, _ *http.Request) {
	st := a.wa.Status()
	writeJSON(w, http.StatusOK, map[string]any{"state": st.State, "self_jid": st.SelfJID, "self_lid": st.SelfLID})
}

func (a *API) messages(w http.ResponseWriter, r *http.Request) {
	after, _ := strconv.ParseInt(r.URL.Query().Get("after"), 10, 64)
	if b := r.URL.Query().Get("boot"); b != "" && b != a.queue.Boot() {
		// `after` viene da un processo precedente del bridge: non vale qui (B4)
		after = 0
	}
	wait, err := strconv.Atoi(r.URL.Query().Get("wait"))
	if err != nil || wait < 0 {
		wait = 25
	}
	if wait > 55 {
		wait = 55
	}
	msgs := a.queue.Wait(r.Context(), after, time.Duration(wait)*time.Second)
	if msgs == nil {
		msgs = []Inbound{}
	}
	writeJSON(w, http.StatusOK, map[string]any{"messages": msgs, "boot": a.queue.Boot()})
}

func decode(r *http.Request, v any) error {
	// a body over the route's limit fails the read (MaxBytesReader): it never gets here as valid JSON
	return json.NewDecoder(r.Body).Decode(v)
}

func sendErr(w http.ResponseWriter, err error) {
	if errors.Is(err, ErrNotConnected) {
		fail(w, http.StatusServiceUnavailable, "wa.not_connected", err.Error())
		return
	}
	fail(w, http.StatusBadGateway, "wa.send_failed", err.Error())
}

func (a *API) send(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Chat     string   `json:"chat"`
		Text     string   `json:"text"`
		Mentions []string `json:"mentions"`
	}
	if err := decode(r, &in); err != nil || in.Chat == "" || strings.TrimSpace(in.Text) == "" {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "chat and text are required")
		return
	}
	ment := []string{}
	if len(in.Mentions) > 0 && strings.HasSuffix(in.Chat, "@g.us") {
		parts, err := a.wa.Participants(r.Context(), in.Chat)
		if err != nil {
			log.Printf("send: mentions dropped, participants unavailable: %v", err)
		} else {
			ment = FilterMentions(in.Text, in.Mentions, parts)
		}
		if len(ment) < len(in.Mentions) {
			log.Printf("send: %d of %d mentions dropped", len(in.Mentions)-len(ment), len(in.Mentions))
		}
	}
	id, err := a.wa.SendText(r.Context(), in.Chat, in.Text, ment)
	if err != nil {
		sendErr(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"id": id, "mentions": ment})
}

// e164Digits accepts "+" followed by 8 to 15 digits (first one not 0) and
// returns the digits only. Nothing else (spaces, letters, JIDs, group ids)
// gets through: the recipient of a third-party send is always a plain phone
// number, resolved to a JID by WhatsApp itself.
func e164Digits(s string) (string, bool) {
	s = strings.TrimSpace(s)
	d, ok := strings.CutPrefix(s, "+")
	if !ok || len(d) < 8 || len(d) > 15 || d[0] == '0' {
		return "", false
	}
	for _, c := range d {
		if c < '0' || c > '9' {
			return "", false
		}
	}
	return d, true
}

const maxThirdPartyText = 4000

// lookupNumber says whether a phone number has a WhatsApp account. Nothing is sent.
func (a *API) lookupNumber(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Phone string `json:"phone"`
	}
	d, ok := "", false
	if err := decode(r, &in); err == nil {
		d, ok = e164Digits(in.Phone)
	}
	if !ok {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "phone must be E.164 (+ and 8-15 digits)")
		return
	}
	_, on, err := a.wa.LookupNumber(r.Context(), d)
	if err != nil {
		sendErr(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]bool{"on_whatsapp": on})
}

// sendToNumber writes a text to a THIRD PERSON from this account. The
// recipient is a phone number only (never a JID, never a group); the bridge
// resolves it with WhatsApp and refuses a number that has no account.
// Authorisation, consent and caps are brain-assist's job; this only keeps the
// recipient shape strict.
func (a *API) sendToNumber(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Phone string `json:"phone"`
		Text  string `json:"text"`
	}
	d, ok := "", false
	if err := decode(r, &in); err == nil {
		d, ok = e164Digits(in.Phone)
	}
	if !ok || strings.TrimSpace(in.Text) == "" || len([]rune(in.Text)) > maxThirdPartyText {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "phone (E.164) and text (up to 4000 characters) are required")
		return
	}
	jid, on, err := a.wa.LookupNumber(r.Context(), d)
	if err != nil {
		sendErr(w, err)
		return
	}
	if !on {
		fail(w, http.StatusNotFound, "wa.not_on_whatsapp", "that number has no WhatsApp account")
		return
	}
	id, err := a.wa.SendText(r.Context(), jid, in.Text, nil)
	if err != nil {
		sendErr(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"id": id})
}

func (a *API) sendAudio(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Chat     string `json:"chat"`
		AudioB64 string `json:"audio_b64"`
		Mime     string `json:"mime"`
		Seconds  uint32 `json:"seconds"`
	}
	if err := decode(r, &in); err != nil || in.Chat == "" || in.AudioB64 == "" {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "chat and audio_b64 are required")
		return
	}
	if m := strings.ToLower(strings.TrimSpace(in.Mime)); m != "" && !strings.HasPrefix(m, "audio/") {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "mime must be audio/*")
		return
	}
	raw, err := base64.StdEncoding.DecodeString(in.AudioB64)
	if err != nil || len(raw) == 0 {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "audio_b64 is not valid base64")
		return
	}
	if len(raw) > maxAudio {
		fail(w, http.StatusRequestEntityTooLarge, "request.too_large", "audio larger than 12 MB")
		return
	}
	id, err := a.wa.SendAudio(r.Context(), in.Chat, raw, in.Mime, in.Seconds)
	if err != nil {
		sendErr(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"id": id})
}

// sendImage manda un'immagine (PNG o JPEG) con una didascalia facoltativa.
// Il tipo si decide dai byte, non da `mime`: un corpo che non è
// un'immagine viene rifiutato prima di arrivare a WhatsApp.
func (a *API) sendImage(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Chat     string `json:"chat"`
		ImageB64 string `json:"image_b64"`
		Caption  string `json:"caption"`
	}
	if err := decode(r, &in); err != nil || in.Chat == "" || in.ImageB64 == "" {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "chat and image_b64 are required")
		return
	}
	raw, err := base64.StdEncoding.DecodeString(in.ImageB64)
	if err != nil || len(raw) == 0 {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "image_b64 is not valid base64")
		return
	}
	if len(raw) > maxImage {
		fail(w, http.StatusRequestEntityTooLarge, "request.too_large", "image larger than 5 MB")
		return
	}
	mime := http.DetectContentType(raw)
	if mime != "image/png" && mime != "image/jpeg" {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "only PNG or JPEG images")
		return
	}
	caption := strings.TrimSpace(in.Caption)
	if rs := []rune(caption); len(rs) > maxCaption {
		caption = string(rs[:maxCaption-1]) + "…"
	}
	id, err := a.wa.SendImage(r.Context(), in.Chat, raw, mime, caption)
	if err != nil {
		sendErr(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"id": id})
}

func (a *API) typing(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Chat  string `json:"chat"`
		On    bool   `json:"on"`
		Audio bool   `json:"audio"`
	}
	if err := decode(r, &in); err != nil || in.Chat == "" {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "chat is required")
		return
	}
	if err := a.wa.Typing(r.Context(), in.Chat, in.On, in.Audio); err != nil {
		sendErr(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]bool{"ok": true})
}

func (a *API) read(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Chat   string   `json:"chat"`
		Sender string   `json:"sender"`
		IDs    []string `json:"ids"`
	}
	if err := decode(r, &in); err != nil || in.Chat == "" || len(in.IDs) == 0 {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "chat and ids are required")
		return
	}
	if err := a.wa.MarkRead(r.Context(), in.Chat, in.Sender, in.IDs); err != nil {
		sendErr(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]bool{"ok": true})
}

func (a *API) archive(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Chat     string `json:"chat"`
		Archived *bool  `json:"archived"`
	}
	if err := decode(r, &in); err != nil || in.Chat == "" || in.Archived == nil {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "chat and archived are required")
		return
	}
	if err := a.wa.SetArchived(r.Context(), in.Chat, *in.Archived); err != nil {
		sendErr(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]bool{"ok": true})
}

func (a *API) pairStart(w http.ResponseWriter, r *http.Request) {
	if err := a.wa.StartPairing(r.Context()); err != nil {
		fail(w, http.StatusConflict, "pair.refused", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"state": a.wa.Status().State})
}

func (a *API) pairCode(w http.ResponseWriter, r *http.Request) {
	var in struct {
		Phone string `json:"phone"`
	}
	if err := decode(r, &in); err != nil || strings.TrimSpace(in.Phone) == "" {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "phone is required (international format)")
		return
	}
	code, err := a.wa.PairCode(r.Context(), in.Phone)
	if err != nil {
		fail(w, http.StatusConflict, "pair.failed", err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"code": code})
}

func (a *API) pairQR(w http.ResponseWriter, _ *http.Request) {
	qr := a.wa.CurrentQR()
	if qr == "" {
		fail(w, http.StatusNotFound, "pair.no_qr", "no pairing window open: POST /pair/start first")
		return
	}
	writeJSON(w, http.StatusOK, map[string]string{"qr": qr})
}

// Ottiene i partecipanti di un gruppo.
func (a *API) participants(w http.ResponseWriter, r *http.Request) {
	chat := r.URL.Query().Get("chat")
	if chat == "" || !strings.HasSuffix(chat, "@g.us") {
		fail(w, http.StatusUnprocessableEntity, "request.invalid", "chat must be a group jid")
		return
	}
	parts, err := a.wa.Participants(r.Context(), chat)
	if err != nil {
		sendErr(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"participants": parts})
}
