package usage

import (
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"
)

const hermesNousHost = "nousresearch.com"

func hermesStatePaths() []string {
	h := homeDir()
	native := filepath.Join(h, ".hermes"+os.Getenv("HERMES_DATA_DIR_SUFFIX"))
	configured := strings.TrimSpace(os.Getenv("HERMES_HOME"))
	home := native
	if configured != "" {
		home = ExpandPath(configured)
	}
	root := native
	if !isRelativeTo(resolvePath(home), resolvePath(native)) {
		if filepath.Base(filepath.Dir(home)) == "profiles" {
			root = filepath.Dir(filepath.Dir(home))
		} else {
			root = home
		}
	}
	roots := []string{}
	seenRoots := map[string]bool{}
	for _, r := range []string{root, native, filepath.Join(h, ".hermes")} {
		if !seenRoots[r] {
			seenRoots[r] = true
			roots = append(roots, r)
		}
	}
	candidates := []string{filepath.Join(home, "state.db")}
	for _, r := range roots {
		candidates = append(candidates, filepath.Join(r, "state.db"))
	}
	for _, r := range roots {
		profDir := filepath.Join(r, "profiles")
		if entries, err := os.ReadDir(profDir); err == nil {
			var names []string
			for _, e := range entries {
				if dirExists(filepath.Join(profDir, e.Name())) {
					names = append(names, e.Name())
				}
			}
			sort.Strings(names)
			for _, n := range names {
				candidates = append(candidates, filepath.Join(profDir, n, "state.db"))
			}
		}
	}
	var paths []string
	seen := map[string]bool{}
	for _, c := range candidates {
		if !fileExists(c) {
			continue
		}
		resolved := resolvePath(c)
		if !seen[resolved] {
			seen[resolved] = true
			paths = append(paths, c)
		}
	}
	return paths
}

// A recorded endpoint takes precedence over a provider alias. In particular,
// a compatible API is not a ChatGPT subscription, and a model name alone
// doesn't tell us who billed an unknown gateway.
var hermesProviders = map[string]string{
	"": "hermes", "nous": "hermes", "openai-api": "hermes",
	"anthropic": "claude", "openai-codex": "codex", "xai": "grok", "xai-oauth": "grok",
	"kimi": "kimi", "kimi-coding": "kimi", "kimi-coding-cn": "kimi", "kimi-for-coding": "kimi", "moonshot": "kimi",
	"meta-ai": "muse", "mistral": "vibe", "lmstudio": "local", "ollama-cloud": "ollama",
	"minimax": "minimax", "minimax-oauth": "minimax", "minimax-cn": "minimax", "qwen": "qwen", "qwen-oauth": "qwen",
	"deepseek": "deepseek", "kimchi": "kimchi", "openrouter": "openrouter", "synthetic": "synthetic", "zai": "zai",
}

func hermesRouteOwner(provider, baseURL, model string) string {
	u := strings.TrimSpace(baseURL)
	if u == "" {
		return hermesProviders[strings.ToLower(strings.TrimSpace(provider))]
	}
	host := URLHost(u)
	if host == hermesNousHost || strings.HasSuffix(host, "."+hermesNousHost) {
		return "hermes"
	}
	switch host {
	case "api.openai.com":
		return "hermes"
	case "chatgpt.com":
		return "codex"
	case "api.anthropic.com":
		return "claude"
	case "api.x.ai", "cli-chat-proxy.grok.com":
		return "grok"
	case "api.meta.ai":
		return "muse"
	case "api.mistral.ai":
		return "vibe"
	}
	owner := EndpointOwner(u)
	if owner == "local" {
		return ClaudeCodeOwner(model, true, u)
	}
	return owner
}

// sqliteQueryEach decodes SQLite numbers as float64. Hermes writes Unix
// seconds; unlike LocalDay, we must never treat a missing time as today.
func hermesStampDay(stamp, now float64) string {
	if stamp > 0 && stamp <= now {
		day, _ := LocalDay(stamp)
		return day
	}
	return ""
}

func hermesCounterDay(first, last, now float64) string {
	day := hermesStampDay(first, now)
	if day != "" && first <= last && day == hermesStampDay(last, now) {
		return day
	}
	return ""
}

func hermesTrustedSum(col string) string {
	return fmt.Sprintf("SUM(CASE WHEN typeof(%s) IN ('integer', 'real') AND %s >= 0 AND %s < %d THEN %s ELSE 0 END)", col, col, col, int64(NumberCeiling), col)
}

type hermesHarnessSnapshot struct {
	byOwner    map[string][]UsageRow
	unreadable []string
}

type hermesUsageKey struct {
	sid, model, provider, url, mode, task string
}

type hermesCharge struct {
	hermesUsageKey
	day, owner string
	counts     [4]int64
}

type hermesSession struct {
	hermesCharge
	started   string
	automated bool
}

type hermesPromptKey struct{ sid, stamp string }

type hermesProfile struct {
	sessions         map[string]*hermesSession
	usage            []hermesCharge
	prompts          map[hermesPromptKey]UsageRow
	hasTotals, dated bool
}

// Only constants from the reader are used as column names. Old databases
// lack some or all billing dimensions; an upgraded copy has empty strings.
func hermesColumn(cols map[string]bool, name, fallback string) string {
	if cols[name] {
		return name
	}
	return fallback
}

func hermesDimension(cols map[string]bool, name string) string {
	return "COALESCE(" + hermesColumn(cols, name, "NULL") + ", '')"
}

func readHermesProfile(path string) (*hermesProfile, error) {
	sess, err := sqliteTableColumns(path, "sessions")
	if err != nil {
		return nil, err
	}
	usage, err := sqliteTableColumns(path, "session_model_usage")
	if err != nil {
		return nil, err
	}
	msg, err := sqliteTableColumns(path, "messages")
	if err != nil {
		return nil, err
	}
	p := &hermesProfile{
		sessions: make(map[string]*hermesSession), prompts: make(map[hermesPromptKey]UsageRow),
		dated: usage["first_seen"] || usage["last_seen"],
	}
	var totals, sums []string
	for _, name := range []string{"input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"} {
		p.hasTotals = p.hasTotals || sess[name]
		totals = append(totals, hermesColumn(sess, name, "0")+" AS "+name)
		if usage[name] {
			sums = append(sums, hermesTrustedSum(name))
		} else {
			sums = append(sums, "0")
		}
	}

	// One read-only statement keeps the session balances, model counters and
	// prompts in the same SQLite snapshot. Discard the whole profile on error.
	query := fmt.Sprintf(`
		SELECT 'session' AS kind, id AS sid, COALESCE(%s, 'unknown') AS model,
		       %s AS provider, %s AS url, '' AS mode, '' AS task,
		       started_at AS first_stamp, %s AS last_stamp, %s,
		       %s AS source, %s AS created_source, 0 AS prompts
		FROM sessions
		UNION ALL
		SELECT 'prompt', session_id, '', '', '', '', '',
		       CASE WHEN typeof(timestamp) IN ('integer','real') THEN timestamp END, NULL,
		       0, 0, 0, 0, NULL, NULL, COUNT(*)
		FROM messages WHERE role = 'user' AND COALESCE(%s, 0) = 0 GROUP BY 2, 8`,
		hermesColumn(sess, "model", "NULL"), hermesDimension(sess, "billing_provider"), hermesDimension(sess, "billing_base_url"),
		hermesColumn(sess, "ended_at", "started_at"), strings.Join(totals, ", "),
		hermesColumn(sess, "source", "NULL"), hermesColumn(sess, "created_source", "NULL"), hermesColumn(msg, "_compressed_summary", "0"))
	if len(usage) != 0 {
		query += fmt.Sprintf(`
			UNION ALL SELECT * FROM (
			  SELECT 'usage', session_id, COALESCE(model, 'unknown'), %s, %s, %s, %s,
			         MIN(%s) AS first_stamp, MAX(%s), %s, NULL, NULL, 0
			  FROM session_model_usage GROUP BY 2, 3, 4, 5, 6, 7
			  ORDER BY first_stamp IS NULL, first_stamp, 2, 3
			)`, hermesDimension(usage, "billing_provider"), hermesDimension(usage, "billing_base_url"),
			hermesDimension(usage, "billing_mode"), hermesDimension(usage, "task"),
			hermesColumn(usage, "first_seen", "NULL"), hermesColumn(usage, "last_seen", "NULL"), strings.Join(sums, ", "))
	}

	now := float64(time.Now().UnixNano()) / 1e9
	firstOwner := map[string]string{}
	err = sqliteQueryEach(path, query, sqliteDefaultTimeout, func(r map[string]any) error {
		sid := Str(r["sid"])
		first, _ := r["first_stamp"].(float64)
		last, _ := r["last_stamp"].(float64)
		if r["kind"] == "prompt" {
			p.prompts[hermesPromptKey{sid, Str(r["first_stamp"])}] = UsageRow{Day: hermesStampDay(first, now), Prompts: Number(r["prompts"])}
			return nil
		}
		k := hermesUsageKey{sid, Str(r["model"]), Str(r["provider"]), Str(r["url"]), Str(r["mode"]), Str(r["task"])}
		c := hermesCharge{
			hermesUsageKey: k, owner: hermesRouteOwner(k.provider, k.url, k.model),
			counts: [4]int64{TokenCount(r["input_tokens"]), TokenCount(r["output_tokens"]), TokenCount(r["cache_read_tokens"]), TokenCount(r["cache_write_tokens"])},
		}
		if r["kind"] == "usage" {
			if _, exists := firstOwner[sid]; !exists && k.task == "" {
				firstOwner[sid] = c.owner
			}
			c.day = hermesCounterDay(first, last, now)
			p.usage = append(p.usage, c)
			return nil
		}
		if r["last_stamp"] == nil { // A still-open session could have accrued usage up to now.
			last = now
		}
		c.day = hermesCounterDay(first, last, now)
		s := &hermesSession{hermesCharge: c, started: hermesStampDay(first, now)}
		for _, origin := range []any{r["source"], r["created_source"]} {
			if origin == "subagent" || origin == "cron" || origin == "tool" {
				s.automated = true
			}
		}
		p.sessions[sid] = s
		return nil
	})
	if err != nil {
		return nil, err
	}
	// A recorded session route owns its prompts. Otherwise use its first
	// main request, never a title, summary or other auxiliary task.
	for sid, s := range p.sessions {
		if s.provider == "" && s.url == "" {
			if owner, ok := firstOwner[sid]; ok {
				s.owner = owner
			} else if len(usage) != 0 && (sess["billing_provider"] || sess["billing_base_url"]) && s.counts == [4]int64{} {
				s.owner = ""
			}
		}
	}
	return p, nil
}

func loadHermesHarnessSnapshot() *hermesHarnessSnapshot {
	snap := &hermesHarnessSnapshot{byOwner: map[string][]UsageRow{}}
	owners := map[string]string{}
	seenUsage := map[hermesUsageKey]bool{}
	seenPrompts := map[hermesPromptKey]bool{}
	balances := map[string]hermesCharge{}
	attributed := map[string][4]int64{}
	add := func(owner, sid string, row UsageRow) {
		if owner == "" {
			return
		}
		// A resumed copy can add spend but cannot acquire the session again.
		if owners[sid] == owner && row.HasSession {
			row.Session = "hermes:" + sid
		} else {
			row.HasSession = false
		}
		snap.byOwner[owner] = append(snap.byOwner[owner], row)
	}
	charge := func(c hermesCharge) {
		if c.counts == [4]int64{} {
			return
		}
		if c.model == "" {
			c.model = "hermes"
		}
		add(c.owner, c.sid, UsageRow{
			Day: c.day, HasSession: c.task == "", Provider: c.provider, Model: c.model,
			InputTokens: c.counts[0], OutputTokens: c.counts[1], CacheRead: c.counts[2], CacheWrite: c.counts[3],
		})
	}
	for _, path := range hermesStatePaths() {
		p, err := readHermesProfile(path)
		if err != nil {
			snap.unreadable = append(snap.unreadable, fmt.Sprintf("%s: %v", path, err))
			continue
		}
		for sid, s := range p.sessions {
			if _, exists := owners[sid]; !exists {
				owners[sid] = s.owner
				add(s.owner, sid, UsageRow{Day: s.started, HasSession: true, Model: s.model})
			}
			if _, exists := balances[sid]; !exists && p.hasTotals {
				balances[sid] = s.hermesCharge
			}
		}
		for _, c := range p.usage {
			s := p.sessions[c.sid]
			if s == nil || seenUsage[c.hermesUsageKey] {
				continue
			}
			// The first copy reserves the key even for a zero counter.
			seenUsage[c.hermesUsageKey] = true
			if !p.dated {
				c.day = s.day
			}
			if c.task == "" || c.task == "voice_chat" {
				used := attributed[c.sid]
				for i, count := range c.counts {
					used[i] += count
				}
				attributed[c.sid] = used
			}
			charge(c)
		}
		for k, row := range p.prompts {
			s := p.sessions[k.sid]
			if s == nil || seenPrompts[k] {
				continue
			}
			seenPrompts[k] = true
			if !s.automated {
				row.HasSession, row.Model = true, s.model
				add(s.owner, k.sid, row)
			}
		}
	}
	// A copy may already have split an older session balance into models.
	// Subtract main and voice counters across *all* routes, even unknown ones.
	for sid, c := range balances {
		for i, used := range attributed[sid] {
			c.counts[i] = max(0, c.counts[i]-used)
		}
		charge(c)
	}
	return snap
}

func HermesHarnessSources() []string {
	paths := hermesStatePaths()
	out := make([]string, len(paths))
	for i, p := range paths {
		out[i] = resolvePath(p)
	}
	return out
}

func hermesHarness(snap *SharedSnapshot) *hermesHarnessSnapshot {
	if snap == nil {
		return loadHermesHarnessSnapshot()
	}
	snap.hermesOnce.Do(func() {
		snap.withScanSlot(func() {
			snap.hermesSnap = loadHermesHarnessSnapshot()
		})
	})
	return snap.hermesSnap
}

func HermesHarnessRows(snap *SharedSnapshot, owner string) ([]UsageRow, []string) {
	hs := hermesHarness(snap)
	return hs.byOwner[owner], hs.unreadable
}

// Invalidate only scans that can contain Hermes' old per-profile counts.
const hermesSessionKey = "id-routes-v2"

type hermesStats struct {
	own, byProvider map[string]any
	unreadable      []string
}

func loadHermesStats(opts CollectOptions) hermesStats {
	sources := HermesHarnessSources()
	if len(sources) == 0 {
		return hermesStats{}
	}
	var unreadable []string
	stats, _ := CachedScan("hermes", sources, ScanMaxAge(opts.Force, opts.LimitsOnly), func() (map[string]any, bool) {
		hs := hermesHarness(opts.Snapshot)
		unreadable = hs.unreadable
		// Cache only aggregates, never session IDs, paths or billing URLs.
		// Local and Ollama apply their own labels and filters to the raw rows.
		byProvider := map[string]any{}
		own := EmptyStats()
		for owner, rows := range hs.byOwner {
			if owner == "local" || owner == "ollama" {
				continue
			}
			st := NewStats()
			addRows(st, nil, rows)
			if owner == "hermes" {
				own = st.Snapshot()
			} else {
				byProvider[owner] = st.Snapshot()
			}
		}
		own["byProvider"] = byProvider
		return own, len(unreadable) == 0
	}, map[string]any{"hermesSessionKey": hermesSessionKey})
	byProvider := Obj(stats["byProvider"])
	delete(stats, "byProvider")
	return hermesStats{own: stats, byProvider: byProvider, unreadable: unreadable}
}

func cachedHermesStats(opts CollectOptions) hermesStats {
	snap := opts.Snapshot
	if snap == nil {
		return loadHermesStats(opts)
	}
	// A forced update must bypass the previous cache, not rebuild it for each
	// provider. A standalone --force has no shared snapshot and always scans.
	snap.hermesStatsOnce.Do(func() { snap.hermesStats = loadHermesStats(opts) })
	return snap.hermesStats
}

// Several Hermes aliases may bill the same collector. Attach it once, after
// the registry is built. Local and Ollama use their own labels and filters.
func init() {
	seen := map[string]bool{"hermes": true, "local": true, "ollama": true}
	for _, owner := range hermesProviders {
		if !seen[owner] {
			Agents[owner] = withHermes(Agents[owner])
			seen[owner] = true
		}
	}
}

// Add device usage after native scans and probes, not to their caches. An
// account-wide meter (OpenRouter /activity) already covers every client.
func withHermes(collect CollectorFunc) CollectorFunc {
	return func(opts CollectOptions) (map[string]any, error) {
		rec, err := collect(opts)
		if err != nil || rec["scope"] == "account" {
			return rec, err
		}
		extra := cachedHermesStats(opts).byProvider[Str(rec["id"])]
		if stats, ok := extra.(map[string]any); ok {
			rec = MergeStats(rec, stats)
			rec["ready"], rec["hasLocalStats"] = true, true
		}
		return rec, nil
	}
}

func collectHermes(opts CollectOptions) map[string]any {
	rec := BaseRecord("hermes", "Hermes", nil)
	hs := cachedHermesStats(opts)
	mergeInto(rec, hs.own)
	hasLocal := hasModelUsage(hs.own) || Number(hs.own["totalSessions"]) > 0 || Number(hs.own["totalPrompts"]) > 0
	rec["hasLocalStats"] = hasLocal
	rec["ready"] = hasLocal || len(hs.unreadable) > 0
	if len(hs.unreadable) > 0 {
		rec["usageStatusText"] = "Hermes unavailable"
		rec["authHelpText"] = "Couldn't read Hermes' state.db (" + strings.Join(hs.unreadable, "; ") + ")."
	}
	return rec
}
