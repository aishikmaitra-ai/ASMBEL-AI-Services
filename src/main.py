import sys
import os
import threading

# Ensure src/ is on sys.path so both `services.*` and `config.*` are importable
# regardless of whether this is run as `python src/main.py` or `python -m src.main`.
_SRC = os.path.dirname(os.path.abspath(__file__))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from services.claim_triage_and_scoring.services import (  # noqa: E402
    analyze_server,
    extract_server,
    gateway_server,
    summarize_server,
)
from config.settings import (  # noqa: E402
    GATEWAY_PORT,
    EXTRACT_PORT,
    SUMMARIZE_PORT,
    ANALYZE_PORT,
)

_CLAIM_TRIAGE_SERVERS: list[tuple[str, object]] = [
    ("ExtractService", extract_server.serve),
    ("SummarizeService", summarize_server.serve),
    ("AnalyzeService", analyze_server.serve),
    ("GatewayService", gateway_server.serve),
]


def _start_claim_triage_servers() -> list[threading.Thread]:
    threads = []
    for name, serve_fn in _CLAIM_TRIAGE_SERVERS:
        t = threading.Thread(target=serve_fn, name=name, daemon=True)
        t.start()
        threads.append(t)
    return threads


def main() -> None:
    print("[main] Starting ASMBEL AI service...")

    threads = _start_claim_triage_servers()
    print(
        f"[main] Claim Triage & Scoring: {len(threads)} gRPC servers started"
        f" (ExtractService:{EXTRACT_PORT},"
        f" SummarizeService:{SUMMARIZE_PORT},"
        f" AnalyzeService:{ANALYZE_PORT},"
        f" GatewayService:{GATEWAY_PORT})"
    )

    # Future use cases add their own _start_<use_case>_servers() calls here.

    try:
        for t in threads:
            t.join()
    except KeyboardInterrupt:
        print("[main] Shutting down...")
        sys.exit(0)


if __name__ == "__main__":
    main()
