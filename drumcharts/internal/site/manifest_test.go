package site

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

const fixture = "testdata/data"

// copyFixture copies the fixture into a temporary directory.
func copyFixture(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	entries, err := os.ReadDir(fixture)
	if err != nil {
		t.Fatal(err)
	}
	for _, e := range entries {
		b, err := os.ReadFile(filepath.Join(fixture, e.Name()))
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, e.Name()), b, 0o600); err != nil { //nolint:gosec // G703: names listed from the fixture directory
			t.Fatal(err)
		}
	}
	return dir
}

// editManifest rewrites charts.json in dir through f.
func editManifest(t *testing.T, dir string, f func(m map[string]any)) {
	t.Helper()
	path := filepath.Join(dir, "charts.json")
	b, err := os.ReadFile(path) //nolint:gosec // G304: the test's own temporary directory
	if err != nil {
		t.Fatal(err)
	}
	var m map[string]any
	if err := json.Unmarshal(b, &m); err != nil {
		t.Fatal(err)
	}
	f(m)
	if b, err = json.Marshal(m); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, b, 0o600); err != nil {
		t.Fatal(err)
	}
}

func song(m map[string]any, i int) map[string]any {
	return m["songs"].([]any)[i].(map[string]any)
}

func legend(m map[string]any) map[string]any {
	return m["legend"].(map[string]any)
}

func write(name, content string) func(*testing.T, string) {
	return func(t *testing.T, dir string) {
		t.Helper()
		if err := os.WriteFile(filepath.Join(dir, name), []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
	}
}

func manifest(f func(m map[string]any)) func(*testing.T, string) {
	return func(t *testing.T, dir string) {
		t.Helper()
		editManifest(t, dir, f)
	}
}

func TestLoadClean(t *testing.T) {
	d, err := Load(fixture)
	if err != nil {
		t.Fatal(err)
	}
	if formatDate("en", d.Updated) != "26 November 2026" {
		t.Errorf("updated %s, want the newest chart's date", formatDate("en", d.Updated))
	}
	if d.Legend.Release != "legend-2026-11-20-fe3a366" || formatDate("en", d.Legend.Date) != "20 November 2026" ||
		d.Songs[1].Release != "sum41-fat-lip-2026-11-26-4215d23" {
		t.Errorf("legend %s of %v, songs[1] %s", d.Legend.Release, d.Legend.Date, d.Songs[1].Release)
	}
	if len(d.Songs) != 3 || len(d.Songs[0].Pages) != 1 || len(d.Songs[1].Pages) != 2 || len(d.Legend.Pages) != 1 {
		t.Errorf("songs %+v, legend %d pages", d.Songs, len(d.Legend.Pages))
	}
	if string(d.Songs[1].MP3) != readFixture(t, "sum41-fat-lip.mp3") || d.Songs[0].MP3 == nil || d.Songs[2].MP3 != nil || d.Legend.MP3 != nil {
		t.Errorf("MP3s: soad %d, sum41 %d, underschool %v, legend %v bytes", len(d.Songs[0].MP3), len(d.Songs[1].MP3), d.Songs[2].MP3 != nil, d.Legend.MP3 != nil)
	}
	// An MPEG frame sync without an ID3 tag is an MP3 too.
	dir := copyFixture(t)
	write("soad-toxicity.mp3", "\xff\xfb\x90\x00")(t, dir)
	if _, err := Load(dir); err != nil {
		t.Errorf("an MP3 starting with a frame sync: %v", err)
	}
}

// TestLoadRules breaks one rule of design, Validation, per case on a copy of
// the fixture; each must fail with its `<file>: <rule>` line.
func TestLoadRules(t *testing.T) {
	long := strings.Repeat("x", 101)
	tests := []struct {
		name    string
		breakIt func(*testing.T, string)
		want    string
	}{
		{"no manifest", func(t *testing.T, dir string) { remove(t, dir, "charts.json") }, "charts.json: missing"},
		{"manifest too big", write("charts.json", strings.Repeat(" ", MaxManifest+1)), "charts.json: 1048577 bytes, at most 1048576"},
		{"not UTF-8", write("charts.json", "{\"release\": \"\xff\"}"), "charts.json: not valid UTF-8"},
		{"not JSON", write("charts.json", "["), "charts.json: not a manifest"},
		{"unknown key", manifest(func(m map[string]any) { m["extra"] = 1 }), `charts.json: not a manifest: json: unknown field "extra"`},
		{"unknown song key", manifest(func(m map[string]any) { song(m, 0)["mp3"] = "x.mp3" }), `unknown field "mp3"`},
		{"data after the object", func(t *testing.T, dir string) { appendTo(t, dir, "charts.json", "{}") }, "charts.json: data after the manifest object"},
		{"schema 1", manifest(func(m map[string]any) { m["schema"] = 1 }), "charts.json: schema must be 2"},
		{"no schema", manifest(func(m map[string]any) { delete(m, "schema") }), "charts.json: schema must be 2"},
		{"schema not an integer", manifest(func(m map[string]any) { m["schema"] = 1.5 }), "charts.json: not a manifest"},
		{"top-level release", manifest(func(m map[string]any) { m["release"] = "charts-2026-11-26-4215d23" }), `charts.json: not a manifest: json: unknown field "release"`},
		{"top-level commit", manifest(func(m map[string]any) { m["commit"] = "4215d23b81a9940fa028c388d1e622ad087af83d" }), `charts.json: not a manifest: json: unknown field "commit"`},
		{"song tag of another slug", manifest(func(m map[string]any) { song(m, 0)["release"] = "sum41-fat-lip-2026-11-26-4215d23" }), `charts.json: songs[0]: release "sum41-fat-lip-2026-11-26-4215d23" is not soad-toxicity-<yyyy-mm-dd>-<7 hex>`},
		{"song tag without a date", manifest(func(m map[string]any) { song(m, 0)["release"] = "soad-toxicity-fe3a366" }), `charts.json: songs[0]: release "soad-toxicity-fe3a366" is not soad-toxicity-<yyyy-mm-dd>-<7 hex>`},
		{"song tag date", manifest(func(m map[string]any) { song(m, 1)["release"] = "sum41-fat-lip-2026-02-30-4215d23" }), `charts.json: songs[1]: release "sum41-fat-lip-2026-02-30-4215d23" has no valid date`},
		{"no song tag", manifest(func(m map[string]any) { delete(song(m, 2), "release") }), `charts.json: songs[2]: release "" is not underschool-element-petit-tom-<yyyy-mm-dd>-<7 hex>`},
		{"song commit not hex", manifest(func(m map[string]any) { song(m, 1)["commit"] = strings.ToUpper(song(m, 1)["commit"].(string)) }), `charts.json: songs[1]: commit "4215D23B81A9940FA028C388D1E622AD087AF83D" is not 40 lower-case hex`},
		{"song commit and tag bad", manifest(func(m map[string]any) { song(m, 1)["release"] = "charts"; song(m, 1)["commit"] = "4215d23" }), `charts.json: songs[1]: commit "4215d23" is not 40 lower-case hex`},
		{"song commit prefix mismatch", manifest(func(m map[string]any) { song(m, 1)["commit"] = "5387aa2358e4fe55993320dccb60947f21bc1028" }), "charts.json: songs[1]: commit 5387aa2358e4fe55993320dccb60947f21bc1028 does not start with the release's 4215d23"},
		{"legend tag not legend-", manifest(func(m map[string]any) { legend(m)["release"] = "charts-2026-11-20-fe3a366" }), `charts.json: legend.release "charts-2026-11-20-fe3a366" is not legend-<yyyy-mm-dd>-<7 hex>`},
		{"legend tag date", manifest(func(m map[string]any) { legend(m)["release"] = "legend-2026-13-20-fe3a366" }), `charts.json: legend.release "legend-2026-13-20-fe3a366" has no valid date`},
		{"legend commit prefix mismatch", manifest(func(m map[string]any) { legend(m)["commit"] = "4215d23b81a9940fa028c388d1e622ad087af83d" }), "charts.json: legend.commit 4215d23b81a9940fa028c388d1e622ad087af83d does not start with the release's fe3a366"},
		{"no legend commit", manifest(func(m map[string]any) { delete(legend(m), "commit") }), `charts.json: legend.commit "" is not 40 lower-case hex`},
		{"no legend", manifest(func(m map[string]any) { delete(m, "legend") }), "charts.json: legend.pages must be 1 to 3"},
		{"legend pages 4", manifest(func(m map[string]any) { legend(m)["pages"] = 4 }), "charts.json: legend.pages must be 1 to 3"},
		{"no songs", manifest(func(m map[string]any) { m["songs"] = []any{} }), "charts.json: songs must hold 1 to 200 songs, holds 0"},
		{"bad slug", manifest(func(m map[string]any) { song(m, 0)["slug"] = "Tool_Schism" }), `songs[0]: slug "Tool_Schism" is not lower-case words`},
		{"long slug", manifest(func(m map[string]any) { song(m, 0)["slug"] = strings.Repeat("a", 81) }), "at most 80 characters"},
		{"reserved slug", manifest(func(m map[string]any) { song(m, 0)["slug"] = "pages" }), `songs[0]: slug "pages" is reserved`},
		{"duplicate slug", manifest(func(m map[string]any) { song(m, 1)["slug"] = "soad-toxicity" }), `songs[1]: slug "soad-toxicity" is not unique`},
		{"empty artist", manifest(func(m map[string]any) { song(m, 0)["artist"] = "" }), "songs[0]: artist must be 1 to 100 characters"},
		{"no title", manifest(func(m map[string]any) { delete(song(m, 0), "title") }), "songs[0]: title must be 1 to 100 characters"},
		{"long title", manifest(func(m map[string]any) { song(m, 0)["title"] = long }), "songs[0]: title must be 1 to 100 characters"},
		{"leading space", manifest(func(m map[string]any) { song(m, 0)["artist"] = " Tool" }), "songs[0]: artist has a leading or trailing space"},
		{"control character", manifest(func(m map[string]any) { song(m, 0)["title"] = "Tox\u0085icity" }), "songs[0]: title holds a control or line separator"},
		{"line separator", manifest(func(m map[string]any) { song(m, 0)["title"] = "Tox\u2028icity" }), "songs[0]: title holds a control or line separator"},
		{"lone surrogate", write("charts.json", strings.Replace(readFixture(t, "charts.json"), `"Toxicity"`, `"Tox\ud800icity"`, 1)), "songs[0]: title is not valid UTF-8"},
		{"pages 0", manifest(func(m map[string]any) { song(m, 0)["pages"] = 0 }), "songs[0]: pages must be 1 to 3"},
		{"pages 4", manifest(func(m map[string]any) { song(m, 1)["pages"] = 4 }), "songs[1]: pages must be 1 to 3"},
		{"no pages", manifest(func(m map[string]any) { delete(song(m, 0), "pages") }), "songs[0]: pages must be 1 to 3"},
		{"missing page image", func(t *testing.T, dir string) { remove(t, dir, "sum41-fat-lip-2.svg") }, "sum41-fat-lip-2.svg: missing"},
		{"missing PDF", func(t *testing.T, dir string) { remove(t, dir, "legend.pdf") }, "legend.pdf: missing"},
		{"extra page image", write("soad-toxicity-2.svg", readFixture(t, "soad-toxicity-1.svg")), "soad-toxicity-2.svg: not part of the site data"},
		{"an MP3 for the legend", write("legend.mp3", "ID3"), "legend.mp3: not part of the site data"},
		{"an MP3 of no song", write("tool-schism.mp3", "ID3"), "tool-schism.mp3: not part of the site data"},
		{"a WAV", write("sum41-fat-lip.wav", "RIFF"), "sum41-fat-lip.wav: not part of the site data"},
		{"an OGG", write("sum41-fat-lip.ogg", "OggS"), "sum41-fat-lip.ogg: not part of the site data"},
		{"MP3 not an MP3", write("sum41-fat-lip.mp3", "<html>"), "sum41-fat-lip.mp3: starts with neither ID3 nor an MPEG frame sync"},
		{"MP3 empty", write("soad-toxicity.mp3", ""), "soad-toxicity.mp3: empty"},
		{"MP3 half a frame sync", write("soad-toxicity.mp3", "\xff\x1f"), "soad-toxicity.mp3: starts with neither ID3 nor an MPEG frame sync"},
		{"MP3 too big", func(t *testing.T, dir string) {
			if err := os.Truncate(filepath.Join(dir, "sum41-fat-lip.mp3"), MaxAudio+1); err != nil {
				t.Fatal(err)
			}
		}, "sum41-fat-lip.mp3: more than 16777216 bytes"},
		{"MP3 a link", func(t *testing.T, dir string) {
			remove(t, dir, "sum41-fat-lip.mp3")
			if err := os.Symlink("soad-toxicity.mp3", filepath.Join(dir, "sum41-fat-lip.mp3")); err != nil {
				t.Fatal(err)
			}
		}, "sum41-fat-lip.mp3: not a regular file"},
		{"a subdirectory", func(t *testing.T, dir string) { mkdir(t, filepath.Join(dir, "pdf")) }, "pdf: not a regular file"},
		{"a link", func(t *testing.T, dir string) {
			remove(t, dir, "legend.pdf")
			if err := os.Symlink("soad-toxicity.pdf", filepath.Join(dir, "legend.pdf")); err != nil {
				t.Fatal(err)
			}
		}, "legend.pdf: not a regular file"},
		{"not a PDF", write("soad-toxicity.pdf", "<html>"), "soad-toxicity.pdf: does not start with %PDF-"},
		{"PDF too big", write("soad-toxicity.pdf", "%PDF-"+strings.Repeat(" ", MaxFile)), "soad-toxicity.pdf: more than 4194304 bytes"},
		{"page image too big", write("legend-1.svg", strings.Repeat(" ", MaxFile+1)), "legend-1.svg: more than 4194304 bytes"},
		{"page image not allowed", write("sum41-fat-lip-1.svg", strings.Replace(readFixture(t, "sum41-fat-lip-1.svg"), "<defs>", "<script>x</script><defs>", 1)), "sum41-fat-lip-1.svg: element script not allowed"},
		{"all files too big", func(t *testing.T, dir string) {
			// Sparse: the size counts, no disk is used.
			if err := os.Truncate(filepath.Join(dir, "legend.pdf"), MaxTotal); err != nil {
				t.Fatal(err)
			}
		}, ".: the site data holds"},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			dir := copyFixture(t)
			tc.breakIt(t, dir)
			d, err := Load(dir)
			if err == nil {
				t.Fatalf("Load passed, want %q; data %+v", tc.want, d)
			}
			var list Errors
			if !errors.As(err, &list) {
				t.Fatalf("error %v (%T), want Errors", err, err)
			}
			if !slices.IsSorted(list) {
				t.Errorf("lines not sorted: %q", list)
			}
			if !strings.Contains(err.Error(), tc.want) {
				t.Errorf("error\n%v\nwant a line with %q", err, tc.want)
			}
		})
	}
}

// TestLoadEveryProblem: one run lists every broken rule, not only the first.
func TestLoadEveryProblem(t *testing.T) {
	dir := copyFixture(t)
	editManifest(t, dir, func(m map[string]any) {
		m["schema"] = 1
		song(m, 0)["artist"] = ""
	})
	write("legend.mp3", "ID3")(t, dir)
	_, err := Load(dir)
	var list Errors
	if !errors.As(err, &list) || len(list) != 3 {
		t.Fatalf("error %v, want 3 lines", err)
	}
}

func readFixture(t *testing.T, name string) string {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(fixture, name)) //nolint:gosec // G304: a fixture file
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func remove(t *testing.T, dir, name string) {
	t.Helper()
	if err := os.Remove(filepath.Join(dir, name)); err != nil {
		t.Fatal(err)
	}
}

func mkdir(t *testing.T, dir string) {
	t.Helper()
	if err := os.Mkdir(dir, 0o700); err != nil {
		t.Fatal(err)
	}
}

func appendTo(t *testing.T, dir, name, s string) {
	t.Helper()
	f, err := os.OpenFile(filepath.Join(dir, name), os.O_APPEND|os.O_WRONLY, 0) //nolint:gosec // G304: the test's own temporary directory
	if err != nil {
		t.Fatal(err)
	}
	if _, err := f.WriteString(s); err != nil {
		t.Fatal(err)
	}
	if err := f.Close(); err != nil {
		t.Fatal(err)
	}
}
