// Command drumcharts validates the site data of charts.nedsi.io and renders
// its pages (.kiro/specs/drum-charts-site/design.md).
//
// Usage:
//
//	drumcharts render -data <dir> -audio <file> -out <dir>
//
// -data is the /charts directory of the ghcr.io/ned-si/drum-charts image;
// -audio is drumcharts/audio.json, the songs that get the player
// (.kiro/specs/drum-charts-site-audio/design.md#the-audio-list); -out must
// not exist. On any error nothing is written and every broken rule is
// printed, one `<file>: <rule>` line each. A stale audio entry is a warning
// on stderr, not an error.
package main

import (
	"errors"
	"flag"
	"fmt"
	"os"

	"github.com/ned-si/homelab/drumcharts/internal/site"
)

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func run(args []string) error {
	if len(args) == 0 || args[0] != "render" {
		return errors.New("usage: drumcharts render -data <dir> -audio <file> -out <dir>")
	}
	fl := flag.NewFlagSet("render", flag.ContinueOnError)
	data := fl.String("data", "", "directory of the site data")
	audio := fl.String("audio", "", "audio.json, the songs with audited complete audio")
	out := fl.String("out", "", "directory to render into; must not exist")
	if err := fl.Parse(args[1:]); err != nil {
		return err
	}
	if *data == "" || *audio == "" || *out == "" {
		return errors.New("-data, -audio and -out are required")
	}
	a, err := site.LoadAudio(*audio)
	if err != nil {
		return err
	}
	d, err := site.Load(*data)
	if err != nil {
		return err
	}
	with, warnings := a.Decide(d)
	for _, w := range warnings {
		fmt.Fprintln(os.Stderr, "drumcharts: "+w)
	}
	files, err := site.Render(d, with)
	if err != nil {
		return err
	}
	return site.Write(files, *out)
}
