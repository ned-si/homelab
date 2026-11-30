package site

import (
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

const audioFixture = "testdata/audio.json"

func writeAudio(t *testing.T, content string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "audio.json")
	if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestLoadAudioClean(t *testing.T) {
	a, err := LoadAudio(audioFixture)
	if err != nil {
		t.Fatal(err)
	}
	if a.Complete["sum41-fat-lip"] != "sum41-fat-lip-2026-11-26-4215d23" || len(a.Complete) != 2 {
		t.Errorf("complete %v", a.Complete)
	}
	if _, err := LoadAudio(writeAudio(t, `{"schema": 1, "complete": {}}`)); err != nil {
		t.Errorf("an empty list: %v", err)
	}
	if _, err := LoadAudio("../../audio.json"); err != nil {
		t.Errorf("drumcharts/audio.json: %v", err)
	}
}

// TestLoadAudioRules breaks one rule of design, Validation, per case.
func TestLoadAudioRules(t *testing.T) {
	big := `{"schema": 1, "complete": {}}` + strings.Repeat(" ", MaxAudioList)
	var many strings.Builder
	many.WriteString(`{"schema": 1, "complete": {`)
	for i := range maxComplete + 1 {
		if i > 0 {
			many.WriteString(",")
		}
		many.WriteString(`"s` + strings.Repeat("a", i/26) + string(rune('a'+i%26)) + `": "x"`)
	}
	many.WriteString("}}")
	tests := []struct{ name, content, want string }{
		{"not JSON", "[", "audio.json: not an audio list"},
		{"unknown key", `{"schema": 1, "complete": {}, "partial": {}}`, `audio.json: not an audio list: json: unknown field "partial"`},
		{"data after the object", `{"schema": 1, "complete": {}}{}`, "audio.json: data after the audio list object"},
		{"no schema", `{"complete": {}}`, "audio.json: schema must be 1"},
		{"schema 2", `{"schema": 2, "complete": {}}`, "audio.json: schema must be 1"},
		{"no complete", `{"schema": 1}`, "audio.json: complete must be an object"},
		{"complete a list", `{"schema": 1, "complete": []}`, "audio.json: not an audio list"},
		{"value not a string", `{"schema": 1, "complete": {"tool-schism": 1}}`, "audio.json: not an audio list"},
		{"too many", many.String(), "audio.json: complete holds 201 songs, at most 200"},
		{"too big", big, "audio.json: more than 65536 bytes"},
		{"bad slug", `{"schema": 1, "complete": {"Tool_Schism": "Tool_Schism-2026-11-26-5387aa2"}}`, `audio.json: complete: slug "Tool_Schism" is not lower-case words`},
		{"long slug", `{"schema": 1, "complete": {"` + strings.Repeat("a", 81) + `": "x"}}`, "at most 80 characters"},
		{"reserved slug", `{"schema": 1, "complete": {"audio": "audio-2026-11-26-5387aa2"}}`, `audio.json: complete: slug "audio" is reserved`},
		{"tag of another slug", `{"schema": 1, "complete": {"tool-schism": "sum41-fat-lip-2026-11-26-4215d23"}}`, `audio.json: complete: tool-schism: release "sum41-fat-lip-2026-11-26-4215d23" is not tool-schism-<yyyy-mm-dd>-<7 hex>`},
		{"tag without a date", `{"schema": 1, "complete": {"tool-schism": "tool-schism-5387aa2"}}`, `is not tool-schism-<yyyy-mm-dd>-<7 hex>`},
		{"tag date", `{"schema": 1, "complete": {"tool-schism": "tool-schism-2026-02-30-5387aa2"}}`, `audio.json: complete: tool-schism: release "tool-schism-2026-02-30-5387aa2" has no valid date`},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			a, err := LoadAudio(writeAudio(t, tc.content))
			if err == nil {
				t.Fatalf("LoadAudio passed, want %q; list %+v", tc.want, a)
			}
			var list Errors
			if !errors.As(err, &list) {
				t.Fatalf("error %v (%T), want Errors", err, err)
			}
			if !strings.Contains(err.Error(), tc.want) {
				t.Errorf("error\n%v\nwant a line with %q", err, tc.want)
			}
		})
	}
	t.Run("missing", func(t *testing.T) {
		if _, err := LoadAudio(filepath.Join(t.TempDir(), "audio.json")); err == nil || !strings.HasPrefix(err.Error(), "audio.json: ") {
			t.Errorf("error %v, want audio.json: ...", err)
		}
	})
	t.Run("a directory", func(t *testing.T) {
		if _, err := LoadAudio(t.TempDir()); err == nil || err.Error() != "audio.json: not a regular file" {
			t.Errorf("error %v, want audio.json: not a regular file", err)
		}
	})
}

// TestDecide: the listed song at its tag with an MP3 gets the player; a
// listed song at another tag, without an MP3 or not in the manifest gets a
// warning and no player; an MP3 not listed gets nothing.
func TestDecide(t *testing.T) {
	d := load(t)
	a, err := LoadAudio(audioFixture)
	if err != nil {
		t.Fatal(err)
	}
	with, warnings := a.Decide(d)
	if len(with) != 1 || !with["sum41-fat-lip"] {
		t.Errorf("with %v, want sum41-fat-lip only", with)
	}
	want := []string{"audio.json: underschool-element-petit-tom: release is underschool-element-petit-tom-2026-11-24-5387aa2, audited underschool-element-petit-tom-2026-11-20-fe3a366; no player"}
	if !slices.Equal(warnings, want) {
		t.Errorf("warnings %q, want %q", warnings, want)
	}

	a.Complete = map[string]string{
		"tool-schism":   "tool-schism-2026-11-26-5387aa2",
		"soad-toxicity": "soad-toxicity-2026-11-20-fe3a366",
		"sum41-fat-lip": "sum41-fat-lip-2026-11-26-4215d23",
	}
	for i := range d.Songs {
		if d.Songs[i].Slug == "sum41-fat-lip" {
			d.Songs[i].MP3 = nil
		}
	}
	with, warnings = a.Decide(d)
	if len(with) != 1 || !with["soad-toxicity"] {
		t.Errorf("with %v, want soad-toxicity only", with)
	}
	want = []string{
		"audio.json: sum41-fat-lip: no sum41-fat-lip.mp3 in the data; no player",
		"audio.json: tool-schism: not in the manifest; no player",
	}
	if !slices.Equal(warnings, want) {
		t.Errorf("warnings %q, want %q", warnings, want)
	}
	files, err := Render(d, with)
	if err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"sum41-fat-lip/index.html", "fr/sum41-fat-lip/index.html", "underschool-element-petit-tom/index.html"} {
		if strings.Contains(string(files[name]), "<audio") {
			t.Errorf("%s has a player", name)
		}
	}
	if !strings.Contains(string(files["soad-toxicity/index.html"]), `src="/audio/soad-toxicity.mp3"`) {
		t.Error("soad-toxicity/index.html has no player")
	}
}
