// SPDX-License-Identifier: AGPL-3.0-only
package main

import (
	"strings"

	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
)

// Inbound è il messaggio come lo vede brain-assist (contratto JSON di
// GET /messages, descritto in docs/brain-assist/SPEC.md §7).
type Inbound struct {
	Seq        int64    `json:"seq"`
	ID         string   `json:"id"`
	Chat       string   `json:"chat"`
	Sender     string   `json:"sender"`
	SenderAlt  string   `json:"sender_alt,omitempty"`
	IsGroup    bool     `json:"is_group"`
	PushName   string   `json:"push_name,omitempty"`
	Timestamp  int64    `json:"timestamp"`
	Kind       string   `json:"kind"` // text | audio | image | other | archive
	Text       string   `json:"text,omitempty"`
	Mentioned  []string `json:"mentioned,omitempty"`
	MentionsMe bool     `json:"mentions_me"`
	ReplyToMe  bool     `json:"reply_to_me"`
	QuotedText string   `json:"quoted_text,omitempty"`
	PTT        bool     `json:"ptt,omitempty"`
	Seconds    uint32   `json:"seconds,omitempty"`
	MediaMime  string   `json:"media_mime,omitempty"`
	MediaB64   string   `json:"media_b64,omitempty"`
	MediaError string   `json:"media_error,omitempty"`
	// Archived is set only on Kind "archive": the chat was archived (true) or unarchived (false) on another device.
	Archived *bool `json:"archived,omitempty"`
}

// Skip dice se un evento non deve arrivare a brain-assist: messaggi nostri,
// stati, liste broadcast, canali (newsletter).
func Skip(evt *events.Message) bool {
	if evt == nil || evt.Message == nil || evt.Info.IsFromMe {
		return true
	}
	c := evt.Info.Chat
	if c.Server == types.BroadcastServer || c.Server == types.NewsletterServer {
		return true
	}
	return false
}

func sameUser(a string, self []types.JID) bool {
	j, err := types.ParseJID(a)
	if err != nil || j.User == "" {
		return false
	}
	for _, s := range self {
		if s.User != "" && s.User == j.User && s.Server == j.ToNonAD().Server {
			return true
		}
	}
	return false
}

func quotedText(q *waE2E.Message) string {
	if q == nil {
		return ""
	}
	if t := q.GetConversation(); t != "" {
		return t
	}
	if t := q.GetExtendedTextMessage().GetText(); t != "" {
		return t
	}
	return q.GetImageMessage().GetCaption()
}

// FromEvent converte un evento whatsmeow nel contratto Inbound (senza i byte
// dei media: li scarica il chiamante, che ha il client). `self` sono il JID
// e il LID del numero di ERI: servono a riconoscere menzioni e risposte.
// Restituisce anche il messaggio da scaricare, se c'è.
func FromEvent(evt *events.Message, self []types.JID) (Inbound, any) {
	info := evt.Info
	m := Inbound{
		ID: info.ID, Chat: info.Chat.ToNonAD().String(), Sender: info.Sender.ToNonAD().String(),
		IsGroup: info.IsGroup, PushName: info.PushName, Timestamp: info.Timestamp.Unix(), Kind: "other",
	}
	if !info.SenderAlt.IsEmpty() {
		m.SenderAlt = info.SenderAlt.ToNonAD().String()
	}
	msg := evt.Message
	var ci *waE2E.ContextInfo
	var media any
	switch {
	case msg.GetConversation() != "":
		m.Kind, m.Text = "text", msg.GetConversation()
	case msg.GetExtendedTextMessage() != nil:
		et := msg.GetExtendedTextMessage()
		m.Kind, m.Text, ci = "text", et.GetText(), et.GetContextInfo()
	case msg.GetAudioMessage() != nil:
		a := msg.GetAudioMessage()
		m.Kind, m.PTT, m.Seconds, m.MediaMime, ci = "audio", a.GetPTT(), a.GetSeconds(), a.GetMimetype(), a.GetContextInfo()
		media = a
	case msg.GetImageMessage() != nil:
		im := msg.GetImageMessage()
		m.Kind, m.Text, m.MediaMime, ci = "image", im.GetCaption(), im.GetMimetype(), im.GetContextInfo()
		media = im
	case msg.GetVideoMessage() != nil:
		m.Text, ci = msg.GetVideoMessage().GetCaption(), msg.GetVideoMessage().GetContextInfo()
	case msg.GetDocumentMessage() != nil:
		m.Text, ci = msg.GetDocumentMessage().GetCaption(), msg.GetDocumentMessage().GetContextInfo()
	}
	if ci != nil {
		m.Mentioned = ci.GetMentionedJID()
		for _, j := range m.Mentioned {
			if sameUser(j, self) {
				m.MentionsMe = true
			}
		}
		if p := ci.GetParticipant(); p != "" && sameUser(p, self) {
			m.ReplyToMe = true
		}
		m.QuotedText = truncate(quotedText(ci.GetQuotedMessage()), 500)
	}
	m.Text = strings.TrimSpace(m.Text)
	return m, media
}

func truncate(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n-1]) + "…"
}
