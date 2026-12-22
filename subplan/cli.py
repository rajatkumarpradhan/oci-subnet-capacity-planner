"""Command line entry point for the subnet capacity plan."""

from __future__ import annotations

import argparse
import json
import sys

from .planner import InventoryError, findings, plan

LEVELS = ("critical", "warning")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="subplan",
        description="Project subnet exhaustion and plan the next subnets in a VCN.",
    )
    parser.add_argument("inventory", help="VCN inventory JSON")
    parser.add_argument("--new-prefix-length", type=int, default=24)
    parser.add_argument("--new-count", type=int, default=1)
    parser.add_argument("--warn-utilization", type=float, default=0.75)
    parser.add_argument("--critical-utilization", type=float, default=0.90)
    parser.add_argument(
        "--fail-on",
        choices=("none",) + LEVELS,
        default="none",
        help="exit 2 when a finding at this level or worse is present",
    )
    parser.add_argument("--json", action="store_true")
    return parser


def render(report: dict) -> str:
    counts = report["summary"]["counts"]
    lines = [
        f"subnet capacity plan for {report['vcn_cidr']} as of {report['as_of']}",
        f"subnets: {report['summary']['subnets']} "
        f"(critical={counts['critical']} warning={counts['warning']} ok={counts['ok']})",
        f"addresses: {report['summary']['used_total']} used of {report['summary']['usable_total']} usable",
        "",
        f"{'subnet':<16}{'cidr':<18}{'used':>7}{'usable':>8}{'use%':>7}{'full by':>13}  level",
    ]
    lines.append("-" * 76)
    for item in report["subnets"]:
        lines.append(
            f"{item['name'][:15]:<16}{item['cidr']:<18}{item['used']:>7}{item['usable']:>8}"
            f"{item['utilization'] * 100:>6.0f}%{item['exhaustion_date'] or '-':>13}  {item['level']}"
        )
    lines.append("")
    requested = report["requested"]
    if report["free_blocks"]:
        lines.append(
            f"next {requested['count']} free /{requested['prefix_length']} block(s): "
            + ", ".join(report["free_blocks"])
        )
    else:
        lines.append(f"no free /{requested['prefix_length']} block: {report['space_error']}")
    for finding in findings(report):
        lines.append(f"  [{finding['severity']}] {finding['target']}: {finding['message']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = plan(
            args.inventory,
            new_prefixlen=args.new_prefix_length,
            new_count=args.new_count,
            warn_utilization=args.warn_utilization,
            critical_utilization=args.critical_utilization,
        )
    except (InventoryError, ValueError) as exc:
        print(f"subplan: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(report, indent=2) if args.json else render(report))

    if args.fail_on != "none":
        limit = LEVELS.index(args.fail_on)
        hit = [f for f in findings(report) if LEVELS.index(f["severity"]) <= limit]
        if hit:
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
