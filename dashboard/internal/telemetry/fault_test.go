package telemetry

import (
	"testing"
	"time"
)

func TestParseFault(t *testing.T) {
	tests := []struct {
		name, in string
		off, bad bool
	}{
		{"empty", "", true, false},
		{"good", "fr-light@2026-12-24T10:00:00Z/2026-12-24T16:00:00Z", false, false},
		{"missing prefix", "2026-12-24T10:00:00Z/2026-12-24T16:00:00Z", true, true},
		{"other matcher", "en-dark@2026-12-24T10:00:00Z/2026-12-24T16:00:00Z", true, true},
		{"no slash", "fr-light@2026-12-24T10:00:00Z", true, true},
		{"bad start", "fr-light@yesterday/2026-12-24T16:00:00Z", true, true},
		{"bad end", "fr-light@2026-12-24T10:00:00Z/tomorrow", true, true},
		{"end before start", "fr-light@2026-12-24T16:00:00Z/2026-12-24T10:00:00Z", true, true},
		{"end equals start", "fr-light@2026-12-24T10:00:00Z/2026-12-24T10:00:00Z", true, true},
		{"8 h", "fr-light@2026-12-24T10:00:00Z/2026-12-24T18:00:00Z", false, false},
		{"8 h and 1 s", "fr-light@2026-12-24T10:00:00Z/2026-12-24T18:00:01Z", true, true},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			f, err := ParseFault(tc.in)
			if (err != nil) != tc.bad {
				t.Fatalf("err = %v, want error %v", err, tc.bad)
			}
			if (f == nil) != tc.off {
				t.Errorf("fault = %v, want nil %v", f, tc.off)
			}
		})
	}
}

func TestFaultMatch(t *testing.T) {
	f, err := ParseFault("fr-light@2026-12-24T10:00:00Z/2026-12-24T16:00:00Z")
	if err != nil {
		t.Fatal(err)
	}
	start := f.Start()
	if !f.End().Equal(start.Add(6 * time.Hour)) {
		t.Errorf("end %v, start %v", f.End(), start)
	}
	tests := []struct {
		name        string
		synthetic   bool
		lang, theme string
		now         time.Time
		want        bool
	}{
		{"inside", true, "fr", "light", start.Add(time.Hour), true},
		{"at start", true, "fr", "light", start, true},
		{"not synthetic", false, "fr", "light", start.Add(time.Hour), false},
		{"en", true, "en", "light", start.Add(time.Hour), false},
		{"dark", true, "fr", "dark", start.Add(time.Hour), false},
		{"default theme", true, "fr", "default", start.Add(time.Hour), false},
		{"before start", true, "fr", "light", start.Add(-time.Second), false},
		{"at end", true, "fr", "light", f.End(), false},
	}
	for _, tc := range tests {
		if got := f.Match(tc.synthetic, tc.lang, tc.theme, tc.now); got != tc.want {
			t.Errorf("%s: Match = %v, want %v", tc.name, got, tc.want)
		}
	}
	var off *Fault
	if off.Match(true, "fr", "light", start.Add(time.Hour)) {
		t.Error("nil Fault matched")
	}
}

func TestFaultFail(t *testing.T) {
	f, err := ParseFault("fr-light@2026-12-24T10:00:00Z/2026-12-24T16:00:00Z")
	if err != nil {
		t.Fatal(err)
	}
	n := 0
	for k := range 100 {
		got := f.Fail()
		if want := k%10 == 2 || k%10 == 5 || k%10 == 8; got != want {
			t.Errorf("match %d: Fail = %v, want %v", k, got, want)
		}
		if got {
			n++
		}
	}
	if n != 30 {
		t.Errorf("%d failures in 100 matches, want 30", n)
	}
}
