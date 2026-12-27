// SPDX-License-Identifier: MPL-2.0
package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/proto/waSyncAction"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
	"google.golang.org/protobuf/proto"
)

var (
	selfPN  = types.NewJID("15550001234", types.DefaultUserServer)
	selfLID = types.NewJID("111222333", types.HiddenUserServer)
	alice   = types.NewJID("33600000001", types.DefaultUserServer)
	group   = types.NewJID("120363000000000001", types.GroupServer)
)

func msgEvt(chat, sender types.JID, m *waE2E.Message) *events.Message {
	return &events.Message{Info: types.MessageInfo{
		MessageSource: types.MessageSource{Chat: chat, Sender: sender, IsGroup: chat.Server == types.GroupServer},
		ID:            "ABC", Timestamp: time.Unix(1700000000, 0), PushName: "Alice",
	}, Message: m}
}

func TestFromEventText(t *testing.T) {
	m, media := FromEvent(msgEvt(alice, alice, &waE2E.Message{Conversation: proto.String(" ciao ")}), nil)
	if m.Kind != "text" || m.Text != "ciao" || m.IsGroup || media != nil || m.Chat != "33600000001@s.whatsapp.net" {
		t.Fatalf("unexpected %+v", m)
	}
}

func TestFromEventMentionAndReply(t *testing.T) {
	ev := msgEvt(group, alice, &waE2E.Message{ExtendedTextMessage: &waE2E.ExtendedTextMessage{
		Text: proto.String("@111222333 accendi la luce"),
		ContextInfo: &waE2E.ContextInfo{
			MentionedJID: []string{"111222333@lid"},
		}}})
	m, _ := FromEvent(ev, []types.JID{selfPN, selfLID})
	if !m.IsGroup || !m.MentionsMe || m.ReplyToMe {
		t.Fatalf("mention not detected: %+v", m)
	}
	ev2 := msgEvt(group, alice, &waE2E.Message{ExtendedTextMessage: &waE2E.ExtendedTextMessage{
		Text: proto.String("e domani?"),
		ContextInfo: &waE2E.ContextInfo{Participant: proto.String("15550001234@s.whatsapp.net"),
			QuotedMessage: &waE2E.Message{Conversation: proto.String("Domani piove.")}}}})
	m2, _ := FromEvent(ev2, []types.JID{selfPN, selfLID})
	if m2.MentionsMe || !m2.ReplyToMe || m2.QuotedText != "Domani piove." {
		t.Fatalf("reply not detected: %+v", m2)
	}
	// menzione di un altro: niente
	ev3 := msgEvt(group, alice, &waE2E.Message{ExtendedTextMessage: &waE2E.ExtendedTextMessage{
		Text: proto.String("@Bob"), ContextInfo: &waE2E.ContextInfo{MentionedJID: []string{"33600000002@s.whatsapp.net"}}}})
	if m3, _ := FromEvent(ev3, []types.JID{selfPN, selfLID}); m3.MentionsMe {
		t.Fatal("false positive mention")
	}
}

func TestFromEventVoiceNote(t *testing.T) {
	ev := msgEvt(alice, alice, &waE2E.Message{AudioMessage: &waE2E.AudioMessage{
		PTT: proto.Bool(true), Seconds: proto.Uint32(7), Mimetype: proto.String("audio/ogg; codecs=opus")}})
	m, media := FromEvent(ev, nil)
	if m.Kind != "audio" || !m.PTT || m.Seconds != 7 || media == nil {
		t.Fatalf("voice note: %+v", m)
	}
}

func TestSkip(t *testing.T) {
	own := msgEvt(alice, alice, &waE2E.Message{Conversation: proto.String("x")})
	own.Info.IsFromMe = true
	status := msgEvt(types.StatusBroadcastJID, alice, &waE2E.Message{Conversation: proto.String("x")})
	if !Skip(own) || !Skip(status) || Skip(msgEvt(alice, alice, &waE2E.Message{Conversation: proto.String("x")})) {
		t.Fatal("skip rules")
	}
}

func TestQueueAckAndLongPoll(t *testing.T) {
	q := NewQueue(3)
	q.Push(Inbound{ID: "a"})
	q.Push(Inbound{ID: "b"})
	got := q.Wait(context.Background(), 0, time.Millisecond)
	if len(got) != 2 || got[0].Seq != 1 {
		t.Fatalf("got %+v", got)
	}
	// ack del primo: resta il secondo
	if got = q.Wait(context.Background(), 1, time.Millisecond); len(got) != 1 || got[0].ID != "b" {
		t.Fatalf("after ack %+v", got)
	}
	// long-poll: si sveglia quando arriva un messaggio
	done := make(chan []Inbound)
	go func() { done <- q.Wait(context.Background(), 2, 2*time.Second) }()
	time.Sleep(50 * time.Millisecond)
	q.Push(Inbound{ID: "c"})
	select {
	case got = <-done:
		if len(got) != 1 || got[0].ID != "c" {
			t.Fatalf("long poll %+v", got)
		}
	case <-time.After(time.Second):
		t.Fatal("long poll did not wake up")
	}
	// limite: i più vecchi si perdono e si contano
	for i := 0; i < 5; i++ {
		q.Push(Inbound{})
	}
	if p, d, _ := q.Stats(); p != 3 || d == 0 {
		t.Fatalf("bound: pending=%d dropped=%d", p, d)
	}
}

// B4: dopo un riavvio del bridge il contatore riparte da 0; l'`after` del
// processo precedente non deve confermare (= scartare) i messaggi nuovi.
func TestQueueAfterFromPreviousBoot(t *testing.T) {
	q := NewQueue(10)
	q.Push(Inbound{ID: "a"})
	q.Push(Inbound{ID: "b"})
	if got := q.Wait(context.Background(), 40, time.Millisecond); len(got) != 2 {
		t.Fatalf("after beyond the counter must ack nothing, got %+v", got)
	}
	if got := q.Wait(context.Background(), 1, time.Millisecond); len(got) != 1 || got[0].ID != "b" {
		t.Fatalf("normal ack %+v", got)
	}
	if q.Boot() == "" || q.Boot() == NewQueue(1).Boot() {
		t.Fatal("boot must be set and differ between processes")
	}
}

func TestAPIMessagesBoot(t *testing.T) {
	q := NewQueue(10)
	h := (&API{wa: &fakeWA{st: Status{State: "connected"}}, queue: q, token: testToken}).Handler()
	for i := 0; i < 3; i++ {
		q.Push(Inbound{})
	}
	var body struct {
		Messages []Inbound `json:"messages"`
		Boot     string    `json:"boot"`
	}
	// same boot: after=2 acknowledges 1 and 2
	rr := do(t, h, "GET", "/messages?wait=0&after=2&boot="+q.Boot(), testToken, nil)
	_ = json.Unmarshal(rr.Body.Bytes(), &body)
	if len(body.Messages) != 1 || body.Boot != q.Boot() {
		t.Fatalf("same boot: %d %+v", rr.Code, body)
	}
	// another boot: `after` is ignored, nothing more is acknowledged
	rr = do(t, h, "GET", "/messages?wait=0&after=3&boot=previous", testToken, nil)
	_ = json.Unmarshal(rr.Body.Bytes(), &body)
	if len(body.Messages) != 1 || body.Messages[0].Seq != 3 {
		t.Fatalf("other boot: %+v", body)
	}
}

type fakeWA struct {
	st         Status
	sent       []string
	mentions   [][]string
	images     []string
	parts      []Participant
	partsErr   error
	partsCalls int
	onWA       map[string]string // digits -> jid; absent = not on WhatsApp
	lookups    []string
}

func (f *fakeWA) LookupNumber(_ context.Context, phone string) (string, bool, error) {
	if f.st.State != "connected" {
		return "", false, ErrNotConnected
	}
	f.lookups = append(f.lookups, phone)
	j, ok := f.onWA[phone]
	return j, ok, nil
}

func (f *fakeWA) Status() Status { return f.st }
func (f *fakeWA) SendText(_ context.Context, chat, text string, mentions []string) (string, error) {
	if f.st.State != "connected" {
		return "", ErrNotConnected
	}
	f.sent = append(f.sent, chat+"|"+text)
	f.mentions = append(f.mentions, mentions)
	return "ID1", nil
}
func (f *fakeWA) SendAudio(context.Context, string, []byte, string, uint32) (string, error) {
	return "ID2", nil
}
func (f *fakeWA) SendImage(_ context.Context, chat string, img []byte, mime, caption string) (string, error) {
	if f.st.State != "connected" {
		return "", ErrNotConnected
	}
	f.images = append(f.images, chat+"|"+mime+"|"+caption)
	return "ID3", nil
}
func (f *fakeWA) Typing(context.Context, string, bool, bool) error         { return nil }
func (f *fakeWA) MarkRead(context.Context, string, string, []string) error { return nil }
func (f *fakeWA) SetArchived(context.Context, string, bool) error          { return nil }
func (f *fakeWA) StartPairing(context.Context) error                       { return nil }
func (f *fakeWA) PairCode(context.Context, string) (string, error)         { return "ABCD-1234", nil }
func (f *fakeWA) CurrentQR() string                                        { return "" }
func (f *fakeWA) Participants(ctx context.Context, chat string) ([]Participant, error) {
	f.partsCalls++
	if f.st.State != "connected" {
		return nil, ErrNotConnected
	}
	return f.parts, f.partsErr
}

func do(t *testing.T, h http.Handler, method, path, tok string, body any) *httptest.ResponseRecorder {
	var raw []byte
	if body != nil {
		raw, _ = json.Marshal(body)
	}
	req := httptest.NewRequest(method, path, bytes.NewReader(raw))
	if tok != "" {
		req.Header.Set("Authorization", "Bearer "+tok)
	}
	rr := httptest.NewRecorder()
	h.ServeHTTP(rr, req)
	return rr
}

// testToken è un valore finto per il server di prova.
const testToken = "test-token-not-a-secret" // gitleaks:allow

func TestAPIAuthAndSend(t *testing.T) {
	f := &fakeWA{st: Status{State: "connected"}}
	h := (&API{wa: f, queue: NewQueue(10), token: testToken}).Handler()
	if rr := do(t, h, "GET", "/health", "", nil); rr.Code != 200 {
		t.Fatalf("health %d", rr.Code)
	}
	if rr := do(t, h, "POST", "/send", "", map[string]string{"chat": "x@s.whatsapp.net", "text": "hi"}); rr.Code != 401 {
		t.Fatalf("no auth must be 401, got %d", rr.Code)
	}
	if rr := do(t, h, "POST", "/send", "wrong-token-wrong!", map[string]string{"chat": "x@s.whatsapp.net", "text": "hi"}); rr.Code != 401 {
		t.Fatalf("wrong token must be 401, got %d", rr.Code)
	}
	if rr := do(t, h, "POST", "/send", testToken, map[string]string{"chat": "x@s.whatsapp.net", "text": "hi"}); rr.Code != 200 || len(f.sent) != 1 {
		t.Fatalf("send %d %v", rr.Code, f.sent)
	}
	f.st.State = "logged_out"
	if rr := do(t, h, "POST", "/send", testToken, map[string]string{"chat": "x@s.whatsapp.net", "text": "hi"}); rr.Code != 503 {
		t.Fatalf("send while logged out must be 503, got %d", rr.Code)
	}
	rr := do(t, h, "GET", "/health", "", nil)
	var hv map[string]any
	_ = json.Unmarshal(rr.Body.Bytes(), &hv)
	if hv["state"] != "logged_out" {
		t.Fatalf("health state %v", hv)
	}
}

func TestAlerterRateLimitAndNtfy(t *testing.T) {
	var hits int32
	var title, auth string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		atomic.AddInt32(&hits, 1)
		title, auth = r.Header.Get("Title"), r.Header.Get("Authorization")
	}))
	defer srv.Close()
	a := NewAlerter(srv.URL, "tk", time.Hour)
	if !a.Alert("logged_out", "WhatsApp scollegato", "x") || a.Alert("logged_out", "WhatsApp scollegato", "x") {
		t.Fatal("rate limit")
	}
	a.Clear("logged_out")
	a.Alert("logged_out", "WhatsApp scollegato", "x")
	if atomic.LoadInt32(&hits) != 2 || title != "WhatsApp scollegato" || auth != "Bearer tk" {
		t.Fatalf("hits=%d title=%q auth=%q", hits, title, auth)
	}
}

// 21/10: il primo Connect fallito (timeout TLS) non veniva mai ritentato.
func TestRetryConnectUntilSuccess(t *testing.T) {
	oldFirst, oldMax := retryFirst, retryMax
	retryFirst, retryMax = time.Millisecond, 4*time.Millisecond
	defer func() { retryFirst, retryMax = oldFirst, oldMax }()
	b := &Bridge{alerter: NewAlerter("", "", time.Hour), state: "disconnected"}
	calls := 0
	done := make(chan struct{})
	go func() {
		b.retryConnect(context.Background(), func() error {
			calls++
			if calls < 3 {
				return errors.New("TLS handshake timeout")
			}
			return nil
		})
		close(done)
	}()
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("retryConnect non si ferma dopo il collegamento riuscito")
	}
	if calls != 3 {
		t.Fatalf("tentativi = %d, attesi 3", calls)
	}
}

func TestRetryConnectStopsWhenStateChanges(t *testing.T) {
	oldFirst := retryFirst
	retryFirst = time.Millisecond
	defer func() { retryFirst = oldFirst }()
	b := &Bridge{alerter: NewAlerter("", "", time.Hour), state: "pairing"}
	calls := 0
	b.retryConnect(context.Background(), func() error { calls++; return nil })
	if calls != 0 {
		t.Fatalf("con l'associazione aperta non si ritenta (tentativi = %d)", calls)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	b.state = "disconnected"
	b.retryConnect(ctx, func() error { calls++; return nil })
	if calls != 0 {
		t.Fatalf("a contesto chiuso non si ritenta (tentativi = %d)", calls)
	}
}

// pngBytes: un PNG vero da 1×1 (intestazione e IDAT minimi).
var pngBytes, _ = base64.StdEncoding.DecodeString(
	"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")

func TestAPISendImage(t *testing.T) {
	f := &fakeWA{st: Status{State: "connected"}}
	h := (&API{wa: f, queue: NewQueue(10), token: testToken}).Handler()
	img := base64.StdEncoding.EncodeToString(pngBytes)
	body := map[string]string{"chat": "x@s.whatsapp.net", "image_b64": img, "caption": " Spese di ottobre "}
	if rr := do(t, h, "POST", "/send-image", "", body); rr.Code != 401 {
		t.Fatalf("no auth must be 401, got %d", rr.Code)
	}
	if rr := do(t, h, "POST", "/send-image", testToken, body); rr.Code != 200 || len(f.images) != 1 ||
		f.images[0] != "x@s.whatsapp.net|image/png|Spese di ottobre" {
		t.Fatalf("send image %d %v", rr.Code, f.images)
	}
	bad := []map[string]string{
		{"chat": "x@s.whatsapp.net"},
		{"chat": "x@s.whatsapp.net", "image_b64": "%%%"},
		{"chat": "x@s.whatsapp.net", "image_b64": base64.StdEncoding.EncodeToString([]byte("<html>ciao</html>"))},
		{"image_b64": img},
	}
	for _, b := range bad {
		if rr := do(t, h, "POST", "/send-image", testToken, b); rr.Code != 422 {
			t.Fatalf("%v must be 422, got %d", b, rr.Code)
		}
	}
	big := append(append([]byte{}, pngBytes...), make([]byte, maxImage)...)
	if rr := do(t, h, "POST", "/send-image", testToken,
		map[string]string{"chat": "x@s.whatsapp.net", "image_b64": base64.StdEncoding.EncodeToString(big)}); rr.Code != 413 {
		t.Fatalf("too large must be 413, got %d", rr.Code)
	}
	long := map[string]string{"chat": "x@s.whatsapp.net", "image_b64": img, "caption": strings.Repeat("è", 2000)}
	if rr := do(t, h, "POST", "/send-image", testToken, long); rr.Code != 200 ||
		len([]rune(strings.SplitN(f.images[1], "|", 3)[2])) != maxCaption {
		t.Fatalf("long caption %d", rr.Code)
	}
	f.st.State = "logged_out"
	if rr := do(t, h, "POST", "/send-image", testToken, body); rr.Code != 503 {
		t.Fatalf("send image while logged out must be 503, got %d", rr.Code)
	}
}

func TestMentionedInText(t *testing.T) {
	if !mentionedInText("@111 ciao", "111") {
		t.Fatal("@111 ciao should match user 111")
	}
	if mentionedInText("@1112", "111") {
		t.Fatal("@1112 should not match user 111")
	}
	if mentionedInText("ciao", "111") {
		t.Fatal("ciao should not match user 111")
	}
	if !mentionedInText("@111,", "111") {
		t.Fatal("@111, should match user 111")
	}
	if !mentionedInText("x @222 e @111", "111") {
		t.Fatal("x @222 e @111 should match user 111")
	}
}

func TestFilterMentions(t *testing.T) {
	parts := []Participant{
		{JID: "33600000001@s.whatsapp.net"},
		{JID: "111@lid", Phone: "33600000002@s.whatsapp.net", LID: "111@lid"},
		{JID: "999@lid", Self: true},
	}
	text := "@33600000001 e @111 e @999"
	mentions := []string{"33600000001@s.whatsapp.net", "111:5@lid", "999@lid", "33600000009@s.whatsapp.net", "111@lid", "bad"}
	result := FilterMentions(text, mentions, parts)
	if len(result) != 2 || result[0] != "33600000001@s.whatsapp.net" || result[1] != "111@lid" {
		t.Fatalf("FilterMentions failed: got %v", result)
	}

	// Menzione col phone del partecipante LID con testo "@33600000002"
	text2 := "@33600000002"
	result2 := FilterMentions(text2, []string{"33600000002@s.whatsapp.net"}, parts)
	if len(result2) != 1 || result2[0] != "33600000002@s.whatsapp.net" {
		t.Fatalf("should find participant by phone: got %v", result2)
	}

	// Menzione col token non in testo
	text3 := "@111"
	result3 := FilterMentions(text3, []string{"33600000002@s.whatsapp.net"}, parts)
	if len(result3) != 0 {
		t.Fatalf("should drop mention not in text: got %v", result3)
	}
}

func TestAPISendMentions(t *testing.T) {
	f := &fakeWA{
		st: Status{State: "connected"},
		parts: []Participant{
			{JID: "33600000001@s.whatsapp.net"},
			{JID: "33600000002@s.whatsapp.net"},
		},
	}
	h := (&API{wa: f, queue: NewQueue(10), token: testToken}).Handler()
	var rr *httptest.ResponseRecorder
	var resp struct {
		ID       string   `json:"id"`
		Mentions []string `json:"mentions"`
	}

	// Group chat con mentions
	body := map[string]any{
		"chat":     "120363000000000001@g.us",
		"text":     "@33600000001 hello",
		"mentions": []string{"33600000001@s.whatsapp.net"},
	}
	rr = do(t, h, "POST", "/send", testToken, body)
	if rr.Code != 200 {
		t.Fatalf("send with mentions %d", rr.Code)
	}
	_ = json.Unmarshal(rr.Body.Bytes(), &resp)
	if len(resp.Mentions) != 1 || resp.Mentions[0] != "33600000001@s.whatsapp.net" {
		t.Fatalf("response mentions: %v", resp.Mentions)
	}
	if len(f.mentions) != 1 || len(f.mentions[0]) != 1 {
		t.Fatalf("fake received mentions: %v", f.mentions)
	}

	// DM chat con mentions (ignorate)
	f.mentions = [][]string{}
	f.partsCalls = 0
	body2 := map[string]any{
		"chat":     "33600000001@s.whatsapp.net",
		"text":     "hello",
		"mentions": []string{"33600000002@s.whatsapp.net"},
	}
	rr = do(t, h, "POST", "/send", testToken, body2)
	if rr.Code != 200 {
		t.Fatalf("send to DM %d", rr.Code)
	}
	_ = json.Unmarshal(rr.Body.Bytes(), &resp)
	if len(resp.Mentions) != 0 {
		t.Fatalf("DM should have empty mentions: %v", resp.Mentions)
	}
	if f.partsCalls != 0 {
		t.Fatalf("Participants should not be called for DM")
	}

	// partsErr set
	f.partsErr = errors.New("group error")
	f.mentions = [][]string{}
	rr = do(t, h, "POST", "/send", testToken, body)
	if rr.Code != 200 {
		t.Fatalf("send with error %d", rr.Code)
	}
	_ = json.Unmarshal(rr.Body.Bytes(), &resp)
	if len(resp.Mentions) != 0 {
		t.Fatalf("should have empty mentions on error: %v", resp.Mentions)
	}
	if len(f.mentions[0]) != 0 {
		t.Fatalf("fake should receive empty mentions on error: %v", f.mentions[0])
	}

	// Send without mentions
	f.mentions = [][]string{}
	f.partsCalls = 0
	f.partsErr = nil
	body3 := map[string]any{
		"chat": "120363000000000001@g.us",
		"text": "hello",
	}
	rr = do(t, h, "POST", "/send", testToken, body3)
	if rr.Code != 200 {
		t.Fatalf("send without mentions %d", rr.Code)
	}
	if f.partsCalls != 0 {
		t.Fatalf("Participants should not be called when mentions empty")
	}
}

func TestAPIGroupParticipants(t *testing.T) {
	parts := []Participant{
		{JID: "33600000001@s.whatsapp.net", Name: "Alice"},
		{JID: "33600000002@s.whatsapp.net", Name: "Bob"},
	}
	f := &fakeWA{st: Status{State: "connected"}, parts: parts}
	h := (&API{wa: f, queue: NewQueue(10), token: testToken}).Handler()
	var rr *httptest.ResponseRecorder

	// Valid group request
	rr = do(t, h, "GET", "/groups/participants?chat=120363000000000001@g.us", testToken, nil)
	if rr.Code != 200 {
		t.Fatalf("valid request %d", rr.Code)
	}
	var resp struct {
		Participants []Participant `json:"participants"`
	}
	_ = json.Unmarshal(rr.Body.Bytes(), &resp)
	if len(resp.Participants) != 2 {
		t.Fatalf("participants count: %d", len(resp.Participants))
	}

	// DM chat request
	rr = do(t, h, "GET", "/groups/participants?chat=33600000001@s.whatsapp.net", testToken, nil)
	if rr.Code != 422 {
		t.Fatalf("DM should be 422, got %d", rr.Code)
	}

	// No auth
	rr = do(t, h, "GET", "/groups/participants?chat=120363000000000001@g.us", "", nil)
	if rr.Code != 401 {
		t.Fatalf("no auth should be 401, got %d", rr.Code)
	}

	// Logged out
	f.st.State = "logged_out"
	rr = do(t, h, "GET", "/groups/participants?chat=120363000000000001@g.us", testToken, nil)
	if rr.Code != 503 {
		t.Fatalf("logged out should be 503, got %d", rr.Code)
	}
}

// I media in coda hanno un budget in byte: oltre, i più vecchi perdono il
// payload (resta il messaggio, con media_error) invece di far crescere la
// memoria fino al mem_limit del container.
func TestQueueMediaByteBudget(t *testing.T) {
	q := NewQueue(500)
	payload := strings.Repeat("A", 1<<20) // 1 MiB di base64
	for i := 0; i < 100; i++ {
		q.Push(Inbound{ID: "m", Kind: "image", MediaB64: payload})
	}
	held := 0
	q.mu.Lock()
	for _, m := range q.items {
		held += len(m.MediaB64)
	}
	n := len(q.items)
	last := q.items[len(q.items)-1]
	first := q.items[0]
	q.mu.Unlock()
	if n != 100 {
		t.Fatalf("i messaggi devono restare tutti: %d", n)
	}
	if held > 64<<20 {
		t.Fatalf("coda trattiene %d byte di media", held)
	}
	if last.MediaB64 == "" {
		t.Fatal("il più recente deve conservare il media")
	}
	if first.MediaB64 != "" || first.MediaError == "" {
		t.Fatalf("il più vecchio deve perdere il payload con un errore: %+v", first.MediaError)
	}
}

func TestArchiveEventBecomesAnInboundOfKindArchive(t *testing.T) {
	b := &Bridge{queue: NewQueue(10)}
	chat := types.NewJID("33612345678", types.DefaultUserServer)
	b.onArchive(&events.Archive{JID: chat, Timestamp: time.Unix(1700000000, 0),
		Action: &waSyncAction.ArchiveChatAction{Archived: proto.Bool(true)}})
	items := b.queue.Wait(context.Background(), 0, time.Millisecond)
	if len(items) != 1 || items[0].Kind != "archive" || items[0].Chat != chat.String() || items[0].Archived == nil || !*items[0].Archived {
		t.Fatalf("unexpected: %+v", items)
	}
}

func TestAPISendToNumber(t *testing.T) {
	f := &fakeWA{st: Status{State: "connected"}, onWA: map[string]string{"447700900123": "nova@s.whatsapp.net"}}
	h := (&API{wa: f, queue: NewQueue(10), token: testToken}).Handler()
	body := map[string]string{"phone": "+447700900123", "text": "hello"}
	if rr := do(t, h, "POST", "/send-to-number", "", body); rr.Code != 401 {
		t.Fatalf("no auth must be 401, got %d", rr.Code)
	}
	if rr := do(t, h, "POST", "/send-to-number", testToken, body); rr.Code != 200 || len(f.sent) != 1 || f.sent[0] != "nova@s.whatsapp.net|hello" {
		t.Fatalf("send %d %v", rr.Code, f.sent)
	}
	// not on WhatsApp: 404 and nothing sent
	if rr := do(t, h, "POST", "/send-to-number", testToken, map[string]string{"phone": "+447700900999", "text": "x"}); rr.Code != 404 || len(f.sent) != 1 {
		t.Fatalf("not on whatsapp %d %v", rr.Code, f.sent)
	}
	// recipient shape is strict: no JIDs, no groups, no bare or spaced numbers
	for _, bad := range []string{"123456@g.us", "nova@s.whatsapp.net", "447700900123", "+44 7700 900123", "+0447700900123", "+1234567", "+4477009001234567", "+44abc", ""} {
		if rr := do(t, h, "POST", "/send-to-number", testToken, map[string]string{"phone": bad, "text": "x"}); rr.Code != 422 {
			t.Fatalf("recipient %q must be 422, got %d", bad, rr.Code)
		}
	}
	if rr := do(t, h, "POST", "/send-to-number", testToken, map[string]string{"phone": "+447700900123", "text": "  "}); rr.Code != 422 {
		t.Fatalf("empty text must be 422, got %d", rr.Code)
	}
	if rr := do(t, h, "POST", "/send-to-number", testToken, map[string]string{"phone": "+447700900123", "text": strings.Repeat("a", 4001)}); rr.Code != 422 {
		t.Fatalf("too long must be 422, got %d", rr.Code)
	}
	if len(f.sent) != 1 {
		t.Fatalf("rejected requests must not send: %v", f.sent)
	}
	f.st.State = "logged_out"
	if rr := do(t, h, "POST", "/send-to-number", testToken, body); rr.Code != 503 {
		t.Fatalf("logged out must be 503, got %d", rr.Code)
	}
}

func TestAPILookupNumber(t *testing.T) {
	f := &fakeWA{st: Status{State: "connected"}, onWA: map[string]string{"447700900123": "nova@s.whatsapp.net"}}
	h := (&API{wa: f, queue: NewQueue(10), token: testToken}).Handler()
	if rr := do(t, h, "POST", "/lookup-number", "", map[string]string{"phone": "+447700900123"}); rr.Code != 401 {
		t.Fatalf("no auth must be 401, got %d", rr.Code)
	}
	rr := do(t, h, "POST", "/lookup-number", testToken, map[string]string{"phone": "+447700900123"})
	if rr.Code != 200 || !strings.Contains(rr.Body.String(), `"on_whatsapp":true`) {
		t.Fatalf("lookup %d %s", rr.Code, rr.Body.String())
	}
	rr = do(t, h, "POST", "/lookup-number", testToken, map[string]string{"phone": "+447700900999"})
	if rr.Code != 200 || !strings.Contains(rr.Body.String(), `"on_whatsapp":false`) {
		t.Fatalf("lookup %d %s", rr.Code, rr.Body.String())
	}
	if rr := do(t, h, "POST", "/lookup-number", testToken, map[string]string{"phone": "bad"}); rr.Code != 422 {
		t.Fatalf("bad phone must be 422, got %d", rr.Code)
	}
	if len(f.sent) != 0 {
		t.Fatalf("lookup must never send: %v", f.sent)
	}
}
