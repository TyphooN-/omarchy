"""Shared provider reservations and local-model routing for agent collectors."""

import json
import os
from pathlib import Path
import re
import sys

from collectors import (
  cloud_model, codex_native_key, codex_provider_urls, config_home, kimchi_sessions_root,
  opencode_db, optional_settings, pi_session_roots, self_hosted, transcript_stamp,
)

# Runtimes that serve models from your own hardware. OpenCode and pi keep the
# id but not the endpoint; Codex's --oss ids have no config.toml entry.
KNOWN_LOCAL_PROVIDERS = {
  "gpt4all", "jan", "koboldcpp", "llama-cpp", "llamacpp", "llamafile",
  "lm-studio", "lmstudio", "local", "localai", "mlx", "ollama", "omarchy-local",
  "openai-local", "oss", "sglang", "tabby", "text-generation-webui", "vllm",
}

# These ids are matched literally by existing collectors. An account-wide
# source such as Fireworks also reserves the usage recorded in transcripts.
CLAIMED_PROVIDERS = {
  "anthropic",  # claude
  "deepseek",  # deepseek
  "devin",  # devin
  "fireworks", "fireworks-ai",  # fireworks, which counts the whole account
  "kimi-coding", "kimi-code", "kimi-code-plan-global", "kimi-code-plan-cn",  # kimi
  "moonshotai", "moonshotai-cn", "moonshot",  # kimi
  "meta", "muse-code",  # muse
  "minimax", "minimax-cn", "minimax-coding-plan", "minimax-cn-coding-plan",  # minimax
  "mistral",  # vibe
  "ollama-cloud",  # ollama
  "openai",  # codex in OpenCode; pi's direct API is handled separately
  "opencode", "opencode-go",  # opencode
  "openrouter",  # openrouter
  "synthetic",  # synthetic
}

# These three owners match ASCII case variants in both stores. Each uses
# these same IDs in its scanner; other IDs remain literal.
KIMCHI_PROVIDERS = ("kimchi", "kimchi-dev", "kimchi-experimental")
KIMCHI_PROVIDER_PREFIX = "kimchi-dev/"
QWEN_PROVIDERS = (
  "alibaba-coding-plan", "alibaba-coding-plan-cn", "alibaba-token-plan", "alibaba-token-plan-cn",
  "qwen-token-plan", "qwen-token-plan-cn", "qwen-token-plan-individual", "qwen-portal",
)
ZAI_PROVIDERS = ("zai", "zhipu", "zai-coding-cn", "zhipu-coding-plan", "zhipuai", "zai-coding-plan", "zhipuai-coding-plan")
PLAN_PROVIDERS = frozenset((*QWEN_PROVIDERS, *ZAI_PROVIDERS))
ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")

# A paired machine is self-hosted whatever the host is called.
PAIRED_PREFIX = "omarchy-local-"

# These ids are reserved as a whole in pi/omp, not in OpenCode. In OpenCode
# only "openai" goes to Codex and an Antigravity model still goes to agy.
PI_ONLY_PROVIDER_IDS = {"openai-codex", "google-antigravity"}
ANTIGRAVITY_OPENCODE_PROVIDER_PREFIX = "google"

# Miss caches made before both stores and the dedicated collectors used the
# same reservation rules, without invalidating unrelated collectors' scans.
TRANSCRIPT_ROUTE_MATCH = {"transcriptRouteVersion": 2}


def fold_provider(provider):
  # SQLite's LIKE prefilter folds ASCII only. Other spellings are distinct IDs.
  return provider.translate(ASCII_LOWER)


def kimchi_provider(provider):
  key = fold_provider(provider)
  return key in KIMCHI_PROVIDERS or key.startswith(KIMCHI_PROVIDER_PREFIX)


def folded_pi_pattern(providers, prefix=""):
  # Pi/omp first select whole files with rg. Case-folding just the row test
  # would miss a file without a lower-case reply or an eligible model switch.
  parts = [re.escape(provider) + '"' for provider in providers]
  if prefix:
    parts.append(re.escape(prefix))
  return r'"provider"\s*:\s*"(?i-u:' + "|".join(parts) + ')'


def claimed_provider(provider):
  return provider in CLAIMED_PROVIDERS or fold_provider(provider) in PLAN_PROVIDERS or kimchi_provider(provider)


def claimed_transcript(provider, model):
  # Only Ollama's own daemon route gives a cloud tag a dedicated owner.
  return claimed_provider(provider) or (provider == "ollama" and cloud_model(model))


def configured_providers():
  try:
    names = optional_settings(config_home() / "omarchy" / "agents" / "local.json").get("providers", [])
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
      raise ValueError("expected a list of provider ids")
    return {name.strip().lower() for name in names if name.strip()}
  except (OSError, ValueError, RecursionError):
    raise SystemExit("Cannot read Local provider settings (local.json)") from None


def antigravity_row(provider: str, model: str) -> bool:
  # Match the stored routing id, not a case-folded local configuration id.
  # A similarly named OpenCode provider is not an Antigravity sign-in.
  return provider.startswith(ANTIGRAVITY_OPENCODE_PROVIDER_PREFIX) and model.startswith("antigravity-")


class LocalClassifier:
  def __init__(self):
    # Every Codex provider's base_url, remembered past config.toml dropping it.
    self.endpoints = codex_provider_urls()
    snapshot = os.environ.get("OMARCHY_AGENT_USAGE_ROUTES")
    if snapshot:
      routes = json.loads(Path(snapshot).read_text(encoding="utf-8"))
      self.opencode_ids = set(routes["providers"])
      self.pi_roots = [Path(root) for root in routes["piRoots"]]
    else:
      self.opencode_ids = local_provider_ids(self.endpoints)
      self.pi_roots = None
    self.local_ids = self.opencode_ids - PI_ONLY_PROVIDER_IDS

  def session_roots(self):
    return self.pi_roots if self.pi_roots is not None else transcript_roots()

  def provider_is_local(self, provider):
    pid = str(provider or "").strip().lower()
    return pid in self.local_ids or pid.startswith(PAIRED_PREFIX)

  def accepts(self, provider, model):
    return self.provider_is_local(provider) and not cloud_model(model)

  def accepts_opencode(self, provider, model):
    pid = provider.strip().lower()
    return ((pid in self.opencode_ids or pid.startswith(PAIRED_PREFIX))
            and not (cloud_model(model) or antigravity_row(provider, model)))

  def accepts_other_opencode(self, provider, model):
    return bool(provider.strip() and not (claimed_transcript(provider, model)
                or antigravity_row(provider, model) or self.accepts_opencode(provider, model)))

  def accepts_other_pi(self, provider, model, entry):
    # The direct OpenAI provider is not Codex unless the reply used the
    # Codex API. Those API records can name any provider.
    if provider in PI_ONLY_PROVIDER_IDS or str(entry.get("api") or "").startswith("openai-codex"):
      return False
    reserved = provider != "openai" and claimed_transcript(provider, model)
    return bool(provider.strip() and not reserved and not self.accepts(provider, model))

  def cache_match(self):
    # opencode_ids is a superset of local_ids; a store-specific route change
    # must refresh Local and both fallbacks even if the source files did not change.
    return {**TRANSCRIPT_ROUTE_MATCH, "localProviders": sorted(self.opencode_ids)}


def local_provider_ids(endpoints):
  ids = KNOWN_LOCAL_PROVIDERS | configured_providers()
  ids |= {pid for pid, url in endpoints.items() if url and self_hosted(url) and not codex_native_key(pid)}
  return {pid for pid in ids if not claimed_provider(pid)}


def transcript_roots():
  try:
    return pi_session_roots(strict=True)
  except (OSError, ValueError, RuntimeError):
    raise SystemExit("Cannot discover all pi and omp sessions") from None


def generation(agents, roots):
  # Check only stores shared by two or more of these readers. An unrelated
  # writer must not prevent a single-store reader from making progress.
  readers = agents - {"hermes"}
  db = opencode_db() if len(readers - {"pi-other"}) > 1 else None
  shared = list(roots) if len(readers - {"opencode-other"}) > 1 else []
  if shared and readers & {"kimchi", "openrouter"}:
    shared.append(kimchi_sessions_root())
  return transcript_stamp(db, shared)


if __name__ == "__main__":
  # Share only effective routes, roots and a digest, never raw settings.
  agents = set(sys.argv[1:])
  try:
    if "--verify" in agents:
      agents.remove("--verify")
      snapshot = json.loads(Path(os.environ["OMARCHY_AGENT_USAGE_ROUTES"]).read_text(encoding="utf-8"))
      roots = [Path(root) for root in snapshot["piRoots"]]
      if generation(agents, roots) != snapshot["generation"]:
        raise SystemExit("Shared transcripts changed during refresh; keeping previous usage")
    else:
      roots = transcript_roots() if agents - {"opencode-other", "hermes"} else []
      local = agents & {"local", "opencode-other", "pi-other"}
      providers = sorted(local_provider_ids(codex_provider_urls())) if local else []
      print(json.dumps({"providers": providers, "piRoots": [str(root) for root in roots],
                        "generation": generation(agents, roots)}))
  except (OSError, ValueError, RuntimeError, KeyError):
    raise SystemExit("Cannot check shared transcript sources") from None
