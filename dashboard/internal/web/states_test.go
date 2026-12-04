package web

import (
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/google/go-cmp/cmp"
)

// edit turns a fragment of a page into another.
type edit struct{ from, to string }

// applyEdits applies the edits in page order: each replaces the first
// occurrence of its from after the previous edit.
func applyEdits(t *testing.T, page string, edits []edit) string {
	t.Helper()
	var b strings.Builder
	rest := page
	for _, e := range edits {
		before, after, ok := strings.Cut(rest, e.from)
		if !ok {
			t.Fatalf("no %.80q after the previous edit", e.from)
		}
		b.WriteString(before)
		b.WriteString(e.to)
		rest = after
	}
	b.WriteString(rest)
	return b.String()
}

// TestPageStates renders the page in the states the full page does not
// show. Each must be the full page, pinned by testdata/full.golden.html,
// with its edits: the lines that differ are written out, and no other line
// may change.
func TestPageStates(t *testing.T) {
	// sinceCards turn the full page into the fixture's: three apps under 30
	// days of data, with a neutral figure, "since <date>" and no budget.
	sinceCards := []edit{
		{
			from: `<p class="stat"><span class="big warn">99.60<span class="unit">%</span></span> <span class="status warn">At risk</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget left: 22.00%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="warn" x="0.0" y="0.0" width="22.0" height="6.0"/></svg></div>
<p class="meta">22.00% of the error budget left</p>
<div class="bars"><svg viewBox="0 0 300 60" preserveAspectRatio="none" role="img" focusable="false" aria-label="30 days: 28 met, 1 at risk, 1 without data"><g><rect class="ok" x="1.0" y="0.0" width="8.0" height="60.0"><title>2026-10-22: 100.00%</title></rect><rect class="ok" x="11.0" y="0.0" width="8.0" height="60.0"><title>2026-10-23: 100.00%</title></rect><rect class="ok" x="21.0" y="0.0" width="8.0" height="60.0"><title>2026-10-24: 100.00%</title></rect><rect class="ok" x="31.0" y="0.0" width="8.0" height="60.0"><title>2026-10-25: 100.00%</title></rect><rect class="ok" x="41.0" y="0.0" width="8.0" height="60.0"><title>2026-10-26: 100.00%</title></rect><rect class="ok" x="51.0" y="0.0" width="8.0" height="60.0"><title>2026-10-27: 100.00%</title></rect><rect class="ok" x="61.0" y="0.0" width="8.0" height="60.0"><title>2026-10-28: 100.00%</title></rect><rect class="ok" x="71.0" y="0.0" width="8.0" height="60.0"><title>2026-10-29: 100.00%</title></rect><rect class="ok" x="81.0" y="0.0" width="8.0" height="60.0"><title>2026-10-30: 100.00%</title></rect><rect class="ok" x="91.0" y="0.0" width="8.0" height="60.0"><title>2026-10-31: 100.00%</title></rect><rect class="none" x="101.0" y="57.0" width="8.0" height="3.0"><title>2026-11-01: No data</title></rect><rect class="ok" x="111.0" y="0.0" width="8.0" height="60.0"><title>2026-11-02: 100.00%</title></rect><rect class="ok" x="121.0" y="0.0" width="8.0" height="60.0"><title>2026-11-03: 100.00%</title></rect><rect class="ok" x="131.0" y="0.0" width="8.0" height="60.0"><title>2026-11-04: 100.00%</title></rect><rect class="ok" x="141.0" y="0.0" width="8.0" height="60.0"><title>2026-11-05: 100.00%</title></rect><rect class="ok" x="151.0" y="0.0" width="8.0" height="60.0"><title>2026-11-06: 100.00%</title></rect><rect class="ok" x="161.0" y="0.0" width="8.0" height="60.0"><title>2026-11-07: 100.00%</title></rect><rect class="ok" x="171.0" y="0.0" width="8.0" height="60.0"><title>2026-11-08: 100.00%</title></rect><rect class="ok" x="181.0" y="0.0" width="8.0" height="60.0"><title>2026-11-09: 100.00%</title></rect><rect class="ok" x="191.0" y="0.0" width="8.0" height="60.0"><title>2026-11-10: 100.00%</title></rect><rect class="ok" x="201.0" y="0.0" width="8.0" height="60.0"><title>2026-11-11: 100.00%</title></rect><rect class="ok" x="211.0" y="0.0" width="8.0" height="60.0"><title>2026-11-12: 100.00%</title></rect><rect class="ok" x="221.0" y="0.0" width="8.0" height="60.0"><title>2026-11-13: 100.00%</title></rect><rect class="ok" x="231.0" y="0.0" width="8.0" height="60.0"><title>2026-11-14: 100.00%</title></rect><rect class="ok" x="241.0" y="0.0" width="8.0" height="60.0"><title>2026-11-15: 100.00%</title></rect><rect class="ok" x="251.0" y="0.0" width="8.0" height="60.0"><title>2026-11-16: 100.00%</title></rect><rect class="ok" x="261.0" y="0.0" width="8.0" height="60.0"><title>2026-11-17: 100.00%</title></rect><rect class="warn" x="271.0" y="24.0" width="8.0" height="36.0"><title>2026-11-18: 98.00%</title></rect><rect class="ok" x="281.0" y="0.0" width="8.0" height="60.0"><title>2026-11-19: 100.00%</title></rect><rect class="ok today" x="291.0" y="2.4" width="8.0" height="57.6"><title>2026-11-20 (today so far): 99.80%</title></rect></g><line class="target" x1="0" y1="6.0" x2="300" y2="6.0"/></svg></div>`,
			to: `<p class="stat"><span class="big none">99.60<span class="unit">%</span></span> <span class="label">since 17 November</span></p>
<div class="bars"><svg viewBox="0 0 300 60" preserveAspectRatio="none" role="img" focusable="false" aria-label="30 days: 3 met, 1 at risk, 26 without data"><g><rect class="none" x="1.0" y="57.0" width="8.0" height="3.0"><title>2026-10-22: No data</title></rect><rect class="none" x="11.0" y="57.0" width="8.0" height="3.0"><title>2026-10-23: No data</title></rect><rect class="none" x="21.0" y="57.0" width="8.0" height="3.0"><title>2026-10-24: No data</title></rect><rect class="none" x="31.0" y="57.0" width="8.0" height="3.0"><title>2026-10-25: No data</title></rect><rect class="none" x="41.0" y="57.0" width="8.0" height="3.0"><title>2026-10-26: No data</title></rect><rect class="none" x="51.0" y="57.0" width="8.0" height="3.0"><title>2026-10-27: No data</title></rect><rect class="none" x="61.0" y="57.0" width="8.0" height="3.0"><title>2026-10-28: No data</title></rect><rect class="none" x="71.0" y="57.0" width="8.0" height="3.0"><title>2026-10-29: No data</title></rect><rect class="none" x="81.0" y="57.0" width="8.0" height="3.0"><title>2026-10-30: No data</title></rect><rect class="none" x="91.0" y="57.0" width="8.0" height="3.0"><title>2026-10-31: No data</title></rect><rect class="none" x="101.0" y="57.0" width="8.0" height="3.0"><title>2026-11-01: No data</title></rect><rect class="none" x="111.0" y="57.0" width="8.0" height="3.0"><title>2026-11-02: No data</title></rect><rect class="none" x="121.0" y="57.0" width="8.0" height="3.0"><title>2026-11-03: No data</title></rect><rect class="none" x="131.0" y="57.0" width="8.0" height="3.0"><title>2026-11-04: No data</title></rect><rect class="none" x="141.0" y="57.0" width="8.0" height="3.0"><title>2026-11-05: No data</title></rect><rect class="none" x="151.0" y="57.0" width="8.0" height="3.0"><title>2026-11-06: No data</title></rect><rect class="none" x="161.0" y="57.0" width="8.0" height="3.0"><title>2026-11-07: No data</title></rect><rect class="none" x="171.0" y="57.0" width="8.0" height="3.0"><title>2026-11-08: No data</title></rect><rect class="none" x="181.0" y="57.0" width="8.0" height="3.0"><title>2026-11-09: No data</title></rect><rect class="none" x="191.0" y="57.0" width="8.0" height="3.0"><title>2026-11-10: No data</title></rect><rect class="none" x="201.0" y="57.0" width="8.0" height="3.0"><title>2026-11-11: No data</title></rect><rect class="none" x="211.0" y="57.0" width="8.0" height="3.0"><title>2026-11-12: No data</title></rect><rect class="none" x="221.0" y="57.0" width="8.0" height="3.0"><title>2026-11-13: No data</title></rect><rect class="none" x="231.0" y="57.0" width="8.0" height="3.0"><title>2026-11-14: No data</title></rect><rect class="none" x="241.0" y="57.0" width="8.0" height="3.0"><title>2026-11-15: No data</title></rect><rect class="none" x="251.0" y="57.0" width="8.0" height="3.0"><title>2026-11-16: No data</title></rect><rect class="ok" x="261.0" y="0.0" width="8.0" height="60.0"><title>2026-11-17: 100.00%</title></rect><rect class="warn" x="271.0" y="24.0" width="8.0" height="36.0"><title>2026-11-18: 98.00%</title></rect><rect class="ok" x="281.0" y="0.0" width="8.0" height="60.0"><title>2026-11-19: 100.00%</title></rect><rect class="ok today" x="291.0" y="2.4" width="8.0" height="57.6"><title>2026-11-20 (today so far): 99.80%</title></rect></g><line class="target" x1="0" y1="6.0" x2="300" y2="6.0"/></svg></div>`,
		},
		{
			from: `<p class="stat"><span class="big bad">98.10<span class="unit">%</span></span> <span class="status bad">Missed</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget exhausted"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/></svg></div>
<p class="meta">Exhausted</p>
<div class="bars"><svg viewBox="0 0 300 60" preserveAspectRatio="none" role="img" focusable="false" aria-label="30 days: 29 met, 1 missed"><g><rect class="ok" x="1.0" y="0.0" width="8.0" height="60.0"><title>2026-10-22: 100.00%</title></rect><rect class="ok" x="11.0" y="0.0" width="8.0" height="60.0"><title>2026-10-23: 100.00%</title></rect><rect class="ok" x="21.0" y="0.0" width="8.0" height="60.0"><title>2026-10-24: 100.00%</title></rect><rect class="ok" x="31.0" y="0.0" width="8.0" height="60.0"><title>2026-10-25: 100.00%</title></rect><rect class="ok" x="41.0" y="0.0" width="8.0" height="60.0"><title>2026-10-26: 100.00%</title></rect><rect class="ok" x="51.0" y="0.0" width="8.0" height="60.0"><title>2026-10-27: 100.00%</title></rect><rect class="ok" x="61.0" y="0.0" width="8.0" height="60.0"><title>2026-10-28: 100.00%</title></rect><rect class="ok" x="71.0" y="0.0" width="8.0" height="60.0"><title>2026-10-29: 100.00%</title></rect><rect class="ok" x="81.0" y="0.0" width="8.0" height="60.0"><title>2026-10-30: 100.00%</title></rect><rect class="ok" x="91.0" y="0.0" width="8.0" height="60.0"><title>2026-10-31: 100.00%</title></rect><rect class="ok" x="101.0" y="0.0" width="8.0" height="60.0"><title>2026-11-01: 100.00%</title></rect><rect class="ok" x="111.0" y="0.0" width="8.0" height="60.0"><title>2026-11-02: 100.00%</title></rect><rect class="ok" x="121.0" y="0.0" width="8.0" height="60.0"><title>2026-11-03: 100.00%</title></rect><rect class="ok" x="131.0" y="0.0" width="8.0" height="60.0"><title>2026-11-04: 100.00%</title></rect><rect class="ok" x="141.0" y="0.0" width="8.0" height="60.0"><title>2026-11-05: 100.00%</title></rect><rect class="ok" x="151.0" y="0.0" width="8.0" height="60.0"><title>2026-11-06: 100.00%</title></rect><rect class="ok" x="161.0" y="0.0" width="8.0" height="60.0"><title>2026-11-07: 100.00%</title></rect><rect class="ok" x="171.0" y="0.0" width="8.0" height="60.0"><title>2026-11-08: 100.00%</title></rect><rect class="ok" x="181.0" y="0.0" width="8.0" height="60.0"><title>2026-11-09: 100.00%</title></rect><rect class="ok" x="191.0" y="0.0" width="8.0" height="60.0"><title>2026-11-10: 100.00%</title></rect><rect class="ok" x="201.0" y="0.0" width="8.0" height="60.0"><title>2026-11-11: 100.00%</title></rect><rect class="ok" x="211.0" y="0.0" width="8.0" height="60.0"><title>2026-11-12: 100.00%</title></rect><rect class="ok" x="221.0" y="0.0" width="8.0" height="60.0"><title>2026-11-13: 100.00%</title></rect><rect class="ok" x="231.0" y="0.0" width="8.0" height="60.0"><title>2026-11-14: 100.00%</title></rect><rect class="ok" x="241.0" y="0.0" width="8.0" height="60.0"><title>2026-11-15: 100.00%</title></rect><rect class="bad" x="251.0" y="58.0" width="8.0" height="2.0"><title>2026-11-16: 90.50%</title></rect><rect class="ok" x="261.0" y="0.0" width="8.0" height="60.0"><title>2026-11-17: 100.00%</title></rect><rect class="ok" x="271.0" y="0.0" width="8.0" height="60.0"><title>2026-11-18: 100.00%</title></rect><rect class="ok" x="281.0" y="0.0" width="8.0" height="60.0"><title>2026-11-19: 100.00%</title></rect><rect class="ok today" x="291.0" y="2.4" width="8.0" height="57.6"><title>2026-11-20 (today so far): 99.80%</title></rect></g><line class="target" x1="0" y1="6.0" x2="300" y2="6.0"/></svg></div>`,
			to: `<p class="stat"><span class="big none">98.10<span class="unit">%</span></span> <span class="label">since 16 November</span></p>
<div class="bars"><svg viewBox="0 0 300 60" preserveAspectRatio="none" role="img" focusable="false" aria-label="30 days: 4 met, 1 missed, 25 without data"><g><rect class="none" x="1.0" y="57.0" width="8.0" height="3.0"><title>2026-10-22: No data</title></rect><rect class="none" x="11.0" y="57.0" width="8.0" height="3.0"><title>2026-10-23: No data</title></rect><rect class="none" x="21.0" y="57.0" width="8.0" height="3.0"><title>2026-10-24: No data</title></rect><rect class="none" x="31.0" y="57.0" width="8.0" height="3.0"><title>2026-10-25: No data</title></rect><rect class="none" x="41.0" y="57.0" width="8.0" height="3.0"><title>2026-10-26: No data</title></rect><rect class="none" x="51.0" y="57.0" width="8.0" height="3.0"><title>2026-10-27: No data</title></rect><rect class="none" x="61.0" y="57.0" width="8.0" height="3.0"><title>2026-10-28: No data</title></rect><rect class="none" x="71.0" y="57.0" width="8.0" height="3.0"><title>2026-10-29: No data</title></rect><rect class="none" x="81.0" y="57.0" width="8.0" height="3.0"><title>2026-10-30: No data</title></rect><rect class="none" x="91.0" y="57.0" width="8.0" height="3.0"><title>2026-10-31: No data</title></rect><rect class="none" x="101.0" y="57.0" width="8.0" height="3.0"><title>2026-11-01: No data</title></rect><rect class="none" x="111.0" y="57.0" width="8.0" height="3.0"><title>2026-11-02: No data</title></rect><rect class="none" x="121.0" y="57.0" width="8.0" height="3.0"><title>2026-11-03: No data</title></rect><rect class="none" x="131.0" y="57.0" width="8.0" height="3.0"><title>2026-11-04: No data</title></rect><rect class="none" x="141.0" y="57.0" width="8.0" height="3.0"><title>2026-11-05: No data</title></rect><rect class="none" x="151.0" y="57.0" width="8.0" height="3.0"><title>2026-11-06: No data</title></rect><rect class="none" x="161.0" y="57.0" width="8.0" height="3.0"><title>2026-11-07: No data</title></rect><rect class="none" x="171.0" y="57.0" width="8.0" height="3.0"><title>2026-11-08: No data</title></rect><rect class="none" x="181.0" y="57.0" width="8.0" height="3.0"><title>2026-11-09: No data</title></rect><rect class="none" x="191.0" y="57.0" width="8.0" height="3.0"><title>2026-11-10: No data</title></rect><rect class="none" x="201.0" y="57.0" width="8.0" height="3.0"><title>2026-11-11: No data</title></rect><rect class="none" x="211.0" y="57.0" width="8.0" height="3.0"><title>2026-11-12: No data</title></rect><rect class="none" x="221.0" y="57.0" width="8.0" height="3.0"><title>2026-11-13: No data</title></rect><rect class="none" x="231.0" y="57.0" width="8.0" height="3.0"><title>2026-11-14: No data</title></rect><rect class="none" x="241.0" y="57.0" width="8.0" height="3.0"><title>2026-11-15: No data</title></rect><rect class="bad" x="251.0" y="58.0" width="8.0" height="2.0"><title>2026-11-16: 90.50%</title></rect><rect class="ok" x="261.0" y="0.0" width="8.0" height="60.0"><title>2026-11-17: 100.00%</title></rect><rect class="ok" x="271.0" y="0.0" width="8.0" height="60.0"><title>2026-11-18: 100.00%</title></rect><rect class="ok" x="281.0" y="0.0" width="8.0" height="60.0"><title>2026-11-19: 100.00%</title></rect><rect class="ok today" x="291.0" y="2.4" width="8.0" height="57.6"><title>2026-11-20 (today so far): 99.80%</title></rect></g><line class="target" x1="0" y1="6.0" x2="300" y2="6.0"/></svg></div>`,
		},
		{
			from: `<p class="stat"><span class="big ok">99.90<span class="unit">%</span></span> <span class="status ok">Met</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget left: 90.00%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="ok" x="0.0" y="0.0" width="90.0" height="6.0"/></svg></div>
<p class="meta">90.00% of the error budget left</p>
<div class="bars"><svg viewBox="0 0 300 60" preserveAspectRatio="none" role="img" focusable="false" aria-label="30 days: 30 met"><g><rect class="ok" x="1.0" y="0.0" width="8.0" height="60.0"><title>2026-10-22: 100.00%</title></rect><rect class="ok" x="11.0" y="0.0" width="8.0" height="60.0"><title>2026-10-23: 100.00%</title></rect><rect class="ok" x="21.0" y="0.0" width="8.0" height="60.0"><title>2026-10-24: 100.00%</title></rect><rect class="ok" x="31.0" y="0.0" width="8.0" height="60.0"><title>2026-10-25: 100.00%</title></rect><rect class="ok" x="41.0" y="0.0" width="8.0" height="60.0"><title>2026-10-26: 100.00%</title></rect><rect class="ok" x="51.0" y="0.0" width="8.0" height="60.0"><title>2026-10-27: 100.00%</title></rect><rect class="ok" x="61.0" y="0.0" width="8.0" height="60.0"><title>2026-10-28: 100.00%</title></rect><rect class="ok" x="71.0" y="0.0" width="8.0" height="60.0"><title>2026-10-29: 100.00%</title></rect><rect class="ok" x="81.0" y="0.0" width="8.0" height="60.0"><title>2026-10-30: 100.00%</title></rect><rect class="ok" x="91.0" y="0.0" width="8.0" height="60.0"><title>2026-10-31: 100.00%</title></rect><rect class="ok" x="101.0" y="0.0" width="8.0" height="60.0"><title>2026-11-01: 100.00%</title></rect><rect class="ok" x="111.0" y="0.0" width="8.0" height="60.0"><title>2026-11-02: 100.00%</title></rect><rect class="ok" x="121.0" y="0.0" width="8.0" height="60.0"><title>2026-11-03: 100.00%</title></rect><rect class="ok" x="131.0" y="0.0" width="8.0" height="60.0"><title>2026-11-04: 100.00%</title></rect><rect class="ok" x="141.0" y="0.0" width="8.0" height="60.0"><title>2026-11-05: 100.00%</title></rect><rect class="ok" x="151.0" y="0.0" width="8.0" height="60.0"><title>2026-11-06: 100.00%</title></rect><rect class="ok" x="161.0" y="0.0" width="8.0" height="60.0"><title>2026-11-07: 100.00%</title></rect><rect class="ok" x="171.0" y="0.0" width="8.0" height="60.0"><title>2026-11-08: 100.00%</title></rect><rect class="ok" x="181.0" y="0.0" width="8.0" height="60.0"><title>2026-11-09: 100.00%</title></rect><rect class="ok" x="191.0" y="0.0" width="8.0" height="60.0"><title>2026-11-10: 100.00%</title></rect><rect class="ok" x="201.0" y="0.0" width="8.0" height="60.0"><title>2026-11-11: 100.00%</title></rect><rect class="ok" x="211.0" y="0.0" width="8.0" height="60.0"><title>2026-11-12: 100.00%</title></rect><rect class="ok" x="221.0" y="0.0" width="8.0" height="60.0"><title>2026-11-13: 100.00%</title></rect><rect class="ok" x="231.0" y="0.0" width="8.0" height="60.0"><title>2026-11-14: 100.00%</title></rect><rect class="ok" x="241.0" y="0.0" width="8.0" height="60.0"><title>2026-11-15: 100.00%</title></rect><rect class="ok" x="251.0" y="4.8" width="8.0" height="55.2"><title>2026-11-16: 99.60%</title></rect><rect class="ok" x="261.0" y="0.0" width="8.0" height="60.0"><title>2026-11-17: 100.00%</title></rect><rect class="ok" x="271.0" y="0.0" width="8.0" height="60.0"><title>2026-11-18: 100.00%</title></rect><rect class="ok" x="281.0" y="0.0" width="8.0" height="60.0"><title>2026-11-19: 100.00%</title></rect><rect class="ok today" x="291.0" y="2.4" width="8.0" height="57.6"><title>2026-11-20 (today so far): 99.80%</title></rect></g><line class="target" x1="0" y1="6.0" x2="300" y2="6.0"/></svg></div>`,
			to: `<p class="stat"><span class="big none">99.90<span class="unit">%</span></span> <span class="label">since 16 November</span></p>
<div class="bars"><svg viewBox="0 0 300 60" preserveAspectRatio="none" role="img" focusable="false" aria-label="30 days: 5 met, 25 without data"><g><rect class="none" x="1.0" y="57.0" width="8.0" height="3.0"><title>2026-10-22: No data</title></rect><rect class="none" x="11.0" y="57.0" width="8.0" height="3.0"><title>2026-10-23: No data</title></rect><rect class="none" x="21.0" y="57.0" width="8.0" height="3.0"><title>2026-10-24: No data</title></rect><rect class="none" x="31.0" y="57.0" width="8.0" height="3.0"><title>2026-10-25: No data</title></rect><rect class="none" x="41.0" y="57.0" width="8.0" height="3.0"><title>2026-10-26: No data</title></rect><rect class="none" x="51.0" y="57.0" width="8.0" height="3.0"><title>2026-10-27: No data</title></rect><rect class="none" x="61.0" y="57.0" width="8.0" height="3.0"><title>2026-10-28: No data</title></rect><rect class="none" x="71.0" y="57.0" width="8.0" height="3.0"><title>2026-10-29: No data</title></rect><rect class="none" x="81.0" y="57.0" width="8.0" height="3.0"><title>2026-10-30: No data</title></rect><rect class="none" x="91.0" y="57.0" width="8.0" height="3.0"><title>2026-10-31: No data</title></rect><rect class="none" x="101.0" y="57.0" width="8.0" height="3.0"><title>2026-11-01: No data</title></rect><rect class="none" x="111.0" y="57.0" width="8.0" height="3.0"><title>2026-11-02: No data</title></rect><rect class="none" x="121.0" y="57.0" width="8.0" height="3.0"><title>2026-11-03: No data</title></rect><rect class="none" x="131.0" y="57.0" width="8.0" height="3.0"><title>2026-11-04: No data</title></rect><rect class="none" x="141.0" y="57.0" width="8.0" height="3.0"><title>2026-11-05: No data</title></rect><rect class="none" x="151.0" y="57.0" width="8.0" height="3.0"><title>2026-11-06: No data</title></rect><rect class="none" x="161.0" y="57.0" width="8.0" height="3.0"><title>2026-11-07: No data</title></rect><rect class="none" x="171.0" y="57.0" width="8.0" height="3.0"><title>2026-11-08: No data</title></rect><rect class="none" x="181.0" y="57.0" width="8.0" height="3.0"><title>2026-11-09: No data</title></rect><rect class="none" x="191.0" y="57.0" width="8.0" height="3.0"><title>2026-11-10: No data</title></rect><rect class="none" x="201.0" y="57.0" width="8.0" height="3.0"><title>2026-11-11: No data</title></rect><rect class="none" x="211.0" y="57.0" width="8.0" height="3.0"><title>2026-11-12: No data</title></rect><rect class="none" x="221.0" y="57.0" width="8.0" height="3.0"><title>2026-11-13: No data</title></rect><rect class="none" x="231.0" y="57.0" width="8.0" height="3.0"><title>2026-11-14: No data</title></rect><rect class="none" x="241.0" y="57.0" width="8.0" height="3.0"><title>2026-11-15: No data</title></rect><rect class="ok" x="251.0" y="4.8" width="8.0" height="55.2"><title>2026-11-16: 99.60%</title></rect><rect class="ok" x="261.0" y="0.0" width="8.0" height="60.0"><title>2026-11-17: 100.00%</title></rect><rect class="ok" x="271.0" y="0.0" width="8.0" height="60.0"><title>2026-11-18: 100.00%</title></rect><rect class="ok" x="281.0" y="0.0" width="8.0" height="60.0"><title>2026-11-19: 100.00%</title></rect><rect class="ok today" x="291.0" y="2.4" width="8.0" height="57.6"><title>2026-11-20 (today so far): 99.80%</title></rect></g><line class="target" x1="0" y1="6.0" x2="300" y2="6.0"/></svg></div>`,
		},
	}
	tests := []struct {
		name string
		doc  func(t *testing.T) map[string]any
		now  time.Time
		// base turns the full page into the page of the state's base
		// document, before the state's own edits.
		base  []edit
		edits []edit
	}{
		{name: "under 30 days", doc: fixture, now: fixtureNow, base: sinceCards},
		{name: "since", doc: since, now: fixtureNow, base: sinceCards, edits: []edit{
			// The libraries: no figure read.
			{
				from: `<p class="tile-value">2<span class="unit">streams</span></p>
<p class="tile-detail">Now, read every 5 minutes</p>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value">564<span class="unit">films</span></p>`,
				to:   `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value">91<span class="unit">series</span></p>
<p class="tile-detail">2,739 episodes</p>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value">1,234<span class="unit">books</span></p>
<p class="tile-detail">412 authors, in Calibre-Web</p>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value">87<span class="unit">books</span></p>
<p class="tile-detail">1,045 hours of listening, in Audiobookshelf</p>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			// The databases: none reporting.
			{
				from: `<p class="tile-value ok">8<span class="unit">databases</span> <span class="status ok">Up</span></p>
<p class="tile-detail">Seen in the rolling 24 h</p>
<p class="tile-detail">8 up, 1 GiB of data</p>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value ok">8<span class="unit">of 8</span> <span class="status ok">Archiving</span></p>
<p class="tile-detail">1,517 files archived, rolling 24 h</p>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value ok">8<span class="unit">of 8</span> <span class="status ok">Fresh</span></p>
<p class="tile-detail">Nightly, each in the rolling 26 h</p>
<p class="tile-detail">Oldest 19 h 31 min ago</p>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value">30<span class="unit">days</span></p>
<p class="tile-detail">The shortest window of all databases</p>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value ok">8<span class="unit">of 8</span> <span class="status ok">Passed</span></p>
<p class="tile-detail">Weekly, rolling 8 days</p>
<p class="tile-detail">1,031,332 rows compared</p>
<p class="tile-detail">Median 6 min 54 s to a restored copy</p>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value ok">99.97<span class="unit">%</span> <span class="status ok">Met</span></p>
<p class="tile-detail">Worst database, rolling 30 days, target 99.00%</p>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
		}},
		// Every budget below 0, the first card's at exactly 0.
		{name: "exhausted", doc: exhausted, now: fixtureNow, edits: []edit{
			{
				from: `<p class="stat"><span class="big ok">99.96<span class="unit">%</span></span> <span class="status ok">Met</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget left: 91.40%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="ok" x="0.0" y="0.0" width="91.4" height="6.0"/></svg></div>
<p class="meta">91.40% of the error budget left</p>`,
				to: `<p class="stat"><span class="big warn">99.50<span class="unit">%</span></span> <span class="status warn">At risk</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget exhausted"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/></svg></div>
<p class="meta">Exhausted</p>`,
			},
			{
				from: `<p class="stat"><span class="big warn">99.50<span class="unit">%</span></span> <span class="status warn">At risk</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget left: 15.00%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="warn" x="0.0" y="0.0" width="15.0" height="6.0"/></svg></div>
<p class="meta">15.00% of the error budget left</p>`,
				to: `<p class="stat"><span class="big bad">98.00<span class="unit">%</span></span> <span class="status bad">Missed</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget exhausted"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/></svg></div>
<p class="meta">Exhausted</p>`,
			},
			{
				from: `<p class="stat"><span class="big bad">99.10<span class="unit">%</span></span> <span class="status bad">Missed</span></p>`,
				to:   `<p class="stat"><span class="big bad">98.00<span class="unit">%</span></span> <span class="status bad">Missed</span></p>`,
			},
			{
				from: `<p class="stat"><span class="big warn">99.60<span class="unit">%</span></span> <span class="status warn">At risk</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget left: 22.00%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="warn" x="0.0" y="0.0" width="22.0" height="6.0"/></svg></div>
<p class="meta">22.00% of the error budget left</p>`,
				to: `<p class="stat"><span class="big bad">98.00<span class="unit">%</span></span> <span class="status bad">Missed</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget exhausted"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/></svg></div>
<p class="meta">Exhausted</p>`,
			},
			{
				from: `<p class="stat"><span class="big warn">99.50<span class="unit">%</span></span> <span class="status warn">At risk</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget left: 11.00%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="warn" x="0.0" y="0.0" width="11.0" height="6.0"/></svg></div>
<p class="meta">11.00% of the error budget left</p>`,
				to: `<p class="stat"><span class="big bad">98.00<span class="unit">%</span></span> <span class="status bad">Missed</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget exhausted"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/></svg></div>
<p class="meta">Exhausted</p>`,
			},
			{
				from: `<p class="stat"><span class="big warn">99.50<span class="unit">%</span></span> <span class="status warn">At risk</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget left: 9.00%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="warn" x="0.0" y="0.0" width="9.0" height="6.0"/></svg></div>
<p class="meta">9.00% of the error budget left</p>`,
				to: `<p class="stat"><span class="big bad">98.00<span class="unit">%</span></span> <span class="status bad">Missed</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget exhausted"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/></svg></div>
<p class="meta">Exhausted</p>`,
			},
			{
				from: `<p class="stat"><span class="big ok">99.80<span class="unit">%</span></span> <span class="status ok">Met</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget left: 60.00%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="ok" x="0.0" y="0.0" width="60.0" height="6.0"/></svg></div>
<p class="meta">60.00% of the error budget left</p>`,
				to: `<p class="stat"><span class="big bad">98.00<span class="unit">%</span></span> <span class="status bad">Missed</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget exhausted"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/></svg></div>
<p class="meta">Exhausted</p>`,
			},
			{
				from: `<p class="stat"><span class="big bad">98.10<span class="unit">%</span></span> <span class="status bad">Missed</span></p>`,
				to:   `<p class="stat"><span class="big bad">98.00<span class="unit">%</span></span> <span class="status bad">Missed</span></p>`,
			},
			{
				from: `<p class="stat"><span class="big ok">99.90<span class="unit">%</span></span> <span class="status ok">Met</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget left: 90.00%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="ok" x="0.0" y="0.0" width="90.0" height="6.0"/></svg></div>
<p class="meta">90.00% of the error budget left</p>`,
				to: `<p class="stat"><span class="big bad">98.00<span class="unit">%</span></span> <span class="status bad">Missed</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Error budget exhausted"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/></svg></div>
<p class="meta">Exhausted</p>`,
			},
		}},
		{name: "alarms", doc: alarms, now: fixtureNow, edits: []edit{
			// Node homelab-cp-1: not ready, CPU, disk, CPU pressure and network errors.
			{
				from: `<h4>homelab-cp-1 <span class="state ok">Ready</span></h4>`,
				to:   `<h4>homelab-cp-1 <span class="state bad">Not ready</span></h4>`,
			},
			{
				from: `<p class="tile-value ok">31.20<span class="unit">%</span> <span class="status ok">OK</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="CPU: 31.20%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="ok" x="0.0" y="0.0" width="31.2" height="6.0"/></svg></div>`,
				to: `<p class="tile-value bad">96.00<span class="unit">%</span> <span class="status bad">Critical</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="CPU: 96.00%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="bad" x="0.0" y="0.0" width="96.0" height="6.0"/></svg></div>`,
			},
			{
				from: `<p class="tile-value ok">57.50<span class="unit">%</span> <span class="status ok">OK</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Disk: 57.50%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="ok" x="0.0" y="0.0" width="57.5" height="6.0"/></svg></div>`,
				to: `<p class="tile-value warn">90.00<span class="unit">%</span> <span class="status warn">Warning</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Disk: 90.00%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="warn" x="0.0" y="0.0" width="90.0" height="6.0"/></svg></div>`,
			},
			{
				from: `<p class="tile-value ok">4.30<span class="unit">%</span> <span class="status ok">OK</span></p>`,
				to:   `<p class="tile-value bad">30.00<span class="unit">%</span> <span class="status bad">Critical</span></p>`,
			},
			{
				from: `<p class="tile-value ok">0.00<span class="unit">/s</span> <span class="status ok">OK</span></p>`,
				to:   `<p class="tile-value bad">1.50<span class="unit">/s</span> <span class="status bad">Critical</span></p>`,
			},
			// NAS: down, pool unhealthy, CPU unread, load and device errors.
			{
				from: `<h4>NAS <span class="state ok">Up</span></h4>`,
				to:   `<h4>NAS <span class="state bad">Down</span></h4>`,
			},
			{
				from: `<p class="tile-value ok">47.90<span class="unit">%</span> <span class="status ok">OK</span></p>`,
				to:   `<p class="tile-value bad">47.90<span class="unit">%</span> <span class="status bad">Critical</span></p>`,
			},
			{
				from: `<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Pool: 47.90%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="ok" x="0.0" y="0.0" width="47.9" height="6.0"/></svg></div>`,
				to: `<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="Pool: 47.90%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="ok" x="0.0" y="0.0" width="47.9" height="6.0"/></svg></div>
<p class="tile-detail">Unhealthy</p>`,
			},
			{
				from: `<p class="tile-value ok">2.00<span class="unit">%</span> <span class="status ok">OK</span></p>
<div class="meter"><svg viewBox="0 0 100 6" preserveAspectRatio="none" role="img" focusable="false" aria-label="CPU: 2.00%"><rect class="track" x="0.0" y="0.0" width="100.0" height="6.0"/><rect class="ok" x="0.0" y="0.0" width="2.0" height="6.0"/></svg></div>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value ok">0.02 <span class="status ok">OK</span></p>`,
				to:   `<p class="tile-value warn">1.50 <span class="status warn">Warning</span></p>`,
			},
			{
				from: `<p class="tile-value ok">0 <span class="status ok">OK</span></p>`,
				to:   `<p class="tile-value bad">2 <span class="status bad">Critical</span></p>`,
			},
			// Gateway: no data.
			{
				from: `<p class="tile-value">0.63<span class="unit">per second</span></p>`,
				to:   `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value warn">0.59<span class="unit">%</span> <span class="status warn">Warning</span></p>`,
				to:   `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value ok">41<span class="unit">ms</span> <span class="status ok">OK</span></p>`,
				to:   `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			// Argo CD, restarts and volumes.
			{
				from: `<p class="tile-detail">54 Synced, 55 Healthy</p>`,
				to:   `<p class="tile-detail">50 Synced, 55 Healthy</p>`,
			},
			{
				from: `<p class="tile-value ok">3 <span class="status ok">OK</span></p>`,
				to:   `<p class="tile-value bad">25 <span class="status bad">Critical</span></p>`,
			},
			{
				from: `<p class="tile-value ok">35<span class="unit">PVCs</span> <span class="status ok">OK</span></p>
<p class="tile-detail">384 GiB of 1.0 TiB, fullest 80.80%</p>`,
				to: `<p class="tile-value bad">35<span class="unit">PVCs</span> <span class="status bad">Critical</span></p>
<p class="tile-detail">384 GiB of 1.0 TiB, fullest 96.00%</p>`,
			},
			// Databases and backups.
			{
				from: `<p class="tile-value ok">8<span class="unit">databases</span> <span class="status ok">Up</span></p>`,
				to:   `<p class="tile-value bad">8<span class="unit">databases</span> <span class="status bad">Down</span></p>`,
			},
			{
				from: `<p class="tile-detail">8 up, 1 GiB of data</p>`,
				to:   `<p class="tile-detail">7 up</p>`,
			},
			{
				from: `<p class="tile-value ok">8<span class="unit">of 8</span> <span class="status ok">Archiving</span></p>`,
				to:   `<p class="tile-value warn">7<span class="unit">of 8</span> <span class="status warn">Behind</span></p>`,
			},
			{
				from: `<p class="tile-value ok">8<span class="unit">of 8</span> <span class="status ok">Fresh</span></p>`,
				to:   `<p class="tile-value bad">7<span class="unit">of 8</span> <span class="status bad">Stale</span></p>`,
			},
			{
				from: `<p class="tile-value">30<span class="unit">days</span></p>
<p class="tile-detail">The shortest window of all databases</p>`,
				to: `<p class="tile-value none"><span class="status none">No data</span></p>`,
			},
			{
				from: `<p class="tile-value ok">8<span class="unit">of 8</span> <span class="status ok">Passed</span></p>`,
				to: `<p class="tile-value warn">6<span class="unit">of 8</span> <span class="status warn">Overdue</span></p>
<p class="tile-detail">1 overdue, no pass in 8 days</p>
<p class="tile-detail">1 new, not yet tested</p>`,
			},
			{
				from: `<p class="tile-value ok">99.97<span class="unit">%</span> <span class="status ok">Met</span></p>`,
				to:   `<p class="tile-value bad">98.50<span class="unit">%</span> <span class="status bad">Missed</span></p>`,
			},
			// DORA: deploys, lead time, change failure rate and no incident.
			{
				from: `<div class="tile accent ok">`,
				to:   `<div class="tile accent bad">`,
			},
			{
				from: `<p class="tile-value">Elite</p>`,
				to:   `<p class="tile-value">Low</p>`,
			},
			{
				from: `<p class="tile-value ok">709<span class="unit">deploys</span> <span class="status ok">Elite</span></p>
<p class="tile-detail">23.6 a day</p>`,
				to: `<p class="tile-value warn">2<span class="unit">deploys</span> <span class="status warn">Medium</span></p>
<p class="tile-detail">0.1 a day</p>`,
			},
			{
				from: `<p class="tile-value ok">21<span class="unit">min</span> <span class="status ok">Elite</span></p>`,
				to:   `<p class="tile-value warn">10<span class="unit">d</span> <span class="status warn">Medium</span></p>`,
			},
			{
				from: `<p class="tile-value ok">1.30<span class="unit">%</span> <span class="status ok">Elite</span></p>`,
				to:   `<p class="tile-value bad">20.00<span class="unit">%</span> <span class="status bad">Low</span></p>`,
			},
			{
				from: `<div class="tile">`,
				to:   `<div class="tile accent ok">`,
			},
			{
				from: `<p class="tile-value ok">25<span class="unit">min</span> <span class="status ok">Elite</span></p>
<p class="tile-detail">Median of 4 incidents</p>`,
				to: `<p class="tile-value">None <span class="status ok">No incident</span></p>`,
			},
			// Supply chain: an image not verified, the Scorecard score.
			{
				from: `<p class="tile-label">homelab-site</p>
<div class="tile-body">
<p class="tile-value ok">Build L2 <span class="status ok">Verified</span></p>`,
				to: `<p class="tile-label">homelab-site</p>
<div class="tile-body">
<p class="tile-value warn"><span class="status warn">Not verified</span></p>`,
			},
			{
				from: `<p class="tile-value ok">7.5<span class="unit">/ 10</span> <span class="status ok">OK</span></p>`,
				to:   `<p class="tile-value bad">3.9<span class="unit">/ 10</span> <span class="status bad">Critical</span></p>`,
			},
			// Certificates: renewal late, expiring.
			{
				from: `<p class="tile-value ok">39<span class="unit">days</span> <span class="status ok">Valid</span></p>`,
				to:   `<p class="tile-value warn">14<span class="unit">days</span> <span class="status warn">Renewal late</span></p>`,
			},
			{
				from: `<p class="tile-value ok">82<span class="unit">days</span> <span class="status ok">Valid</span></p>`,
				to:   `<p class="tile-value bad">3<span class="unit">days</span> <span class="status bad">Expiring</span></p>`,
			},
		}},
		// The collector has not pushed for 2 hours.
		{name: "stale-live", doc: fixture, now: fixtureNow.Add(2 * time.Hour), base: sinceCards, edits: []edit{
			{
				from: `<p class="meta">Updated <time datetime="2026-11-20T17:00:00&#43;01:00">20 November 2026, 17:00</time> (Zurich time).</p>`,
				to: `<p class="meta">Updated <time datetime="2026-11-20T17:00:00&#43;01:00">20 November 2026, 17:00</time> (Zurich time).</p>
<p class="meta stale">Live figures from <time datetime="2026-11-20T17:00:00&#43;01:00">20 November 2026, 17:00</time> (Zurich time): the collector has stopped pushing.</p>`,
			},
		}},
		// The cluster, project and Scorecard blocks are older than the
		// snapshot.
		{name: "stale-blocks", doc: staleBlocks, now: fixtureNow, base: sinceCards, edits: []edit{
			{
				from: `<p class="tile-detail">Logs and traces expire, not backed up</p>
</div>
</div>
</div>
<p class="meta">As of <time datetime="2026-11-20T17:00:00&#43;01:00">20 November 2026, 17:00</time>.</p>`,
				to: `<p class="tile-detail">Logs and traces expire, not backed up</p>
</div>
</div>
</div>
<p class="meta stale">Figures from <time datetime="2026-11-20T16:50:00&#43;01:00">20 November 2026, 16:50</time> (Zurich time): this card is not updating.</p>`,
			},
			{
				from: `<p class="meta">As of <time datetime="2026-11-20T16:52:00&#43;01:00">20 November 2026, 16:52</time>.</p>`,
				to:   `<p class="meta stale">Figures from <time datetime="2026-11-20T15:00:00&#43;01:00">20 November 2026, 15:00</time> (Zurich time): this card is not updating.</p>`,
			},
			{
				from: `<p class="meta">As of <time datetime="2026-11-20T16:30:00&#43;01:00">20 November 2026, 16:30</time>.</p>`,
				to:   `<p class="meta stale">Figures from <time datetime="2026-11-20T15:00:00&#43;01:00">20 November 2026, 15:00</time> (Zurich time): this card is not updating.</p>`,
			},
		}},
	}
	full := page(t, fullDaily(t))
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			h := newHarness(t)
			if code := h.pushDoc(t, tc.doc(t)); code != http.StatusNoContent {
				t.Fatalf("push = %d", code)
			}
			h.now = tc.now
			rec := h.get(t, http.MethodGet, "/")
			if rec.Code != http.StatusOK {
				t.Fatalf("GET / = %d", rec.Code)
			}
			got := rec.Body.String()
			checkMarkup(t, got)
			want := applyEdits(t, applyEdits(t, full, tc.base), tc.edits)
			if diff := cmp.Diff(want, got); diff != "" {
				t.Errorf("GET / mismatch (-want +got):\n%s", diff)
			}
		})
	}
}
