"""Project subnet exhaustion and plan the next subnets in a VCN."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from . import cidr

WARNING = "warning"
CRITICAL = "critical"
OK = "ok"

SEVERITY_ORDER = {CRITICAL: 0, WARNING: 1, OK: 2}


class InventoryError(ValueError):
    """The inventory file is missing a field or carries an unusable value."""


@dataclass(frozen=True)
class Subnet:
    name: str
    cidr: str
    used_ips: int
    monthly_growth_ips: float


@dataclass(frozen=True)
class Assessment:
    name: str
    cidr: str
    usable: int
    used: int
    utilization: float
    monthly_growth_ips: float
    months_to_exhaustion: float | None
    exhaustion_date: str | None
    level: str

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "cidr": self.cidr,
            "usable": self.usable,
            "used": self.used,
            "utilization": self.utilization,
            "monthly_growth_ips": self.monthly_growth_ips,
            "months_to_exhaustion": self.months_to_exhaustion,
            "exhaustion_date": self.exhaustion_date,
            "level": self.level,
        }


def _add_months(start: date, months: float) -> date:
    """A date that far ahead, counted in 30.44 day months."""
    return start + timedelta(days=months * 30.4375)


def assess(
    subnet: Subnet,
    as_of: date,
    warn_utilization: float = 0.75,
    critical_utilization: float = 0.90,
    warning_horizon_months: float = 12.0,
    critical_horizon_months: float = 3.0,
) -> Assessment:
    """Utilisation, projection and risk level for one subnet."""
    network = cidr.parse_network(subnet.cidr, field=f"subnet {subnet.name} cidr")
    usable = cidr.usable_addresses(network)
    if usable == 0:
        raise InventoryError(f"subnet {subnet.name} has no usable addresses")
    if subnet.used_ips < 0:
        raise InventoryError(f"subnet {subnet.name} has a negative used_ips")
    if subnet.used_ips > usable:
        raise InventoryError(
            f"subnet {subnet.name} reports {subnet.used_ips} used addresses "
            f"but only {usable} are usable"
        )

    utilization = round(subnet.used_ips / usable, 4)
    remaining = usable - subnet.used_ips
    months: float | None = None
    if subnet.monthly_growth_ips > 0:
        months = round(remaining / subnet.monthly_growth_ips, 2)

    if utilization >= critical_utilization or (
        months is not None and months <= critical_horizon_months
    ):
        level = CRITICAL
    elif utilization >= warn_utilization or (
        months is not None and months <= warning_horizon_months
    ):
        level = WARNING
    else:
        level = OK

    return Assessment(
        name=subnet.name,
        cidr=network.with_prefixlen,
        usable=usable,
        used=subnet.used_ips,
        utilization=utilization,
        monthly_growth_ips=subnet.monthly_growth_ips,
        months_to_exhaustion=months,
        exhaustion_date=_add_months(as_of, months).isoformat() if months is not None else None,
        level=level,
    )


def load_inventory(path: str | Path) -> tuple[str, date, list[Subnet]]:
    """Read the VCN CIDR, the as-of date and the subnets."""
    try:
        raw = json.loads(Path(path).read_text())
    except OSError as exc:
        raise InventoryError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise InventoryError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise InventoryError(f"{path} must hold a JSON object")

    vcn = raw.get("vcn_cidr")
    if not isinstance(vcn, str) or not vcn:
        raise InventoryError("vcn_cidr is required")
    cidr.parse_network(vcn, field="vcn_cidr")

    as_of_raw = raw.get("as_of")
    if not isinstance(as_of_raw, str):
        raise InventoryError("as_of is required, as YYYY-MM-DD")
    try:
        as_of = date.fromisoformat(as_of_raw)
    except ValueError as exc:
        raise InventoryError(f"as_of {as_of_raw!r} is not a YYYY-MM-DD date") from exc

    entries = raw.get("subnets")
    if not isinstance(entries, list) or not entries:
        raise InventoryError("subnets must be a non-empty list")

    subnets: list[Subnet] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise InventoryError(f"subnet {index} is not an object")
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            raise InventoryError(f"subnet {index} needs a name")
        if name in seen:
            raise InventoryError(f"subnet {name} appears twice")
        seen.add(name)
        block = entry.get("cidr")
        if not isinstance(block, str):
            raise InventoryError(f"subnet {name} needs a cidr")
        cidr.parse_network(block, field=f"subnet {name} cidr")
        used = entry.get("used_ips")
        if not isinstance(used, int) or isinstance(used, bool):
            raise InventoryError(f"subnet {name} needs used_ips as a whole number")
        growth = entry.get("monthly_growth_ips", 0)
        if not isinstance(growth, (int, float)) or isinstance(growth, bool):
            raise InventoryError(f"subnet {name} monthly_growth_ips must be a number")
        if growth < 0:
            raise InventoryError(f"subnet {name} monthly_growth_ips must not be negative")
        subnets.append(
            Subnet(name=name, cidr=block, used_ips=used, monthly_growth_ips=float(growth))
        )
    return vcn, as_of, subnets


def plan(
    inventory_path: str | Path,
    new_prefixlen: int = 24,
    new_count: int = 1,
    warn_utilization: float = 0.75,
    critical_utilization: float = 0.90,
) -> dict:
    """Assess every subnet, report overlaps and pick the next free blocks."""
    vcn_text, as_of, subnets = load_inventory(inventory_path)
    vcn = cidr.parse_network(vcn_text, field="vcn_cidr")

    assessments = [
        assess(
            subnet,
            as_of,
            warn_utilization=warn_utilization,
            critical_utilization=critical_utilization,
        )
        for subnet in subnets
    ]

    named = [(subnet.name, cidr.parse_network(subnet.cidr)) for subnet in subnets]
    outside = [
        name for name, network in named if not cidr.fits_in(network, vcn)
    ]
    overlaps = cidr.find_overlaps(named)

    free_blocks: list[str] = []
    space_error: str | None = None
    try:
        free_blocks = [
            block.with_prefixlen
            for block in cidr.next_free_blocks(
                vcn, [network for _, network in named], new_prefixlen, new_count
            )
        ]
    except cidr.NoSpaceError as exc:
        space_error = str(exc)

    counts = {level: 0 for level in (CRITICAL, WARNING, OK)}
    for item in assessments:
        counts[item.level] += 1

    return {
        "vcn_cidr": vcn.with_prefixlen,
        "as_of": as_of.isoformat(),
        "thresholds": {
            "warn_utilization": warn_utilization,
            "critical_utilization": critical_utilization,
        },
        "summary": {
            "subnets": len(assessments),
            "counts": counts,
            "usable_total": sum(item.usable for item in assessments),
            "used_total": sum(item.used for item in assessments),
        },
        "subnets": [item.as_dict() for item in assessments],
        "overlaps": [overlap.as_dict() for overlap in overlaps],
        "outside_vcn": outside,
        "requested": {"prefix_length": new_prefixlen, "count": new_count},
        "free_blocks": free_blocks,
        "space_error": space_error,
    }


def findings(report: dict) -> list[dict]:
    """Everything a reviewer has to act on, worst first."""
    out: list[dict] = []
    for item in report["subnets"]:
        if item["level"] == OK:
            continue
        out.append(
            {
                "severity": item["level"],
                "target": item["name"],
                "message": (
                    f"{item['utilization']:.0%} of {item['usable']} usable addresses used"
                    + (
                        f", full around {item['exhaustion_date']}"
                        if item["exhaustion_date"]
                        else ", no growth recorded"
                    )
                ),
            }
        )
    for overlap in report["overlaps"]:
        out.append(
            {
                "severity": CRITICAL,
                "target": f"{overlap['first']}/{overlap['second']}",
                "message": f"subnets overlap inside {overlap['block']}",
            }
        )
    for name in report["outside_vcn"]:
        out.append(
            {
                "severity": CRITICAL,
                "target": name,
                "message": f"subnet is outside the VCN block {report['vcn_cidr']}",
            }
        )
    if report["space_error"]:
        out.append(
            {"severity": CRITICAL, "target": report["vcn_cidr"], "message": report["space_error"]}
        )
    return sorted(out, key=lambda f: SEVERITY_ORDER[f["severity"]])
