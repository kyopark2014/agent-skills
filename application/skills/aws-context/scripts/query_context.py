#!/usr/bin/env python3
"""Managed Knowledge Base query CLI for the aws-context skill.

Examples:
  python skills/aws-context/scripts/query_context.py status
  python skills/aws-context/scripts/query_context.py retrieve "업로드한 문서 내용"
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import context_client as ctx  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(filename)s:%(lineno)d | %(message)s",
    handlers=[logging.StreamHandler(sys.stderr)],
)
logger = logging.getLogger("aws-context")


def _print(payload) -> None:
    print(ctx.to_json(payload))


def _fail(exc: Exception) -> int:
    logger.error("%s", exc)
    _print({"ok": False, "error": str(exc)})
    return 1


def cmd_status(_args: argparse.Namespace) -> int:
    try:
        logger.info("status")
        _print(ctx.status())
        return 0
    except Exception as e:
        return _fail(e)


def cmd_search(args: argparse.Namespace) -> int:
    query = (args.query or "").strip()
    if not query:
        return _fail(ValueError("query is required"))
    try:
        logger.info("search query=%r type=%s", query, args.search_type)
        _print(
            ctx.search(
                query,
                search_type=(args.search_type or "AUTO").upper(),
                max_results=args.max_results,
            )
        )
        return 0
    except Exception as e:
        return _fail(e)


def cmd_traverse(args: argparse.Namespace) -> int:
    node_id = (args.node_id or "").strip()
    if not node_id:
        return _fail(ValueError("node_id is required"))
    try:
        logger.info("traverse node_id=%s", node_id)
        _print(
            ctx.traverse(
                node_id,
                direction=(args.direction or "BOTH").upper(),
                max_depth=args.max_depth,
                max_results=args.max_results,
            )
        )
        return 0
    except Exception as e:
        return _fail(e)


def cmd_sql(args: argparse.Namespace) -> int:
    statement = (args.statement or "").strip()
    if not statement:
        return _fail(ValueError("statement is required"))
    try:
        arns = [args.table_arn.strip()] if (args.table_arn or "").strip() else None
        logger.info("sql bytes=%s", len(statement))
        _print(ctx.execute_sql(statement, table_arns=arns))
        return 0
    except Exception as e:
        return _fail(e)


def cmd_retrieve(args: argparse.Namespace) -> int:
    message = (args.message or "").strip()
    if not message:
        return _fail(ValueError("message is required"))
    try:
        preview = (message[:80] + "…") if len(message) > 80 else message
        logger.info("retrieve message=%r", preview)
        _print(ctx.kb_retrieve(message, max_results=args.max_results))
        return 0
    except Exception as e:
        return _fail(e)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Query AWS Context Agent Context (Search / Traverse / SQL / Retrieve)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Agent Context / Connection / table ARNs")
    p_status.set_defaults(func=cmd_status)

    p_search = sub.add_parser("search", help="SearchAgentContext graph search")
    p_search.add_argument("query", help="natural language or keywords")
    p_search.add_argument(
        "--type",
        dest="search_type",
        default="AUTO",
        choices=["AUTO", "KEYWORD", "SEMANTIC", "auto", "keyword", "semantic"],
        help="AUTO | KEYWORD | SEMANTIC (default AUTO)",
    )
    p_search.add_argument("--max-results", type=int, default=10, help="1–50 (default 10)")
    p_search.set_defaults(func=cmd_search)

    p_traverse = sub.add_parser("traverse", help="TraverseAgentContext neighbors")
    p_traverse.add_argument("node_id", help="nodeId from search results")
    p_traverse.add_argument(
        "--direction",
        default="BOTH",
        choices=["BOTH", "IN", "OUT", "both", "in", "out"],
        help="BOTH | IN | OUT (default BOTH)",
    )
    p_traverse.add_argument("--max-depth", type=int, default=1, help="1–3 (default 1)")
    p_traverse.add_argument("--max-results", type=int, default=20, help="1–50 (default 20)")
    p_traverse.set_defaults(func=cmd_traverse)

    p_sql = sub.add_parser("sql", help="ExecuteSql against Glue tables")
    p_sql.add_argument("statement", help="SQL with quoted identifiers and full Glue table ARN")
    p_sql.add_argument(
        "--table-arn",
        default="",
        help="optional Glue table ARN (defaults to businfo_parquet from config)",
    )
    p_sql.set_defaults(func=cmd_sql)

    p_retrieve = sub.add_parser(
        "retrieve",
        help="Retrieve documents from agent-skills Managed Knowledge Base",
    )
    p_retrieve.add_argument("message", help="user question in Korean or English")
    p_retrieve.add_argument("--max-results", type=int, default=8, help="1–50 (default 8)")
    p_retrieve.set_defaults(func=cmd_retrieve)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
