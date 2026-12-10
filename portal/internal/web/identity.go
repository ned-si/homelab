package web

import (
	"net/http"
	"strings"
)

// The headers the gate injects from the Keycloak session; it strips any
// copy a client sends (docs/portal.md#the-gate-and-the-forwarded-identity).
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
	name   string
	// remembered is the language / redirects to: the lang cookie, else the
	// Keycloak locale, else English.
	remembered *locale
}

func parseIdentity(r *http.Request) identity {
	lang := ""
	if c, err := r.Cookie(langCookie); err == nil {
		lang = c.Value
	}
	return identity{
		groups:     parseGroups(r.Header.Values(groupsHeader)),
		name:       displayName(r.Header.Get(nameHeader)),
		remembered: pickLocale(lang, r.Header.Get(localeHeader)),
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

// pickLocale is the language of the lang cookie (the last EN, FR, ES link
// followed), else of the Keycloak locale, else English.
func pickLocale(cookie, keycloak string) *locale {
	if l, ok := locales[cookie]; ok {
		return l
	}
	v := strings.ToLower(strings.TrimSpace(keycloak))
	if i := strings.IndexAny(v, "-_"); i >= 0 {
		v = v[:i]
	}
	if l, ok := locales[v]; ok {
		return l
	}
	return english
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
