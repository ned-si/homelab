package web

import (
	"bufio"
	"net/url"
	"os"
	"regexp"
	"slices"
	"strings"
	"testing"
)

// accessConf and groupsConf are the realm's access map and subgroups; a
// missing file fails, never skips.
const (
	accessConf = "../../../platform/keycloak/realm/access.conf"
	groupsConf = "../../../platform/keycloak/realm/groups.conf"
)

// downloadNames are the theater admin UIs, which no page may name.
var downloadNames = regexp.MustCompile(`(?i)sonarr|radarr|lidarr|prowlarr|bazarr|lazylibrarian|qbittorrent`)

func readAccessConf(t *testing.T) map[string][]string {
	t.Helper()
	f, err := os.Open(accessConf)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = f.Close() }()
	out := map[string][]string{}
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		client, groups, ok := strings.Cut(line, "=")
		if !ok {
			t.Fatalf("access.conf: no = in %q", line)
		}
		out[strings.TrimSpace(client)] = strings.Fields(groups)
	}
	if err := sc.Err(); err != nil {
		t.Fatal(err)
	}
	if len(out) == 0 {
		t.Fatal("access.conf lists no client")
	}
	return out
}

func sameSet(a, b []string) bool {
	a, b = slices.Sorted(slices.Values(a)), slices.Sorted(slices.Values(b))
	return slices.Equal(a, b)
}

// TestHomeAssistantHouseholdOnly: the Home Assistant tile is for the home
// (household, and the operator's admin groups), never for relatives or
// friends, whatever other group they also have (operator, 2026-12-02).
func TestHomeAssistantHouseholdOnly(t *testing.T) {
	allowed := []string{"admins", "HomeAssistantAdmins", "household"}
	var names []string
	for _, a := range apps {
		names = append(names, a.Groups...)
	}
	for _, g := range slices.Compact(slices.Sorted(slices.Values(names))) {
		for _, guest := range []string{"relatives", "friends"} {
			groups := []string{guest}
			if !slices.Contains(allowed, g) {
				groups = append(groups, g)
			}
			got := slices.Contains(tileIDs(tilesFor(parseGroups(groups), english)), "home-assistant")
			if got {
				t.Errorf("groups %v see the Home Assistant tile", groups)
			}
		}
		if got := slices.Contains(tileIDs(tilesFor(parseGroups([]string{g}), english)), "home-assistant"); got != slices.Contains(allowed, g) {
			t.Errorf("group %s: Home Assistant tile %v", g, got)
		}
	}
}

// TestCatalogueMatchesAccessConf holds the four rules of the design's
// invariant: the tiles never drift from the realm.
func TestCatalogueMatchesAccessConf(t *testing.T) {
	conf := readAccessConf(t)
	fixed := map[string][]string{
		"plex":  {"admins", "household", "relatives", "friends"},
		"seerr": {"admins", "household", "relatives", "friends"},
	}
	clients := map[string]bool{}
	for _, a := range apps {
		if a.ClientID == "" {
			want, ok := fixed[a.ID]
			if !ok {
				t.Errorf("%s: no access.conf client, and not plex or seerr", a.ID)
			} else if !sameSet(a.Groups, want) {
				t.Errorf("%s: groups %v, want %v", a.ID, a.Groups, want)
			}
			continue
		}
		clients[a.ClientID] = true
		want, ok := conf[a.ClientID]
		if !ok {
			t.Errorf("%s: client %s is not in access.conf", a.ID, a.ClientID)
		} else if !sameSet(a.Groups, want) {
			t.Errorf("%s: groups %v, access.conf has %v", a.ID, a.Groups, want)
		}
	}
	for c := range conf {
		if !clients[c] && !slices.Contains(notTiles, c) {
			t.Errorf("access.conf client %s is neither a tile nor in notTiles", c)
		}
	}
	for _, a := range apps {
		u, err := url.Parse(a.URL)
		if err != nil || u.Scheme != "https" || u.Host == "" {
			t.Errorf("%s: URL %q is not an https address", a.ID, a.URL)
		}
		if u != nil && u.Host == "theater.lilalala.com" {
			t.Errorf("%s links to the theater admin UIs", a.ID)
		}
		for _, code := range []string{"fr", "es", "en"} {
			if a.Name[code] == "" || a.Desc[code] == "" {
				t.Errorf("%s: no name or description in %s", a.ID, code)
			}
			if downloadNames.MatchString(a.Name[code]) || downloadNames.MatchString(a.Desc[code]) {
				t.Errorf("%s names a download app in %s", a.ID, code)
			}
		}
	}
}
