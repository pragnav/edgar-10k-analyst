"""Command line: python -m tenk {ingest, build, ask, eval, serve}."""
import argparse
import json
import sys
import time


def cmd_ingest(args):
    import duckdb

    from .config import HTTP_CACHE_DIR, WAREHOUSE_PATH, sec_user_agent
    from .ingest import ingest
    from .sec_client import SecClient
    client = SecClient(sec_user_agent(), HTTP_CACHE_DIR)
    WAREHOUSE_PATH.parent.mkdir(parents=True, exist_ok=True)
    start = time.time()
    with duckdb.connect(str(WAREHOUSE_PATH)) as con:
        out = ingest(con, client)
    print(json.dumps({"new_rows": out, "network_calls": client.network_calls,
                      "seconds": round(time.time() - start, 1)}))


def cmd_build(args):
    from .config import SERVING_PATH, SNAPSHOT_DIR, WAREHOUSE_PATH
    from .metrics import build_metrics, build_serving, export_snapshot, serving_from_snapshot
    if args.from_snapshot:
        counts = serving_from_snapshot(SNAPSHOT_DIR, SERVING_PATH)
    else:
        import duckdb
        if not WAREHOUSE_PATH.exists():
            sys.exit(f"{WAREHOUSE_PATH} not found: run `python -m tenk ingest` first, or use --from-snapshot")
        with duckdb.connect(str(WAREHOUSE_PATH)) as con:
            build_metrics(con)
            counts = build_serving(con, SERVING_PATH)
        export_snapshot(SERVING_PATH, SNAPSHOT_DIR)
    print(json.dumps({"serving": str(SERVING_PATH), "rows": counts}))


def cmd_ask(args):
    from .agent import build_agent
    res = build_agent("replay" if args.replay else "live").ask(args.question)
    print(res["answer"] or f"(no answer: {res['error']})")
    if args.trace:
        for kind, detail in res["trace"]:
            print(f"  - {kind}: {detail}")
        print(f"  steps {res['steps']}, tokens in/out {res['tokens'][0]}/{res['tokens'][1]}, "
              f"invalid citations {res['invalid_citations']}")


def cmd_eval(args):
    from .agent import build_agent
    from .config import RESULTS_DIR
    from .evaluate import run
    summary, _ = run(build_agent("replay" if args.replay else "live"), args.golden, RESULTS_DIR,
                     args.price_in, args.price_out)
    print(json.dumps(summary, indent=2))
    if summary["pass_rate"] < args.min_pass_rate:
        sys.exit(f"eval gate failed: pass rate {summary['pass_rate']:.0%} < {args.min_pass_rate:.0%}")


def cmd_serve(args):
    import uvicorn

    from .api import create_app
    uvicorn.run(create_app(), host=args.host, port=args.port)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m tenk", description="10-K Analyst: ask about five US banks' filings.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ingest", help="download 10-Ks and XBRL facts from SEC EDGAR (needs SEC_USER_AGENT); re-runnable")
    b = sub.add_parser("build", help="build metrics_annual, the read-only serving DB and its Parquet snapshot")
    b.add_argument("--from-snapshot", action="store_true", help="rebuild the serving DB from snapshot/ (no download)")
    a = sub.add_parser("ask", help="ask one question (needs GROQ_API_KEY unless --replay)")
    a.add_argument("question")
    a.add_argument("--replay", action="store_true", help="answer only from the LLM cache")
    a.add_argument("--trace", action="store_true", help="show tool calls")
    e = sub.add_parser("eval", help="run the golden-set evaluation")
    e.add_argument("--replay", action="store_true", help="answer only from the LLM cache (no API key needed)")
    e.add_argument("--golden", default="eval/golden.json")
    e.add_argument("--min-pass-rate", type=float, default=0.0, help="exit non-zero below this (0-1): the CI gate")
    e.add_argument("--price-in", type=float, help="$ per 1M input tokens, to report cost per question")
    e.add_argument("--price-out", type=float, help="$ per 1M output tokens")
    s = sub.add_parser("serve", help="run the HTTP API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    args = p.parse_args(argv)
    try:
        {"ingest": cmd_ingest, "build": cmd_build, "ask": cmd_ask, "eval": cmd_eval, "serve": cmd_serve}[args.cmd](args)
    except RuntimeError as e:          # missing key or data, replay cache miss, retired model, SEC 403
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
