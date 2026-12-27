// SPDX-License-Identifier: MPL-2.0
package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"errors"
	"fmt"
	"image"
	_ "image/jpeg" // DecodeConfig: dimensioni per l'anteprima di WhatsApp
	_ "image/png"
	"log"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"

	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/appstate"
	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/store"
	"go.mau.fi/whatsmeow/store/sqlstore"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
	waLog "go.mau.fi/whatsmeow/util/log"
	"google.golang.org/protobuf/proto"
)

// Bridge è il dispositivo associato di ERI (whatsmeow), il telefono primario
// è l'app WhatsApp sull'emulatore Android.
type Bridge struct {
	container *sqlstore.Container
	queue     *Queue
	alerter   *Alerter
	maxMedia  int
	logger    waLog.Logger

	mu        sync.Mutex
	cli       *whatsmeow.Client
	state     string
	since     time.Time
	detail    string
	qr        string
	lastEvent time.Time

	gmu    sync.Mutex
	groups map[string]cachedGroup
}

func NewBridge(ctx context.Context, dbPath string, q *Queue, al *Alerter, maxMedia int, level string) (*Bridge, error) {
	logger := waLog.Stdout("wa", level, false)
	hardenSessionFiles(dbPath)
	// modernc.org/sqlite (Go puro, niente cgo): driver "sqlite".
	dsn := "file:" + dbPath + "?_pragma=foreign_keys(1)&_pragma=busy_timeout(5000)&_pragma=journal_mode(WAL)"
	c, err := sqlstore.New(ctx, "sqlite", dsn, logger.Sub("db"))
	if err != nil {
		return nil, fmt.Errorf("session store: %w", err)
	}
	b := &Bridge{container: c, queue: q, alerter: al, maxMedia: maxMedia, logger: logger,
		state: "starting", since: time.Now()}
	return b, nil
}

func (b *Bridge) setState(s, detail string) {
	b.mu.Lock()
	changed := b.state != s
	b.state, b.detail = s, detail
	if changed {
		b.since = time.Now()
	}
	b.mu.Unlock()
	if !changed {
		return
	}
	log.Printf("stato: %s %s", s, detail)
	switch s {
	case "connected":
		b.alerter.Clear("logged_out")
		b.alerter.Clear("banned")
	case "logged_out":
		b.alerter.Alert("logged_out", "WhatsApp di ERI scollegato",
			"Il dispositivo associato è stato scollegato ("+detail+"). Serve una nuova associazione: docs/brain-assist/whatsapp-pairing.md")
	case "banned":
		b.alerter.Alert("banned", "WhatsApp di ERI: ban temporaneo", detail)
	}
}

func (b *Bridge) client() *whatsmeow.Client {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.cli
}

// Start carica la sessione e si collega. Senza sessione NON si collega:
// resta `logged_out` finché il proprietario non apre l'associazione.
func (b *Bridge) Start(ctx context.Context) error {
	dev, err := b.container.GetFirstDevice(ctx)
	if err != nil {
		return err
	}
	b.newClient(dev)
	if dev.ID == nil {
		b.setState("logged_out", "nessuna sessione salvata")
		return nil
	}
	if err := b.client().Connect(); err != nil {
		b.setState("disconnected", err.Error())
		// EnableAutoReconnect di whatsmeow riprova solo una connessione GIÀ
		// stabilita che cade: se il primo Connect fallisce (21/10: timeout TLS
		// verso web.whatsapp.com al riavvio delle 01:04) nessuno ritenta e il
		// bridge resta `disconnected` per sempre, con il container «healthy».
		go b.retryConnect(ctx, func() error { return b.client().Connect() })
	}
	return nil
}

// Attese fra i tentativi del primo collegamento (variabili per i test).
var (
	retryFirst = 5 * time.Second
	retryMax   = 5 * time.Minute
)

// retryConnect ritenta `connect` con attesa crescente finché riesce, il
// contesto finisce o lo stato non è più `disconnected` (collegato da un altro
// percorso, associazione aperta, sessione scollegata o ban: lì decide il
// proprietario, non un ciclo).
func (b *Bridge) retryConnect(ctx context.Context, connect func() error) {
	wait := retryFirst
	for {
		select {
		case <-ctx.Done():
			return
		case <-time.After(wait):
		}
		if b.Status().State != "disconnected" {
			return
		}
		err := connect()
		if err == nil || errors.Is(err, whatsmeow.ErrAlreadyConnected) {
			log.Printf("collegamento riuscito dopo un primo tentativo fallito")
			return
		}
		b.setState("disconnected", "nuovo tentativo fallito: "+err.Error())
		if wait *= 2; wait > retryMax {
			wait = retryMax
		}
	}
}

func (b *Bridge) newClient(dev *store.Device) {
	cli := whatsmeow.NewClient(dev, b.logger.Sub("client"))
	cli.EnableAutoReconnect = true
	cli.AddEventHandler(b.onEvent)
	b.mu.Lock()
	b.cli = cli
	b.mu.Unlock()
}

func (b *Bridge) onEvent(evt any) {
	b.mu.Lock()
	b.lastEvent = time.Now()
	b.mu.Unlock()
	switch e := evt.(type) {
	case *events.Connected:
		b.setState("connected", "")
	case *events.Disconnected:
		if st := b.Status().State; st != "logged_out" && st != "pairing" {
			b.setState("disconnected", "connessione caduta, riprovo")
		}
	case *events.KeepAliveTimeout:
		b.setState("disconnected", fmt.Sprintf("keepalive scaduto (%d errori)", e.ErrorCount))
	case *events.LoggedOut:
		b.setState("logged_out", fmt.Sprintf("motivo %v", e.Reason))
	case *events.StreamReplaced:
		b.setState("logged_out", "un'altra sessione con le stesse chiavi ha preso il posto di questa")
	case *events.TemporaryBan:
		b.setState("banned", e.String())
	case *events.ClientOutdated:
		b.setState("logged_out", "versione del client rifiutata da WhatsApp: aggiornare whatsmeow")
	case *events.PairSuccess:
		log.Printf("associazione riuscita")
	case *events.Message:
		b.onMessage(e)
	case *events.Archive:
		b.onArchive(e)
	}
}

// onArchive passes a chat's archive state on to brain-assist (kind "archive"). It also fires for the
// archive/unarchive this bridge sent itself (SendAppState resyncs): brain-assist ignores a state it already has.
func (b *Bridge) onArchive(e *events.Archive) {
	if e == nil || e.Action == nil || e.JID.IsEmpty() {
		return
	}
	c := e.JID.ToNonAD()
	if c.Server == types.BroadcastServer || c.Server == types.NewsletterServer {
		return
	}
	archived := e.Action.GetArchived()
	b.queue.Push(Inbound{Chat: c.String(), IsGroup: c.Server == types.GroupServer, Timestamp: e.Timestamp.Unix(),
		Kind: "archive", Archived: &archived})
}

// SetArchived archives or unarchives [chat] on the phone (app state patch).
func (b *Bridge) SetArchived(ctx context.Context, chat string, archived bool) error {
	cli, err := b.ready()
	if err != nil {
		return err
	}
	c, err := parseJID(chat)
	if err != nil {
		return err
	}
	return cli.SendAppState(ctx, appstate.BuildArchive(c.ToNonAD(), archived, time.Time{}, nil))
}

func (b *Bridge) self() []types.JID {
	cli := b.client()
	if cli == nil || cli.Store == nil || cli.Store.ID == nil {
		return nil
	}
	return []types.JID{cli.Store.ID.ToNonAD(), cli.Store.LID.ToNonAD()}
}

func (b *Bridge) onMessage(e *events.Message) {
	if Skip(e) {
		return
	}
	m, media := FromEvent(e, b.self())
	if media != nil {
		if cli := b.client(); cli != nil {
			fetchMedia(&m, media, b.maxMedia, cli.Download)
		}
	}
	b.queue.Push(m)
}

// fetchMedia scarica il media nel messaggio. Un media che DICHIARA una
// dimensione oltre `maxMedia` non viene nemmeno scaricato (whatsmeow lo
// terrebbe tutto in memoria); la dimensione reale si ricontrolla dopo, perché
// la dichiarazione viene dal mittente.
func fetchMedia(m *Inbound, media any, maxMedia int, download func(context.Context, whatsmeow.DownloadableMessage) ([]byte, error)) {
	dl, ok := media.(whatsmeow.DownloadableMessage)
	if !ok {
		return
	}
	if sz, ok := media.(interface{ GetFileLength() uint64 }); ok && sz.GetFileLength() > uint64(maxMedia) {
		m.MediaError = fmt.Sprintf("media troppo grande (%d byte dichiarati)", sz.GetFileLength())
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	data, err := download(ctx, dl)
	cancel()
	switch {
	case err != nil:
		m.MediaError = err.Error()
	case len(data) > maxMedia:
		m.MediaError = fmt.Sprintf("media troppo grande (%d byte)", len(data))
	default:
		m.MediaB64 = base64.StdEncoding.EncodeToString(data)
	}
}

// ── WA ─────────────────────────────────────────────────────────────────────

func (b *Bridge) Status() Status {
	b.mu.Lock()
	st := Status{State: b.state, Since: b.since, Detail: b.detail, LastEvent: b.lastEvent}
	cli := b.cli
	b.mu.Unlock()
	if cli != nil {
		st.Connected = cli.IsConnected()
		st.LoggedIn = cli.IsLoggedIn()
		if cli.Store != nil && cli.Store.ID != nil {
			st.SelfJID = cli.Store.ID.ToNonAD().String()
			st.SelfLID = cli.Store.LID.ToNonAD().String()
		}
	}
	return st
}

func (b *Bridge) ready() (*whatsmeow.Client, error) {
	cli := b.client()
	if cli == nil || !cli.IsConnected() || !cli.IsLoggedIn() {
		return nil, ErrNotConnected
	}
	return cli, nil
}

func parseJID(s string) (types.JID, error) {
	j, err := types.ParseJID(strings.TrimSpace(s))
	if err != nil || j.User == "" {
		return types.JID{}, fmt.Errorf("invalid jid %q", s)
	}
	return j, nil
}

// LookupNumber asks WhatsApp whether `phone` (digits, E.164 without the plus
// or with it) has an account, and returns the JID to write to. A number that
// is not registered (a landline, a typo) is `ok=false`, never an error.
func (b *Bridge) LookupNumber(ctx context.Context, phone string) (string, bool, error) {
	cli, err := b.ready()
	if err != nil {
		return "", false, err
	}
	res, err := cli.IsOnWhatsApp(ctx, []string{"+" + phone})
	if err != nil {
		return "", false, err
	}
	for _, r := range res {
		if r.IsIn && r.JID.User != "" && r.JID.Server == types.DefaultUserServer {
			return r.JID.String(), true, nil
		}
	}
	return "", false, nil
}

func (b *Bridge) SendText(ctx context.Context, chat, text string, mentions []string) (string, error) {
	cli, err := b.ready()
	if err != nil {
		return "", err
	}
	to, err := parseJID(chat)
	if err != nil {
		return "", err
	}
	msg := &waE2E.Message{}
	if len(mentions) == 0 {
		msg.Conversation = proto.String(text)
	} else {
		msg.ExtendedTextMessage = &waE2E.ExtendedTextMessage{
			Text: proto.String(text),
			ContextInfo: &waE2E.ContextInfo{
				MentionedJID: mentions,
			},
		}
	}
	resp, err := cli.SendMessage(ctx, to, msg)
	if err != nil {
		return "", err
	}
	return resp.ID, nil
}

const (
	ffmpegTimeout   = 60 * time.Second
	ffmpegMaxOutput = 12000000 // bytes (-fs)
	ffmpegMaxSecs   = 600      // -t
)

// ffmpegArgs sono fissi: niente che arrivi dalla richiesta entra nella riga di comando.
func ffmpegArgs() []string {
	return []string{"-hide_banner", "-nostdin", "-loglevel", "error", "-protocol_whitelist", "pipe",
		"-i", "pipe:0", "-t", strconv.Itoa(ffmpegMaxSecs),
		"-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "32k", "-application", "voip",
		"-fs", strconv.Itoa(ffmpegMaxOutput), "-f", "ogg", "pipe:1"}
}

// toOggOpus converte qualunque audio (la TTS restituisce WAV) nel formato
// delle note vocali di WhatsApp: Ogg/Opus mono 48 kHz.
func toOggOpus(ctx context.Context, in []byte, mime string) ([]byte, error) {
	if strings.HasPrefix(mime, "audio/ogg") {
		return in, nil
	}
	// The bytes come from outside: ffmpeg probes the format on its own, and a crafted
	// playlist (hls/concat) could make it open file: or http: URLs. Only `pipe` is
	// allowed; no temp file, no user-controlled argument, bounded time and output.
	ctx, cancel := context.WithTimeout(ctx, ffmpegTimeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, "ffmpeg", ffmpegArgs()...)
	cmd.Stdin = bytes.NewReader(in)
	var out, errb bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &errb
	if err := cmd.Run(); err != nil {
		return nil, fmt.Errorf("ffmpeg: %v %s", err, strings.TrimSpace(errb.String()))
	}
	return out.Bytes(), nil
}

func (b *Bridge) SendAudio(ctx context.Context, chat string, audio []byte, mime string, seconds uint32) (string, error) {
	cli, err := b.ready()
	if err != nil {
		return "", err
	}
	to, err := parseJID(chat)
	if err != nil {
		return "", err
	}
	ogg, err := toOggOpus(ctx, audio, mime)
	if err != nil {
		return "", err
	}
	up, err := cli.Upload(ctx, ogg, whatsmeow.MediaAudio)
	if err != nil {
		return "", err
	}
	msg := &waE2E.Message{AudioMessage: &waE2E.AudioMessage{
		URL: proto.String(up.URL), DirectPath: proto.String(up.DirectPath), MediaKey: up.MediaKey,
		Mimetype: proto.String("audio/ogg; codecs=opus"), FileEncSHA256: up.FileEncSHA256,
		FileSHA256: up.FileSHA256, FileLength: proto.Uint64(up.FileLength),
		Seconds: proto.Uint32(seconds), PTT: proto.Bool(true),
	}}
	resp, err := cli.SendMessage(ctx, to, msg)
	if err != nil {
		return "", err
	}
	return resp.ID, nil
}

// SendImage manda un'immagine già controllata dall'API (PNG o JPEG) con la
// sua didascalia. Larghezza e altezza servono a WhatsApp per l'anteprima.
func (b *Bridge) SendImage(ctx context.Context, chat string, img []byte, mime, caption string) (string, error) {
	cli, err := b.ready()
	if err != nil {
		return "", err
	}
	to, err := parseJID(chat)
	if err != nil {
		return "", err
	}
	up, err := cli.Upload(ctx, img, whatsmeow.MediaImage)
	if err != nil {
		return "", err
	}
	im := &waE2E.ImageMessage{
		URL: proto.String(up.URL), DirectPath: proto.String(up.DirectPath), MediaKey: up.MediaKey,
		Mimetype: proto.String(mime), FileEncSHA256: up.FileEncSHA256, FileSHA256: up.FileSHA256,
		FileLength: proto.Uint64(up.FileLength),
	}
	if cfg, _, err := image.DecodeConfig(bytes.NewReader(img)); err == nil {
		im.Width, im.Height = proto.Uint32(uint32(cfg.Width)), proto.Uint32(uint32(cfg.Height))
	}
	if caption != "" {
		im.Caption = proto.String(caption)
	}
	resp, err := cli.SendMessage(ctx, to, &waE2E.Message{ImageMessage: im})
	if err != nil {
		return "", err
	}
	return resp.ID, nil
}

func (b *Bridge) Typing(ctx context.Context, chat string, on, audio bool) error {
	cli, err := b.ready()
	if err != nil {
		return err
	}
	to, err := parseJID(chat)
	if err != nil {
		return err
	}
	state, media := types.ChatPresencePaused, types.ChatPresenceMediaText
	if on {
		state = types.ChatPresenceComposing
	}
	if audio {
		media = types.ChatPresenceMediaAudio
	}
	return cli.SendChatPresence(ctx, to, state, media)
}

func (b *Bridge) MarkRead(ctx context.Context, chat, sender string, ids []string) error {
	cli, err := b.ready()
	if err != nil {
		return err
	}
	c, err := parseJID(chat)
	if err != nil {
		return err
	}
	var s types.JID
	if sender != "" {
		if s, err = parseJID(sender); err != nil {
			return err
		}
	}
	mids := make([]types.MessageID, len(ids))
	copy(mids, ids)
	return cli.MarkRead(ctx, mids, time.Now(), c, s)
}

// StartPairing apre una finestra di associazione (~160 s, limite di
// WhatsApp). Se c'era una sessione scollegata, si riparte da un dispositivo
// nuovo: le chiavi vecchie non valgono più.
func (b *Bridge) StartPairing(_ context.Context) error {
	cli := b.client()
	if cli != nil && cli.IsLoggedIn() {
		return errors.New("already paired and connected: nothing to do")
	}
	if b.Status().State == "pairing" {
		return nil
	}
	if cli != nil {
		cli.Disconnect()
	}
	if cli == nil || cli.Store.ID != nil {
		b.newClient(b.container.NewDevice())
		cli = b.client()
	}
	// Il canale va chiesto con un contesto che vive quanto la finestra, non
	// quanto la richiesta HTTP.
	qrc, err := cli.GetQRChannel(context.Background())
	if err != nil {
		return err
	}
	if err := cli.Connect(); err != nil {
		return err
	}
	b.setState("pairing", "finestra aperta (~160 s)")
	go func() {
		for item := range qrc {
			switch item.Event {
			case "code":
				b.mu.Lock()
				b.qr = item.Code
				b.mu.Unlock()
			case "success":
				b.mu.Lock()
				b.qr = ""
				b.mu.Unlock()
				log.Printf("associazione completata")
			default:
				b.mu.Lock()
				b.qr = ""
				b.mu.Unlock()
				if !cli.IsLoggedIn() {
					b.setState("logged_out", "finestra di associazione chiusa: "+item.Event)
				}
			}
		}
	}()
	return nil
}

func (b *Bridge) CurrentQR() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.qr
}

// PairCode chiede a WhatsApp un codice di 8 caratteri da digitare sul
// telefono primario (Dispositivi collegati → Collega con numero di telefono).
func (b *Bridge) PairCode(ctx context.Context, phone string) (string, error) {
	if err := b.StartPairing(ctx); err != nil {
		return "", err
	}
	// PairPhone va chiamato dopo il primo QR (connessione pronta).
	deadline := time.Now().Add(15 * time.Second)
	for b.CurrentQR() == "" {
		if time.Now().After(deadline) {
			return "", errors.New("pairing window did not open in time")
		}
		time.Sleep(200 * time.Millisecond)
	}
	return b.client().PairPhone(ctx, phone, true, whatsmeow.PairClientChrome, "Chrome (Linux)")
}

func (b *Bridge) Close() {
	if cli := b.client(); cli != nil {
		cli.Disconnect()
	}
}

// hardenSessionFiles: session.db holds the keys of the linked device (whoever
// reads it can impersonate the number). The process umask is already 077 (main),
// so new files are 0600; this fixes those left by an older run (db, -wal, -shm).
func hardenSessionFiles(dbPath string) {
	for _, sfx := range []string{"", "-wal", "-shm", "-journal"} {
		if err := os.Chmod(dbPath+sfx, 0o600); err != nil && !os.IsNotExist(err) {
			log.Printf("session store: chmod %s: %v", filepath.Base(dbPath+sfx), err)
		}
	}
}
