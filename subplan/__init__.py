"""subplan - plan VCN subnet capacity before a subnet runs out of addresses.

The package reads a VCN inventory, projects when each subnet runs out of
usable addresses at its current growth, and picks the next free CIDR blocks
for new subnets without overlapping anything already in the VCN. It reads and
writes JSON only; nothing here calls the OCI API.
"""

__version__ = "1.0.0"
