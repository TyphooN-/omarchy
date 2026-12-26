"""Read Hermes' profile databases once for the providers they bill."""

from __future__ import annotations

import os
import sqlite3
import time
from collections import defaultdict
from pathlib import Path

from collectors import (
  NUMBER_CEILING,
  Stats,
  UsageRow,
  cached_scan,
  claude_code_owner,
  emit,
  endpoint_owner,
  local_day,
  merge_stats,
  number,
  scan_max_age,
  url_host,
  usage_refresh_started,
  warn,
)

AGENT_ID = "hermes"

# Nous Portal's hosts (portal., inference-api., welcome-api.), the service
# Nous Research, who make Hermes, bill.
NOUS_HOST = "nousresearch.com"


# Hermes' home is HERMES_HOME, its ~ and $VARs expanded, else
# ~/.hermes<HERMES_DATA_DIR_SUFFIX>. Named profiles sit under the root's
# profiles/: the default home, unless HERMES_HOME lies outside it, where a
# <root>/profiles/<name> home makes <root> the root and any other home is its
# own (hermes_constants.get_default_hermes_root). The root is the default
# profile, so a profile home still counts the root's own state.db
# (hermes_cli.profiles.list_profiles). The default home ~/.hermes is read
# whatever the root, as before, and whole: its own state.db is its default
# profile, beside its profiles/. A profile linked to the home counts once.
def state_paths():
  native = Path.home() / (".hermes" + os.environ.get("HERMES_DATA_DIR_SUFFIX", ""))
  configured = os.environ.get("HERMES_HOME", "").strip()
  home = Path(os.path.expanduser(os.path.expandvars(configured))) if configured else native
  root = native
  if not home.resolve().is_relative_to(native.resolve()):
    root = home.parent.parent if home.parent.name == "profiles" else home
  roots = dict.fromkeys((root, native, Path.home() / ".hermes"))
  candidates = [home / "state.db", *(base / "state.db" for base in roots)]
  for profiles in (base / "profiles" for base in roots):
    if profiles.is_dir():
      candidates.extend(sorted(path / "state.db" for path in profiles.iterdir() if path.is_dir()))

  paths, seen = [], set()
  for candidate in candidates:
    if not candidate.is_file():
      continue
    resolved = candidate.resolve()
    if resolved not in seen:
      seen.add(resolved)
      paths.append(candidate)
  return paths


# An explicit endpoint takes precedence over the provider alias. In
# particular, a compatible API or a model name is not a Codex subscription.
# Direct OpenAI API usage stays on Hermes, separate from ChatGPT.
HOSTS = {
  "api.anthropic.com": "claude",
  "api.meta.ai": "muse",
  "api.mistral.ai": "vibe",
  "api.openai.com": AGENT_ID,
  "api.x.ai": "grok",
  "chatgpt.com": "codex",
  "cli-chat-proxy.grok.com": "grok",
}
PROVIDERS = {
  "": AGENT_ID, "nous": AGENT_ID, "openai-api": AGENT_ID,
  "anthropic": "claude", "openai-codex": "codex", "xai": "grok", "xai-oauth": "grok",
  "kimi-coding": "kimi", "kimi-coding-cn": "kimi", "kimi-for-coding": "kimi", "moonshot": "kimi",
  "meta-ai": "muse", "mistral": "vibe", "lmstudio": "local",
  "minimax-oauth": "minimax", "minimax-cn": "minimax", "ollama-cloud": "ollama", "qwen-oauth": "qwen",
  **{name: name for name in ("deepseek", "kimchi", "kimi", "minimax", "openrouter", "qwen", "synthetic", "zai")},
}


def route_owner(provider, base_url, model):
  url = str(base_url or "").strip()
  if not url:
    return PROVIDERS.get(str(provider or "").strip().lower())
  host = url_host(url)
  if host == NOUS_HOST or host.endswith("." + NOUS_HOST):
    return AGENT_ID
  if host in HOSTS:
    return HOSTS[host]
  # A local endpoint may only forward a Claude or Ollama cloud model.
  # Unknown gateways, however, say nothing about who billed the request.
  owner = endpoint_owner(url)
  if owner == "local":
    return claude_code_owner(str(model or ""), url)
  return owner or None


def columns(conn, table):
  return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


# A column's sum over the rows whose count can be trusted: a negative row
# would net out real usage, and text or a count past the ceiling is none.
def trusted_sum(column):
  return f"SUM(CASE WHEN typeof({column}) IN ('integer', 'real') AND {column} >= 0 AND {column} < {NUMBER_CEILING} THEN {column} ELSE 0 END)"


def stamp_day(value, now):
  # Hermes uses Unix seconds. local_day also accepts missing timestamps as
  # today, which would turn a damaged or incomplete counter into new usage.
  if isinstance(value, (int, float)) and 0 < value <= now:
    return local_day(value)
  return None


def counter_day(first, last, now):
  """A cumulative counter can be dated only if its entire interval fits."""
  day = stamp_day(first, now)
  if day and day == stamp_day(last, now) and first <= last:
    return day
  return None


COUNTERS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
DIMENSIONS = ("billing_provider", "billing_base_url", "billing_mode", "task")


def dimensions(fields, names=DIMENSIONS):
  # A copy upgraded by Hermes has empty fields where the original had no column.
  return ", ".join(f"COALESCE({name}, '')" if name in fields else "''" for name in names)


def model_usage(conn, fields):
  if not fields:
    return []
  totals = ", ".join(trusted_sum(name) if name in fields else "0" for name in COUNTERS)
  first = "MIN(first_seen)" if "first_seen" in fields else "NULL"
  last = "MAX(last_seen)" if "last_seen" in fields else "NULL"
  return conn.execute(f"""
    SELECT session_id, COALESCE(model, 'unknown'), {dimensions(fields)}, {first} AS first_stamp, {last}, {totals}
    FROM session_model_usage GROUP BY 1, 2, 3, 4, 5, 6
    ORDER BY first_stamp IS NULL, first_stamp, 1, 2
  """).fetchall()


def scan(path):
  """One consistent snapshot. Keys, including zero counters, survive until
  copies from all profiles have been reconciled, before splitting by owner.
  """
  conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
  try:
    conn.execute("BEGIN")
    now = time.time()
    fields = columns(conn, "session_model_usage")
    dated = bool(fields & {"first_seen", "last_seen"})
    usage = model_usage(conn, fields)
    first_owner = {}
    for sid, model, provider, url, mode, task, *_ in usage:
      if not task:
        first_owner.setdefault(sid, route_owner(provider, url, model))

    # A recorded session route owns its prompts. Otherwise use the first
    # main request, never a title, summary or other auxiliary task.
    session_fields = columns(conn, "sessions")
    unrouted = None if fields and session_fields.intersection(DIMENSIONS[:2]) else AGENT_ID
    model_field = "COALESCE(model, 'unknown')" if "model" in session_fields else "'unknown'"
    # An open session can have changed as recently as this read. A start
    # yesterday is not evidence that its entire balance was spent yesterday.
    ended = "ended_at" if "ended_at" in session_fields else "started_at"
    totals = ", ".join(name if name in session_fields else "0" for name in COUNTERS)
    source = "source" if "source" in session_fields else "NULL"
    created = "created_source" if "created_source" in session_fields else "NULL"
    sessions, rows = {}, {}
    for sid, started, end, model, origin, surface, provider, url, *counts in conn.execute(f"""
      SELECT id, started_at, {ended}, {model_field}, {source}, {created}, {dimensions(session_fields, DIMENSIONS[:2])}, {totals}
      FROM sessions
    """):
      counts = [number(n) if isinstance(n, (int, float)) else 0 for n in counts]
      fallback = AGENT_ID if any(counts) else unrouted
      owner = route_owner(provider, url, model) if provider or url else first_owner.get(sid, fallback)
      day = counter_day(started, end if end is not None else now, now)
      automated = {origin, surface} & {"subagent", "cron", "tool"}
      sessions[sid] = owner, day, str(model), bool(automated)
      rows["session", sid] = owner, UsageRow(stamp_day(started, now), f"hermes:{sid}", "", str(model), 0, 0, 0, 0, prompts=0)
      if session_fields.intersection(COUNTERS):
        rows["aggregate", sid] = owner, UsageRow(day, f"hermes:{sid}", provider, str(model), *counts, prompts=0)

    for sid, model, provider, url, mode, task, first, last, *counts in usage:
      if sid not in sessions:
        continue
      owner = route_owner(provider, url, model)
      day = counter_day(first, last, now) if dated else sessions[sid][1]
      counts = [number(count) for count in counts]
      row = UsageRow(day, None if task else f"hermes:{sid}", provider, str(model or "hermes"), *counts, prompts=0)
      rows["usage", sid, model, provider, url, mode, task] = owner, row if sum(counts) else None

    # Summaries may be written as user messages. Archived user turns are
    # still real prompts; no message text is needed to tell them apart.
    messages = columns(conn, "messages")
    typed = "AND COALESCE(_compressed_summary, 0) = 0" if "_compressed_summary" in messages else ""
    for sid, stamp, count in conn.execute(f"""
      SELECT session_id, CASE WHEN typeof(timestamp) IN ('integer', 'real') THEN timestamp END, COUNT(*)
      FROM messages WHERE role = 'user' {typed} GROUP BY 1, 2
    """):
      if sid in sessions:
        owner, _, model, automated = sessions[sid]
        row = UsageRow(stamp_day(stamp, now), f"hermes:{sid}", "", model, 0, 0, 0, 0, prompts=count)
        rows["prompt", sid, stamp] = owner, None if automated else row
    return rows
  finally:
    conn.close()


def harness_sources():
  return [path.resolve() for path in state_paths()]


def harness_match():
  # Both Hermes and Local must discard scans that dated every model by
  # session start or counted every profile's copy as a separate session.
  return {"hermesSessionKey": "id-routes-v2"}


def token_counts(row):
  return row.input_tokens, row.output_tokens, row.cache_read, row.cache_write


def scan_all(paths):
  rows, unreadable = {}, []
  for path in paths:
    try:
      for key, entry in scan(path).items():
        rows.setdefault(key, entry)
    except (OSError, sqlite3.Error) as error:
      unreadable.append(f"{path}: {error}")

  # Absolute gateway updates and old sessions can leave tokens only on the
  # session. Reconcile *after* removing copies: a newer profile may already
  # have split the older aggregate into models. Voice turns, unlike auxiliary
  # calls, advance both counters. Subtract even routes we don't display.
  attributed = defaultdict(lambda: [0, 0, 0, 0])
  for key, (_, row) in rows.items():
    if key[0] == "usage" and key[-1] in ("", "voice_chat") and row is not None:
      totals = attributed[key[1]]
      for i, count in enumerate(token_counts(row)):
        totals[i] += count

  by_owner = defaultdict(list)
  for key, (owner, row) in rows.items():
    if not owner or row is None:
      continue
    if key[0] == "aggregate":
      used = attributed[key[1]]
      remaining = [max(0, count - used[i]) for i, count in enumerate(token_counts(row))]
      if not any(remaining):
        continue
      row = UsageRow(row.day, row.session, row.provider, row.model, *remaining, prompts=0)
    # A resumed copy can add spend but cannot acquire the session again.
    if owner != rows["session", key[1]][0]:
      row = row._replace(session=None)
    by_owner[owner].append(row)
  return by_owner, unreadable


def harness_rows(owner):
  """Local and Ollama apply their own model names and filters to raw rows."""
  groups, unreadable = scan_all(state_paths())
  return groups[owner], not unreadable


def cached_stats(paths, max_age):
  unreadable = []

  def collect():
    groups, missed = scan_all(paths)
    unreadable.extend(missed)
    by_provider = {}
    for owner, rows in groups.items():
      if owner in ("local", "ollama"):
        continue
      stats = Stats()
      for row in rows:
        stats.add_row(row, row.model)
      by_provider[owner] = stats.snapshot()
    # Only aggregate counts go to disk, never session IDs, paths or URLs.
    own = by_provider.pop(AGENT_ID, None) or Stats().snapshot()
    own["byProvider"] = by_provider
    return own, not missed

  match = harness_match()
  if max_age <= 0:
    # All collectors in one forced refresh can share its newly read ledger.
    # A standalone --force must still rescan even within the same second.
    now = time.time()
    started = usage_refresh_started(now)
    if started < now:
      match["hermesRefresh"] = started
      max_age = scan_max_age(False, True)
  stats = cached_scan(AGENT_ID, [path.resolve() for path in paths], max_age, collect, match=match)
  return stats, unreadable


def emit_with_hermes(record, args, sort_keys=False):
  """Add device usage after native scans and probes, not to their caches.

  An account-wide meter (OpenRouter /activity) already covers every client.
  A local transcript is not a login and cannot supply a quota or balance.
  """
  if record.get("scope") != "account":
    try:
      paths = state_paths()
      if paths:
        stats, _ = cached_stats(paths, scan_max_age(args.force, args.limits_only))
        extra = stats["byProvider"].get(record["id"])
        if extra:
          record = merge_stats(record, extra)
          record.update(ready=True, hasLocalStats=True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
      # A broken optional source must not take a provider's own stats down.
      warn(f"Hermes usage unavailable ({type(error).__name__})")
  emit(record, sort_keys=sort_keys)
