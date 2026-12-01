package web

import (
	"net/http"
	"strings"
)

// The headers the gate injects from the Keycloak session; it strips any
// copy a client sends (design, "The gate and the forwarded identity").
const (
	groupsHeader = "X-Forwarded-Groups"
	localeHeader = "X-Forwarded-Locale"
	nameHeader   = "X-Forwarded-Preferred-Username"
)

// maxName is the most of the display name shown, in bytes.
const maxName = 64

// identity is what the page renders from. It decides only what is shown:
// every app enforces its own access.
type identity struct {
	groups map[string]bool
	locale *locale
	name   string
}

func parseIdentity(h http.Header) identity {
	return identity{
		groups: parseGroups(h.Values(groupsHeader)),
		locale: pickLocale(h.Get(localeHeader)),
		name:   displayName(h.Get(nameHeader)),
	}
}

// parseGroups reads every header line, each possibly comma-separated: the
// gate sends one line per group. Names no app lists are kept but match
// nothing.
func parseGroups(lines []string) map[string]bool {
	groups := map[string]bool{}
	for _, line := range lines {
		for g := range strings.SplitSeq(line, ",") {
			if g = strings.TrimSpace(g); g != "" {
				groups[g] = true
			}
		}
	}
	return groups
}

// pickLocale maps the Keycloak locale to a language: es, en, French
// otherwise.
func pickLocale(v string) *locale {
	v = strings.ToLower(strings.TrimSpace(v))
	if i := strings.IndexAny(v, "-_"); i >= 0 {
		v = v[:i]
	}
	switch v {
	case "es":
		return spanish
	case "en":
		return english
	}
	return french
}

// displayName is the name for the greeting, cut at maxName bytes on a rune
// boundary.
func displayName(v string) string {
	v = strings.TrimSpace(v)
	if len(v) <= maxName {
		return v
	}
	cut := 0
	for i := range v {
		if i > maxName {
			break
		}
		cut = i
	}
	return v[:cut]
}
