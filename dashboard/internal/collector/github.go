package collector

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/trace"

	"github.com/ned-si/homelab/dashboard/internal/snapshot"
	"github.com/ned-si/homelab/dashboard/internal/telemetry"
)

// ciSlice is the span of one listing of the CI median's runs; runsCap is
// the most results the runs API returns for one filter.
const (
	ciSlice = 24 * time.Hour
	runsCap = 1000
)

// mergedBase is the branch a pull request counts for once merged into.
const mergedBase = "main"

// ErrTokenRejected is returned when GitHub answers 401 to the token.
var ErrTokenRejected = errors.New("github token rejected")

// RateLimitError is returned on a 403 or 429 with no calls left.
type RateLimitError struct {
	// Reset is when GitHub resets the quota.
	Reset time.Time
}

func (e *RateLimitError) Error() string {
	return "github rate limit exhausted until " + e.Reset.UTC().Format(time.RFC3339)
}

// GitHub reads the project figures from the public GitHub API.
type GitHub struct {
	// BaseURL is the API root, https://api.github.com in production.
	BaseURL string
	// Repo is owner/name.
	Repo string
	// Workflow is the file name of the CI workflow.
	Workflow string
	// TokenFile holds the token; a missing file means anonymous calls.
	TokenFile string
	// UserAgent identifies the app and its version.
	UserAgent string
	// Client makes the calls; its Timeout bounds each one.
	Client *http.Client
	// Remaining, when set, receives X-RateLimit-Remaining of every answer.
	Remaining func(n int)

	// calls counts the requests and remaining holds the last
	// X-RateLimit-Remaining plus one (0: none yet), for the cycle span.
	calls, remaining atomic.Int64
}

// token reads the token file; an absent file is no token.
func (g *GitHub) token() (string, error) {
	if g.TokenFile == "" {
		return "", nil
	}
	b, err := os.ReadFile(g.TokenFile)
	if errors.Is(err, fs.ErrNotExist) {
		return "", nil
	}
	if err != nil {
		return "", fmt.Errorf("read the token: %w", err)
	}
	return strings.TrimSpace(string(b)), nil
}

// HasToken reports whether a token is configured.
func (g *GitHub) HasToken() bool {
	t, err := g.token()
	return err == nil && t != ""
}

func (g *GitHub) get(ctx context.Context, token, path string, out any) error {
	return g.do(ctx, token, http.MethodGet, path, nil, out)
}

func (g *GitHub) do(ctx context.Context, token, method, path string, body []byte, out any) (err error) {
	route, _, _ := strings.Cut(path, "?")
	ctx, span := telemetry.Tracer().Start(ctx, "github.request",
		trace.WithSpanKind(trace.SpanKindClient),
		trace.WithAttributes(
			attribute.String("http.request.method", method),
			attribute.String("url.template", route),
		))
	g.calls.Add(1)
	defer func() {
		countFigure(ctx, err)
		if err != nil {
			span.SetStatus(codes.Error, err.Error())
		}
		span.End()
	}()
	var rd io.Reader
	if body != nil {
		rd = bytes.NewReader(body)
	}
	req, err := http.NewRequestWithContext(ctx, method, g.BaseURL+path, rd)
	if err != nil {
		return err
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	req.Header.Set("Accept", "application/vnd.github+json")
	req.Header.Set("User-Agent", g.UserAgent)
	req.Header.Set("X-GitHub-Api-Version", "2022-11-28")
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := g.Client.Do(req)
	if err != nil {
		return err
	}
	defer func() { _ = resp.Body.Close() }()
	span.SetAttributes(
		attribute.Int("http.response.status_code", resp.StatusCode),
		attribute.Bool("app.etag_hit", resp.StatusCode == http.StatusNotModified),
	)
	remaining, rerr := strconv.Atoi(resp.Header.Get("X-RateLimit-Remaining"))
	if rerr == nil {
		span.SetAttributes(attribute.Int("app.ratelimit_remaining", remaining))
		g.remaining.Store(int64(remaining) + 1)
		if g.Remaining != nil {
			g.Remaining(remaining)
		}
	}
	switch {
	case resp.StatusCode == http.StatusUnauthorized && token != "":
		return ErrTokenRejected
	case (resp.StatusCode == http.StatusForbidden || resp.StatusCode == http.StatusTooManyRequests) &&
		rerr == nil && remaining == 0:
		reset, err := strconv.ParseInt(resp.Header.Get("X-RateLimit-Reset"), 10, 64)
		if err != nil {
			return fmt.Errorf("status %d, rate limited without a reset time", resp.StatusCode)
		}
		return &RateLimitError{Reset: time.Unix(reset, 0)}
	case resp.StatusCode != http.StatusOK:
		return fmt.Errorf("status %d", resp.StatusCode)
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, 4<<20)).Decode(out); err != nil {
		return fmt.Errorf("decode: %w", err)
	}
	return nil
}

func utc(t time.Time) string {
	return t.UTC().Format("2006-01-02T15:04:05Z")
}

func (g *GitHub) mergedCount(ctx context.Context, token, figure, span, extra string) (int, error) {
	q := url.Values{
		"q":        {fmt.Sprintf("repo:%s is:pr is:merged base:%s merged:%s%s", g.Repo, mergedBase, span, extra)},
		"per_page": {"1"},
	}
	var r struct {
		TotalCount        int  `json:"total_count"`
		IncompleteResults bool `json:"incomplete_results"`
	}
	if err := g.get(ctx, token, "/search/issues?"+q.Encode(), &r); err != nil {
		return 0, &figureError{figure, err}
	}
	if r.IncompleteResults {
		return 0, &figureError{figure, errors.New("GitHub search returned incomplete results")}
	}
	return r.TotalCount, nil
}

// Project reads the figures from start, inclusive, to end, exclusive: pull
// requests merged into main (the deploys), Renovate's share of them, the
// median wall time of the successful CI runs and the last CI runs on main.
// The search API's total_count is exact, so no page limit applies to the
// counts. The CI median needs the token, as do the DORA figures, which are
// left nil.
func (g *GitHub) Project(ctx context.Context, start, end time.Time) (snapshot.Project, error) {
	var p snapshot.Project
	var ciErr error
	token, err := g.token()
	if err != nil {
		return p, &figureError{"github", err}
	}
	span := utc(start) + ".." + utc(end.Add(-time.Second))
	if p.PRsMerged30d, err = g.mergedCount(ctx, token, "prs_merged_30d", span, ""); err != nil {
		return p, err
	}
	renovate, err := g.mergedCount(ctx, token, "renovate_share_30d", span, " author:app/renovate")
	if err != nil {
		return p, err
	}
	p.RenovateShare30d = snapshot.SharePercent(renovate, p.PRsMerged30d)

	if token != "" {
		walls, err := g.ciWalls(ctx, token, start, end)
		switch {
		case errors.Is(err, errRunsCap):
			return p, err
		case err != nil:
			// The rest of the block stays valid: the caller decides whether
			// a null median is acceptable.
			ciErr = err
		default:
			m := snapshot.RoundSeconds(snapshot.Median(walls))
			p.CIMedianSeconds30d = &m
		}
	}
	p.Deploys30d = p.PRsMerged30d
	if p.CIRuns, err = g.ciRuns(ctx, token); err != nil {
		return p, err
	}
	p.AsOf = snapshot.FormatTime(end)
	return p, ciErr
}

// errRunsCap marks a slice of runs at the API's cap, which no retry fixes.
var errRunsCap = errors.New("runs cap reached")

// ciMedianOnly reports whether err is a transient failure of the CI median
// alone, the one figure that may stay null on a first refresh.
func ciMedianOnly(err error) bool {
	var fe *figureError
	return errors.As(err, &fe) && fe.figure == "ci_median_seconds_30d" && !errors.Is(err, errRunsCap)
}

// ciWalls returns the wall time of every successful CI run created from
// start, inclusive, to end, exclusive, listed in 24-hour slices so no
// slice reaches the runs API's cap of 1,000 results.
func (g *GitHub) ciWalls(ctx context.Context, token string, start, end time.Time) ([]float64, error) {
	var walls []float64
	for s := start; s.Before(end); s = s.Add(ciSlice) {
		e := s.Add(ciSlice)
		if e.After(end) {
			e = end
		}
		for page := 1; ; page++ {
			q := url.Values{
				"status":                {"success"},
				"created":               {utc(s) + ".." + utc(e.Add(-time.Second))},
				"per_page":              {"100"},
				"page":                  {strconv.Itoa(page)},
				"exclude_pull_requests": {"true"},
			}
			var r struct {
				TotalCount   int `json:"total_count"`
				WorkflowRuns []struct {
					RunStartedAt string `json:"run_started_at"`
					UpdatedAt    string `json:"updated_at"`
				} `json:"workflow_runs"`
			}
			path := fmt.Sprintf("/repos/%s/actions/workflows/%s/runs?%s", g.Repo, g.Workflow, q.Encode())
			if err := g.get(ctx, token, path, &r); err != nil {
				return nil, &figureError{"ci_median_seconds_30d", err}
			}
			if r.TotalCount >= runsCap {
				return nil, &figureError{"ci_median_seconds_30d",
					fmt.Errorf("%w: %d runs from %s, at the API's cap of %d", errRunsCap, r.TotalCount, utc(s), runsCap)}
			}
			for _, run := range r.WorkflowRuns {
				if run.RunStartedAt == "" {
					continue
				}
				started, err1 := time.Parse(time.RFC3339, run.RunStartedAt)
				updated, err2 := time.Parse(time.RFC3339, run.UpdatedAt)
				if err := errors.Join(err1, err2); err != nil {
					return nil, &figureError{"ci_median_seconds_30d", err}
				}
				walls = append(walls, updated.Sub(started).Seconds())
			}
			if len(r.WorkflowRuns) < 100 || page*100 >= r.TotalCount {
				break
			}
		}
	}
	if len(walls) == 0 {
		return nil, &figureError{"ci_median_seconds_30d", errors.New("no successful run in the window")}
	}
	return walls, nil
}

// prRE finds the pull request number GitHub appends to a merged title.
var prRE = regexp.MustCompile(`\(#(\d+)\)`)

// ciRuns returns the last completed runs of the CI workflow on main, newest
// first.
func (g *GitHub) ciRuns(ctx context.Context, token string) ([]snapshot.CIRun, error) {
	q := url.Values{
		"branch":                {mergedBase},
		"event":                 {"push"},
		"status":                {"completed"},
		"per_page":              {strconv.Itoa(snapshot.MaxCIRuns)},
		"exclude_pull_requests": {"true"},
	}
	var r struct {
		WorkflowRuns []struct {
			RunNumber    int    `json:"run_number"`
			Conclusion   string `json:"conclusion"`
			HeadSHA      string `json:"head_sha"`
			RunStartedAt string `json:"run_started_at"`
			UpdatedAt    string `json:"updated_at"`
			HeadCommit   struct {
				Message string `json:"message"`
			} `json:"head_commit"`
		} `json:"workflow_runs"`
	}
	path := fmt.Sprintf("/repos/%s/actions/workflows/%s/runs?%s", g.Repo, g.Workflow, q.Encode())
	if err := g.get(ctx, token, path, &r); err != nil {
		return nil, &figureError{"ci_runs", err}
	}
	runs := []snapshot.CIRun{}
	for _, run := range r.WorkflowRuns {
		if len(runs) == snapshot.MaxCIRuns {
			break
		}
		started, err1 := time.Parse(time.RFC3339, run.RunStartedAt)
		updated, err2 := time.Parse(time.RFC3339, run.UpdatedAt)
		if err := errors.Join(err1, err2); err != nil {
			return nil, &figureError{"ci_runs", err}
		}
		if len(run.HeadSHA) < 7 {
			return nil, &figureError{"ci_runs", fmt.Errorf("run %d: head_sha %q", run.RunNumber, run.HeadSHA)}
		}
		c := snapshot.CIRun{
			Run:             run.RunNumber,
			Result:          result(run.Conclusion),
			Commit:          strings.ToLower(run.HeadSHA[:7]),
			StartedAt:       snapshot.FormatTime(started),
			DurationSeconds: min(86400, max(0, int(updated.Sub(started).Seconds()))),
		}
		title, _, _ := strings.Cut(run.HeadCommit.Message, "\n")
		if m := prRE.FindAllStringSubmatch(title, -1); m != nil {
			if n, err := strconv.Atoi(m[len(m)-1][1]); err == nil && n > 0 {
				c.PR = &n
			}
		}
		runs = append(runs, c)
	}
	return runs, nil
}

func result(conclusion string) string {
	switch conclusion {
	case snapshot.RunSuccess, snapshot.RunFailure, snapshot.RunCancelled:
		return conclusion
	}
	return snapshot.RunOther
}
