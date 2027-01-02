package usage

import (
	"encoding/json"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

func writeJSONL(t *testing.T, path string, lines []any) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatalf("mkdir %s: %v", path, err)
	}
	var out []byte
	for _, line := range lines {
		b, err := json.Marshal(line)
		if err != nil {
			t.Fatalf("marshal line: %v", err)
		}
		out = append(out, b...)
		out = append(out, '\n')
	}
	if err := os.WriteFile(path, out, 0o644); err != nil {
		t.Fatalf("write %s: %v", path, err)
	}
}

func TestPiSessionsForkDedupAndSnapshot(t *testing.T) {
	home := setupIsolatedHome(t)
	now := time.Now().UTC().Format("2006-01-02T15:04:05.000Z")
	sessDir := filepath.Join(home, ".pi", "agent", "sessions")
	parentPath := filepath.Join(sessDir, "parent.jsonl")
	forkPath := filepath.Join(sessDir, "fork.jsonl")

	writeJSONL(t, parentPath, []any{
		map[string]any{"type": "session", "id": "parent", "timestamp": now},
		map[string]any{"type": "message", "id": "u1", "timestamp": now, "message": map[string]any{"role": "user", "content": "hi"}},
		map[string]any{"type": "message", "id": "a1", "timestamp": now, "message": map[string]any{
			"role": "assistant", "provider": "anthropic", "model": "claude-sonnet-4-6",
			"usage": map[string]any{"input": 500, "output": 100},
		}},
		// Unanswered prompt in parent that fork answers on OpenAI:
		map[string]any{"type": "message", "id": "u2", "timestamp": now, "message": map[string]any{"role": "user", "content": "next"}},
	})
	writeJSONL(t, forkPath, []any{
		map[string]any{"type": "session", "id": "fork", "parentSession": parentPath, "timestamp": now},
		map[string]any{"type": "message", "id": "u1", "timestamp": now, "message": map[string]any{"role": "user", "content": "hi"}},
		map[string]any{"type": "message", "id": "a1", "timestamp": now, "message": map[string]any{
			"role": "assistant", "provider": "anthropic", "model": "claude-sonnet-4-6",
			"usage": map[string]any{"input": 500, "output": 100},
		}},
		map[string]any{"type": "message", "id": "u2", "timestamp": now, "message": map[string]any{"role": "user", "content": "next"}},
		map[string]any{"type": "message", "id": "a2", "timestamp": now, "message": map[string]any{
			"role": "assistant", "provider": "openai", "model": "gpt-5.4",
			"usage": map[string]any{"input": 300, "output": 50},
		}},
	})

	snap := NewSharedSnapshot(true)
	claudeRows, ok := ScanPiSessions(snap, func(p, m string, _ map[string]any) bool { return p == "anthropic" }, nil)
	if !ok {
		t.Fatalf("claude pi scan incomplete")
	}
	openaiRows, ok := ScanPiSessions(snap, func(p, m string, _ map[string]any) bool { return p == "openai" }, nil)
	if !ok {
		t.Fatalf("openai pi scan incomplete")
	}

	var clTok, clPrompts int64
	for _, r := range claudeRows {
		clTok += r.InputTokens + r.OutputTokens
		clPrompts += r.Prompts
	}
	var oaTok, oaPrompts int64
	for _, r := range openaiRows {
		oaTok += r.InputTokens + r.OutputTokens
		oaPrompts += r.Prompts
	}
	if clTok != 600 || clPrompts != 1 {
		t.Fatalf("claude got tok=%d prompts=%d, want 600, 1", clTok, clPrompts)
	}
	if oaTok != 350 || oaPrompts != 1 {
		t.Fatalf("openai got tok=%d prompts=%d, want 350, 1", oaTok, oaPrompts)
	}
}

func writeHermesDB(t *testing.T, path, sql string) {
	t.Helper()
	if sqlite3Path() == "" {
		t.Skip("sqlite3 not installed")
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if out, err := exec.Command(sqlite3Path(), "-init", "/dev/null", path, sql).CombinedOutput(); err != nil {
		t.Fatalf("Hermes fixture: %v: %s", err, out)
	}
}

func TestHermesDeviceAndAccountUsage(t *testing.T) {
	home := setupIsolatedHome(t)
	db := filepath.Join(home, ".hermes", "state.db")
	writeHermesDB(t, db, `
CREATE TABLE sessions (id TEXT, started_at REAL, billing_provider TEXT, model TEXT, input_tokens INTEGER);
CREATE TABLE messages (session_id TEXT, role TEXT, timestamp REAL);
INSERT INTO sessions VALUES ('a', unixepoch(), 'openrouter', 'first', 23),
  ('b', unixepoch(), 'openrouter', 'second', 29), ('c', unixepoch(), 'deepseek', 'other', 31);`)
	now := time.Now().UTC().Format(time.RFC3339Nano)
	writeJSONL(t, filepath.Join(home, ".pi", "agent", "sessions", "native.jsonl"), []any{
		map[string]any{"type": "session", "id": "existing", "timestamp": now},
		map[string]any{"type": "message", "id": "reply", "timestamp": now, "message": map[string]any{
			"role": "assistant", "provider": "openrouter", "model": "native", "usage": map[string]any{"input": 19},
		}},
	})
	t.Setenv("OPENROUTER_API_KEY", "test-key")
	t.Setenv("OPENROUTER_MANAGEMENT_KEY", "")
	withMockHTTP(t, func(r *http.Request) (*http.Response, error) {
		switch r.URL.Path {
		case "/api/v1/key":
			return jsonResponse(200, map[string]any{"data": map[string]any{"limit": 100, "limit_remaining": 75}}), nil
		case "/api/v1/credits":
			return jsonResponse(200, map[string]any{"data": map[string]any{"total_credits": 50, "total_usage": 10}}), nil
		case "/api/v1/activity":
			return jsonResponse(200, map[string]any{"data": []any{map[string]any{"model": "meter", "date": Today(), "prompt_tokens": 83}}}), nil
		}
		return jsonResponse(404, nil), nil
	})
	opts := CollectOptions{Force: true, Snapshot: NewSharedSnapshot(true)}
	record := func(id string) map[string]any {
		rec, err := Collect(id, opts)
		if err != nil {
			t.Fatal(err)
		}
		return rec
	}
	device := record("openrouter")
	limits := sliceOfMaps(device["limits"])
	if Number(device["todayTotalTokens"]) != 71 || mapToInt64Map(device["todayTokensByModel"])["native"] != 19 ||
		Number(device["totalSessions"]) != 3 || Number(device["activeDays"]) != 1 || device["byProvider"] != nil ||
		len(limits) != 1 || Finite(limits[0]["percent"]) != 0.25 || Number(Obj(device["balance"])["remaining"]) != 40 {
		t.Fatalf("device usage or limits changed: %+v", device)
	}
	cache, _, err := ScanCachePaths("hermes", HermesHarnessSources())
	if err != nil {
		t.Fatal(err)
	}
	before, err := os.Stat(cache)
	if err != nil {
		t.Fatal(err)
	}
	// A second provider must see the same forced snapshot, not this later write.
	writeHermesDB(t, db, `UPDATE sessions SET input_tokens = 101`)
	if Number(record("deepseek")["todayTotalTokens"]) != 31 || Number(record("openrouter")["todayTotalTokens"]) != 71 {
		t.Fatal("forced refresh did not share one Hermes scan")
	}
	if after, err := os.Stat(cache); err != nil || !os.SameFile(before, after) || !before.ModTime().Equal(after.ModTime()) {
		t.Fatal("a second reader rewrote the shared scan")
	}
	opts.Snapshot = nil
	if Number(record("deepseek")["todayTotalTokens"]) != 101 {
		t.Fatal("a standalone forced read reused the previous batch")
	}
	t.Setenv("OPENROUTER_MANAGEMENT_KEY", "test-manager")
	account := record("openrouter")
	if account["scope"] != "account" || account["hasPromptStats"] != false || Number(account["todayTotalTokens"]) != 83 ||
		Number(account["totalSessions"]) != 0 || len(mapToModelUsage(account["modelUsage"])) != 1 {
		t.Fatalf("device usage leaked into the account meter: %+v", account)
	}
}

func TestHermesCrossProfileBalance(t *testing.T) {
	root := filepath.Join(setupIsolatedHome(t), ".hermes")
	writeHermesDB(t, filepath.Join(root, "state.db"), `
CREATE TABLE sessions (id TEXT, started_at REAL, model TEXT, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens);
INSERT INTO sessions VALUES ('shared', unixepoch(), 'legacy', 30, 8, 4, 2);
CREATE TABLE messages (session_id TEXT, role TEXT, timestamp REAL);
INSERT INTO messages VALUES ('shared', 'user', unixepoch()), ('shared', 'user', unixepoch());`)
	// The upgraded copy splits the older balance across billers. Even an
	// unrecognized route contributes to the balance, but a title does not.
	writeHermesDB(t, filepath.Join(root, "profiles", "work", "state.db"), `
CREATE TABLE sessions (id TEXT, started_at REAL, billing_provider TEXT);
INSERT INTO sessions VALUES ('shared', unixepoch(), 'lmstudio');
CREATE TABLE messages (session_id TEXT, role TEXT, timestamp REAL);
CREATE TABLE session_model_usage (session_id TEXT, model TEXT, billing_provider TEXT, task TEXT,
  input_tokens, output_tokens, cache_read_tokens, cache_write_tokens);
INSERT INTO session_model_usage VALUES ('shared', 'new', 'lmstudio', NULL, 12, 9, 0, 1),
  ('shared', 'new', 'lmstudio', 'voice_chat', 3, 0, 2, 0), ('shared', 'new', 'lmstudio', 'title', 7, 0, 0, 0),
  ('shared', 'proxy', 'unknown', '', 5, 0, 0, 0);`)
	opts := CollectOptions{Force: true, Snapshot: NewSharedSnapshot(true)}
	hermes := collectHermes(opts)
	b := mapToModelUsage(hermes["modelUsage"])["legacy"]
	if b["inputTokens"] != 10 || b["outputTokens"] != 0 || b["cacheReadInputTokens"] != 2 || b["cacheCreationInputTokens"] != 1 ||
		Number(hermes["totalPrompts"]) != 2 || Number(hermes["totalSessions"]) != 1 || hermes["byProvider"] != nil {
		t.Errorf("wrong session remainder: %+v", hermes)
	}
	local, err := Collect("local", opts)
	if err != nil {
		t.Fatal(err)
	}
	if local["ready"] != true || local["hasLocalStats"] != true || Number(local["todayTotalTokens"]) != 34 ||
		Number(local["totalSessions"]) != 0 || Number(local["totalPrompts"]) != 0 {
		t.Errorf("resumed work must be visible without acquiring the session: %+v", local)
	}
}

func TestOpenCodeV1AndV2(t *testing.T) {
	if findSystemTool("/usr/bin/sqlite3", "sqlite3") == "" {
		t.Skip("sqlite3 not installed")
	}
	home := setupIsolatedHome(t)
	nowMs := time.Now().UnixMilli()
	dbPath := filepath.Join(home, ".local", "share", "opencode", "opencode.db")
	if err := os.MkdirAll(filepath.Dir(dbPath), 0o755); err != nil {
		t.Fatal(err)
	}

	sql := `
CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT);
CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, data TEXT);
INSERT INTO session VALUES ('s1', NULL);
INSERT INTO message VALUES ('m1', 's1', ` + intToStr(nowMs) + `, '{"role":"assistant","providerID":"deepseek","modelID":"deepseek-chat","time":{"created":` + intToStr(nowMs) + `,"completed":` + intToStr(nowMs+10) + `},"tokens":{"input":400,"output":100,"cache":{"read":50,"write":10}}}');
`
	cmd := exec.Command("/usr/bin/sqlite3", dbPath, sql)
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("sqlite3 create V1 failed: %v: %s", err, out)
	}

	snap := NewSharedSnapshot(true)
	rows, ok := ScanOpenCode(snap, func(p, m string, _ map[string]any) bool { return p == "deepseek" })
	if !ok || len(rows) != 1 || rows[0].InputTokens != 400 || rows[0].OutputTokens != 100 || rows[0].CacheRead != 50 {
		t.Fatalf("OpenCode V1 rows=%+v ok=%v", rows, ok)
	}

	// Test V2 schema in a separate DB via relative OPENCODE_DB.
	v2Dir := filepath.Join(home, "custom-oc")
	_ = os.MkdirAll(v2Dir, 0o755)
	v2Path := filepath.Join(v2Dir, "v2.db")
	sqlV2 := `
CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT);
CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, type TEXT, time_created INTEGER, data TEXT);
INSERT INTO session VALUES ('s2', NULL);
INSERT INTO session_message VALUES ('m2', 's2', 'assistant', ` + intToStr(nowMs) + `, '{"role":"assistant","providerID":"zai","modelID":"glm-5","time":{"created":` + intToStr(nowMs) + `,"completed":` + intToStr(nowMs+10) + `},"tokens":{"input":700,"output":200,"cache":{"read":0,"write":0}}}');
`
	if out, err := exec.Command("/usr/bin/sqlite3", v2Path, sqlV2).CombinedOutput(); err != nil {
		t.Fatalf("sqlite3 create V2 failed: %v: %s", err, out)
	}
	t.Setenv("OPENCODE_DB", v2Path)
	rows2, ok2 := ScanOpenCode(nil, func(p, m string, _ map[string]any) bool { return p == "zai" })
	if !ok2 || len(rows2) != 1 || rows2[0].InputTokens != 700 || rows2[0].OutputTokens != 200 {
		t.Fatalf("OpenCode V2 rows=%+v ok=%v", rows2, ok2)
	}
}

func TestClaudeTranscriptCostStateAndIndex(t *testing.T) {
	home := setupIsolatedHome(t)
	now := time.Now().UTC().Format("2006-01-02T15:04:05.000Z")
	proj := filepath.Join(home, ".claude", "projects", "p1")
	writeJSONL(t, filepath.Join(proj, "s1.jsonl"), []any{
		map[string]any{"type": "user", "uuid": "u1", "sessionId": "s1", "timestamp": now, "message": map[string]any{"role": "user", "content": "hi"}},
		map[string]any{
			"type": "assistant", "sessionId": "s1", "timestamp": now, "requestId": "req1",
			"message": map[string]any{
				"id": "msg1", "role": "assistant", "model": "claude-sonnet-4-6",
				"usage": map[string]any{"input_tokens": 1000, "output_tokens": 250, "cache_read_input_tokens": 500, "cache_creation_input_tokens": 100},
			},
		},
		// cost-state records 500 extra unrecorded input tokens (e.g. /compact).
		map[string]any{
			"type": "cost-state", "sessionId": "s1", "startTime": time.Now().UnixMilli(),
			"modelUsage": map[string]any{
				"claude-sonnet-4-6[1m]": map[string]any{
					"inputTokens": 1500, "outputTokens": 250, "cacheReadInputTokens": 500, "cacheCreationInputTokens": 100,
				},
			},
		},
	})

	rows, ok := ClaudeCodeUsage(nil, "claude", proj, "", true, false)
	if !ok {
		t.Fatalf("ClaudeCodeUsage incomplete")
	}
	var inTok, outTok, prompts int64
	for _, r := range rows {
		inTok += r.InputTokens
		outTok += r.OutputTokens
		prompts += r.Prompts
	}
	if inTok != 1500 || outTok != 250 || prompts != 1 {
		t.Fatalf("ClaudeCodeUsage got in=%d out=%d prompts=%d, want 1500, 250, 1", inTok, outTok, prompts)
	}
}

func TestCodexRolloutsZstdAndRouting(t *testing.T) {
	home := setupIsolatedHome(t)
	now := time.Now().UTC().Format("2006-01-02T15:04:05.000Z")

	// Configure a Z.ai provider in ~/.codex/config.toml
	codexDir := filepath.Join(home, ".codex")
	_ = os.MkdirAll(filepath.Join(codexDir, "sessions", "2026", "12", "25"), 0o755)
	_ = os.WriteFile(filepath.Join(codexDir, "config.toml"), []byte("[model_providers.glm]\nbase_url = \"https://api.z.ai/v1\"\n"), 0o644)

	rolloutPath := filepath.Join(codexDir, "sessions", "2026", "12", "25", "r1.jsonl")
	writeJSONL(t, rolloutPath, []any{
		map[string]any{"type": "session_meta", "timestamp": now, "payload": map[string]any{"id": "cx-1", "model_provider": "glm"}},
		map[string]any{"type": "turn_context", "timestamp": now, "payload": map[string]any{"model": "glm-5"}},
		map[string]any{"type": "event_msg", "timestamp": now, "payload": map[string]any{"type": "user_message", "message": "go"}},
		map[string]any{"type": "event_msg", "timestamp": now, "payload": map[string]any{
			"type": "token_count",
			"info": map[string]any{
				"last_token_usage":  map[string]any{"input_tokens": 800, "output_tokens": 120, "cached_input_tokens": 200},
				"total_token_usage": map[string]any{"input_tokens": 800, "output_tokens": 120, "cached_input_tokens": 200},
			},
		}},
	})

	if findSystemTool("/usr/bin/zstd", "zstd") == "" {
		t.Skip("zstd not installed")
	}
	// Compress a second rollout with zstd to verify .jsonl.zst reading!
	zstRaw := filepath.Join(home, "tmp-r2.jsonl")
	writeJSONL(t, zstRaw, []any{
		map[string]any{"type": "session_meta", "timestamp": now, "payload": map[string]any{"id": "cx-2", "model_provider": "glm"}},
		map[string]any{"type": "turn_context", "timestamp": now, "payload": map[string]any{"model": "glm-5"}},
		map[string]any{"type": "event_msg", "timestamp": now, "payload": map[string]any{"type": "user_message", "message": "go2"}},
		map[string]any{"type": "event_msg", "timestamp": now, "payload": map[string]any{
			"type": "token_count",
			"info": map[string]any{
				"last_token_usage":  map[string]any{"input_tokens": 300, "output_tokens": 80, "cached_input_tokens": 0},
				"total_token_usage": map[string]any{"input_tokens": 300, "output_tokens": 80, "cached_input_tokens": 0},
			},
		}},
	})
	zstOut := filepath.Join(codexDir, "sessions", "2026", "12", "25", "r2.jsonl.zst")
	if out, err := exec.Command("/usr/bin/zstd", "-q", "-o", zstOut, zstRaw).CombinedOutput(); err != nil {
		t.Fatalf("zstd compress failed: %v: %s", err, out)
	}

	rows, ok := ScanCodexRouted(NewSharedSnapshot(true), "zai", false)
	if !ok {
		t.Fatalf("ScanCodexRouted incomplete")
	}
	var totalIn, totalOut, totalPrompts int64
	for _, r := range rows {
		totalIn += r.InputTokens
		totalOut += r.OutputTokens
		totalPrompts += r.Prompts
	}
	// Note: Codex input_tokens includes cached_input_tokens, so non-cached input = (800-200) + 300 = 900.
	if totalIn != 900 || totalOut != 200 || totalPrompts != 2 {
		t.Fatalf("ScanCodexRouted zai got in=%d out=%d prompts=%d, want 900, 200, 2", totalIn, totalOut, totalPrompts)
	}
}

func intToStr(n int64) string {
	b, _ := json.Marshal(n)
	return string(b)
}
