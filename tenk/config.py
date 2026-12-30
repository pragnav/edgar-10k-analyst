"""Settings: which banks, where data lives, and the SEC identity header."""
import os
from pathlib import Path

# Large US banks whose 10-K contains the full annual report. Wells Fargo is excluded in v1: its 10-K
# incorporates the annual report by reference (Exhibit 13), so the main document is only a wrapper.
BANKS = {"JPM": 19617, "BAC": 70858, "C": 831001, "GS": 886982, "MS": 895421}

DATA_DIR = Path(os.environ.get("TENK_DATA_DIR", "data"))
WAREHOUSE_PATH = DATA_DIR / "warehouse.duckdb"   # raw + curated layers (read-write, pipeline only)
SERVING_PATH = DATA_DIR / "serving.duckdb"       # curated tables only; the agent opens it read-only
HTTP_CACHE_DIR = DATA_DIR / "http_cache"
LLM_CACHE_PATH = Path(os.environ.get("TENK_LLM_CACHE", "eval/llm_cache.json"))
RESULTS_DIR = Path(os.environ.get("TENK_RESULTS_DIR", "eval/results"))
SNAPSHOT_DIR = Path(os.environ.get("TENK_SNAPSHOT_DIR", "snapshot"))   # Parquet copy of serving, committed

SEC_DATA = "https://data.sec.gov"
SEC_ARCHIVES = "https://www.sec.gov/Archives/edgar/data"


def sec_user_agent() -> str:
    """SEC fair-access policy: every client must identify itself (name + contact)."""
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not ua:
        raise RuntimeError("Set SEC_USER_AGENT, e.g. 'Jane Doe jane@example.com' (required by SEC fair-access policy).")
    return ua
