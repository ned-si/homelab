package telemetry

import (
	"errors"
	"fmt"
	"strings"
	"sync/atomic"
	"time"
)

// FaultDelay is how long a matching request waits.
const FaultDelay = 1500 * time.Millisecond

// maxFaultWindow bounds the window a typo could leave open.
const maxFaultWindow = 8 * time.Hour

const faultPrefix = "fr-light@"

// Fault is the fault switch of experiment B
// (.kiro/specs/observability-stack-choice/design.md#the-fault): inside its
// window a synthetic french request with the light theme waits FaultDelay
// and three in ten of them fail. The window is the only thing it logs; no
// span, metric or record marks a faulty request.
type Fault struct {
	start, end time.Time
	matched    atomic.Uint64
}

// ParseFault parses `fr-light@<start RFC 3339>/<end RFC 3339>`. The empty
// string is no fault (nil, nil).
func ParseFault(v string) (*Fault, error) {
	if v == "" {
		return nil, nil //nolint:nilnil // nil is the documented "off".
	}
	window, ok := strings.CutPrefix(v, faultPrefix)
	if !ok {
		return nil, errors.New("not fr-light@<start>/<end>")
	}
	from, to, ok := strings.Cut(window, "/")
	if !ok {
		return nil, errors.New("not fr-light@<start>/<end>")
	}
	start, err := time.Parse(time.RFC3339, from)
	if err != nil {
		return nil, fmt.Errorf("start: %w", err)
	}
	end, err := time.Parse(time.RFC3339, to)
	if err != nil {
		return nil, fmt.Errorf("end: %w", err)
	}
	if !start.Before(end) {
		return nil, errors.New("start is not before end")
	}
	if end.Sub(start) > maxFaultWindow {
		return nil, fmt.Errorf("window is over %s", maxFaultWindow)
	}
	return &Fault{start: start, end: end}, nil
}

// Start is the first instant of the window.
func (f *Fault) Start() time.Time { return f.start }

// End is the first instant after the window.
func (f *Fault) End() time.Time { return f.end }

// Match reports whether a request is in the fault: synthetic, french, light
// theme, and now in [start, end). A nil Fault matches nothing.
func (f *Fault) Match(synthetic bool, lang, theme string, now time.Time) bool {
	return f != nil && synthetic && lang == "fr" && theme == "light" &&
		!now.Before(f.start) && now.Before(f.end)
}

// Fail counts one matching request and reports whether it answers 500: the
// 3rd, 6th and 9th of every ten, so the failures are spread and repeatable.
func (f *Fault) Fail() bool {
	switch (f.matched.Add(1) - 1) % 10 {
	case 2, 5, 8:
		return true
	}
	return false
}
