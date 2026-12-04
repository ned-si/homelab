package telemetry

import (
	_ "embed" // the allow-list file
	"encoding/json"
	"fmt"
	"slices"

	sdktrace "go.opentelemetry.io/otel/sdk/trace"
)

// allowedJSON is the one allow-list: the Go tests check every span against
// it, and the fan-out collector's Honeycomb filter is built from it.
//
//go:embed allowed-keys.json
var allowedJSON []byte

type allowList struct {
	Resource []string            `json:"resource"`
	Spans    map[string][]string `json:"spans"`
}

var allowed = mustParse(allowedJSON)

func mustParse(b []byte) allowList {
	var a allowList
	if err := json.Unmarshal(b, &a); err != nil {
		panic(fmt.Sprintf("allowed-keys.json: %v", err))
	}
	return a
}

// AllowedKeys returns every span attribute key on the allow-list, sorted.
func AllowedKeys() []string {
	var out []string
	for _, keys := range allowed.Spans {
		out = append(out, keys...)
	}
	slices.Sort(out)
	return slices.Compact(out)
}

// ResourceKeys returns the resource attribute keys on the allow-list.
func ResourceKeys() []string {
	return slices.Clone(allowed.Resource)
}

// SpanKeys returns the attribute keys span name may carry; nil for a span
// not on the list.
func SpanKeys(name string) []string {
	return slices.Clone(allowed.Spans[name])
}

// Violations lists every span name, span or event attribute key and
// resource attribute key of spans that is not on the allow-list, sorted.
func Violations(spans []sdktrace.ReadOnlySpan) []string {
	var out []string
	for _, s := range spans {
		name := s.Name()
		keys, ok := allowed.Spans[name]
		if !ok {
			out = append(out, fmt.Sprintf("span %q is not on the list", name))
			continue
		}
		for _, kv := range s.Attributes() {
			if !slices.Contains(keys, string(kv.Key)) {
				out = append(out, fmt.Sprintf("span %q: attribute %q", name, kv.Key))
			}
		}
		for _, e := range s.Events() {
			for _, kv := range e.Attributes {
				out = append(out, fmt.Sprintf("span %q: event %q attribute %q", name, e.Name, kv.Key))
			}
		}
		if r := s.Resource(); r != nil {
			for _, kv := range r.Attributes() {
				if !slices.Contains(allowed.Resource, string(kv.Key)) {
					out = append(out, fmt.Sprintf("span %q: resource attribute %q", name, kv.Key))
				}
			}
		}
	}
	slices.Sort(out)
	return slices.Compact(out)
}
