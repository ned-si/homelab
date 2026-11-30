package site

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"maps"
	"os"
	"slices"
	"strings"
	"time"
)

// MaxAudioList is the largest audio.json accepted, in bytes.
const MaxAudioList = 64 << 10

// AudioSchema is the version of audio.json.
const AudioSchema = 1

const maxComplete = 200

// Audio is drumcharts/audio.json: the songs whose audio was audited
// complete, each with the release tag audited
// (.kiro/specs/drum-charts-site-audio/design.md#the-audio-list).
type Audio struct {
	Schema   *int              `json:"schema"`
	Complete map[string]string `json:"complete"`
}

// LoadAudio reads and validates the audio list at path. On failure the
// error is an Errors with every broken rule, each line `audio.json: <rule>`.
func LoadAudio(path string) (Audio, error) {
	const name = "audio.json"
	var p problems
	b, err := readAudioList(path)
	if err != nil {
		p.add(name, "%v", err)
		return Audio{}, p.err()
	}
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.DisallowUnknownFields()
	var a Audio
	if err := dec.Decode(&a); err != nil {
		p.add(name, "not an audio list: %v", err)
		return Audio{}, p.err()
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		p.add(name, "data after the audio list object")
		return Audio{}, p.err()
	}
	if a.Schema == nil || *a.Schema != AudioSchema {
		p.add(name, "schema must be %d", AudioSchema)
	}
	if a.Complete == nil {
		p.add(name, "complete must be an object")
	}
	if len(a.Complete) > maxComplete {
		p.add(name, "complete holds %d songs, at most %d", len(a.Complete), maxComplete)
	}
	for slug, tag := range a.Complete {
		switch {
		case !slugRe.MatchString(slug) || len(slug) > maxSlug:
			p.add(name, "complete: slug %q is not lower-case words joined by -, at most %d characters", slug, maxSlug)
			continue
		case slices.Contains(reserved, slug):
			p.add(name, "complete: slug %q is reserved (%s)", slug, strings.Join(reserved, ", "))
			continue
		}
		rest, ok := strings.CutPrefix(tag, slug+"-")
		r := versionRe.FindStringSubmatch(rest)
		if !ok || r == nil {
			p.add(name, "complete: %s: release %q is not %s-<yyyy-mm-dd>-<7 hex>", slug, tag, slug)
			continue
		}
		if _, err := time.Parse(time.DateOnly, r[1]); err != nil {
			p.add(name, "complete: %s: release %q has no valid date", slug, tag)
		}
	}
	if err := p.err(); err != nil {
		return Audio{}, err
	}
	return a, nil
}

// readAudioList reads a regular file of at most MaxAudioList bytes.
func readAudioList(path string) ([]byte, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() {
		return nil, errors.New("not a regular file")
	}
	f, err := os.Open(path) //nolint:gosec // G304: the -audio flag, set by CI
	if err != nil {
		return nil, err
	}
	defer func() { _ = f.Close() }() // read only
	b, err := io.ReadAll(io.LimitReader(f, MaxAudioList+1))
	if err != nil {
		return nil, err
	}
	if len(b) > MaxAudioList {
		return nil, fmt.Errorf("more than %d bytes", MaxAudioList)
	}
	return b, nil
}

// Decide returns the songs of d that get the player: listed at their
// current release tag, with an MP3 in the data. A listed song that is not
// is a warning, not an error, so an edited chart never blocks its update
// (design, The audio list); the warnings are sorted.
func (a Audio) Decide(d *Data) (with map[string]bool, warnings []string) {
	with = map[string]bool{}
	songs := map[string]Chart{}
	for _, c := range d.Songs {
		songs[c.Slug] = c
	}
	for _, slug := range slices.Sorted(maps.Keys(a.Complete)) {
		tag := a.Complete[slug]
		c, ok := songs[slug]
		var reason string
		switch {
		case !ok:
			reason = "not in the manifest"
		case c.Release != tag:
			reason = "release is " + c.Release + ", audited " + tag
		case c.MP3 == nil:
			reason = "no " + slug + ".mp3 in the data"
		default:
			with[slug] = true
			continue
		}
		warnings = append(warnings, "audio.json: "+slug+": "+reason+"; no player")
	}
	return with, warnings
}
