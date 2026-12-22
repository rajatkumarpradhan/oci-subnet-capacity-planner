"""IPv4 CIDR arithmetic for a VCN: parsing, overlaps and free blocks."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass

# OCI reserves three addresses in every IPv4 subnet: the network address, the
# broadcast address and the first usable address, which the VCN gateway uses.
RESERVED_PER_SUBNET = 3


class CidrError(ValueError):
    """A CIDR block or prefix length that cannot be used."""


class NoSpaceError(ValueError):
    """The parent block has no room for the requested subnets."""


def parse_network(text: str, field: str = "cidr") -> ipaddress.IPv4Network:
    """Parse an IPv4 CIDR block, keeping host bits as written."""
    if not isinstance(text, str) or not text:
        raise CidrError(f"{field} must be a CIDR string such as 10.0.0.0/24")
    try:
        network = ipaddress.IPv4Network(text, strict=False)
    except ValueError as exc:
        raise CidrError(f"{field} {text!r} is not an IPv4 CIDR block: {exc}") from exc
    if "/" not in text:
        raise CidrError(f"{field} {text!r} has no prefix length")
    return network


def usable_addresses(network: ipaddress.IPv4Network) -> int:
    """Addresses a subnet can hand out, after the OCI reservations."""
    return max(network.num_addresses - RESERVED_PER_SUBNET, 0)


def fits_in(child: ipaddress.IPv4Network, parent: ipaddress.IPv4Network) -> bool:
    """Whether the child block sits entirely inside the parent block."""
    return child.subnet_of(parent)


@dataclass(frozen=True)
class Overlap:
    first: str
    second: str
    block: str

    def as_dict(self) -> dict:
        return {"first": self.first, "second": self.second, "block": self.block}


def find_overlaps(
    named: list[tuple[str, ipaddress.IPv4Network]]
) -> list[Overlap]:
    """Every pair of blocks in the list that overlap."""
    overlaps: list[Overlap] = []
    for index, (name, network) in enumerate(named):
        for other_name, other in named[index + 1 :]:
            if network.overlaps(other):
                overlaps.append(
                    Overlap(first=name, second=other_name, block=str(network))
                )
    return overlaps


def next_free_blocks(
    parent: ipaddress.IPv4Network,
    existing: list[ipaddress.IPv4Network],
    new_prefixlen: int,
    count: int,
) -> list[ipaddress.IPv4Network]:
    """The first `count` blocks of `new_prefixlen` in parent that overlap nothing."""
    if not 0 < count:
        raise NoSpaceError("count must be greater than zero")
    if new_prefixlen < parent.prefixlen:
        raise CidrError(
            f"a /{new_prefixlen} block is larger than the parent {parent.with_prefixlen}"
        )
    if new_prefixlen > 30:
        raise CidrError("a subnet needs at least a /30 to be useful")
    if parent.num_addresses < 2 ** (32 - new_prefixlen) * count:
        raise NoSpaceError(
            f"{parent.with_prefixlen} cannot hold {count} /{new_prefixlen} blocks"
        )

    free: list[ipaddress.IPv4Network] = []
    for candidate in parent.subnets(new_prefix=new_prefixlen):
        if any(candidate.overlaps(used) for used in existing):
            continue
        free.append(candidate)
        if len(free) == count:
            return free
    raise NoSpaceError(
        f"{parent.with_prefixlen} has only {len(free)} free /{new_prefixlen} blocks, "
        f"{count} requested"
    )
