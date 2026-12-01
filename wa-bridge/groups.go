// SPDX-License-Identifier: AGPL-3.0-only
package main

import (
	"context"
	"fmt"
	"strings"
	"time"

	"go.mau.fi/whatsmeow/types"
)

// Participant è un membro del gruppo.
type Participant struct {
	JID   string `json:"jid"`             // primary JID: ToNonAD().String()
	Phone string `json:"phone,omitempty"` // xxx@s.whatsapp.net se noto
	LID   string `json:"lid,omitempty"`   // xxx@lid se noto
	Name  string `json:"name,omitempty"`  // nome da store contatti di ERI
	Self  bool   `json:"self,omitempty"`  // account di ERI
}

type cachedGroup struct {
	at    time.Time
	parts []Participant
}

// mentionedInText controlla se text contiene "@"+user in posizione dove il byte
// dopo non è una cifra ASCII (così "@123" non corrisponde dentro "@1234").
func mentionedInText(text, user string) bool {
	prefix := "@" + user
	pos := 0
	for {
		idx := strings.Index(text[pos:], prefix)
		if idx < 0 {
			return false
		}
		pos += idx
		endPos := pos + len(prefix)
		if endPos >= len(text) || text[endPos] < '0' || text[endPos] > '9' {
			return true
		}
		pos = endPos
	}
}

// FilterMentions filtra le menzioni contro i partecipanti del gruppo.
// Per ogni menzione: parse con types.ParseJID; skip on error o User vuoto;
// normalizza a ToNonAD().String(); trova partecipante con JID==n, Phone==n, o LID==n;
// skip se nessuno trovato; skip se mentionedInText ritorna false; dedup; append.
// Restituisce slice non-nil ([]string{} se nessuno).
func FilterMentions(text string, mentions []string, parts []Participant) []string {
	seen := make(map[string]bool)
	var result []string
	for _, m := range mentions {
		j, err := types.ParseJID(strings.TrimSpace(m))
		if err != nil || j.User == "" {
			continue
		}
		n := j.ToNonAD().String()
		if seen[n] {
			continue
		}
		var found *Participant
		for i := range parts {
			if parts[i].JID == n || parts[i].Phone == n || parts[i].LID == n {
				found = &parts[i]
				break
			}
		}
		if found == nil || found.Self {
			continue
		}
		if !mentionedInText(text, j.User) {
			continue
		}
		seen[n] = true
		result = append(result, n)
	}
	if result == nil {
		result = []string{}
	}
	return result
}

// Participants restituisce i partecipanti di un gruppo con cache di 5 minuti.
func (b *Bridge) Participants(ctx context.Context, chat string) ([]Participant, error) {
	jid, err := parseJID(chat)
	if err != nil {
		return nil, err
	}
	if jid.Server != types.GroupServer {
		return nil, fmt.Errorf("not a group")
	}

	b.gmu.Lock()
	if cg, ok := b.groups[jid.User]; ok && time.Since(cg.at) < 5*time.Minute {
		defer b.gmu.Unlock()
		return cg.parts, nil
	}
	b.gmu.Unlock()

	cli, err := b.ready()
	if err != nil {
		return nil, err
	}

	info, err := cli.GetGroupInfo(ctx, jid)
	if err != nil {
		return nil, err
	}

	self := b.self()
	var parts []Participant
	for _, gp := range info.Participants {
		p := Participant{JID: gp.JID.ToNonAD().String()}
		if !gp.PhoneNumber.IsEmpty() {
			p.Phone = gp.PhoneNumber.ToNonAD().String()
		}
		if !gp.LID.IsEmpty() {
			p.LID = gp.LID.ToNonAD().String()
		}
		p.Self = sameUser(p.JID, self) || (p.Phone != "" && sameUser(p.Phone, self)) || (p.LID != "" && sameUser(p.LID, self))

		// Nome: prova PhoneNumber, poi LID, poi JID (ToNonAD).
		for _, jidToTry := range []types.JID{gp.PhoneNumber, gp.LID, gp.JID} {
			if jidToTry.IsEmpty() {
				continue
			}
			nj := jidToTry.ToNonAD()
			if ci, err := cli.Store.Contacts.GetContact(ctx, nj); err == nil && ci.Found {
				if ci.FullName != "" {
					p.Name = ci.FullName
					break
				}
				if ci.FirstName != "" {
					p.Name = ci.FirstName
					break
				}
				if ci.PushName != "" {
					p.Name = ci.PushName
					break
				}
				if ci.BusinessName != "" {
					p.Name = ci.BusinessName
					break
				}
			}
		}

		parts = append(parts, p)
	}

	b.gmu.Lock()
	if b.groups == nil {
		b.groups = make(map[string]cachedGroup)
	}
	b.groups[jid.User] = cachedGroup{at: time.Now(), parts: parts}
	b.gmu.Unlock()

	return parts, nil
}
