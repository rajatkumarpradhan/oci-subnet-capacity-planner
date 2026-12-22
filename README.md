# oci-subnet-capacity-planner

Plan VCN subnet capacity before a subnet runs out of addresses. The tool reads
a VCN inventory, projects when each subnet runs out of usable addresses at its
current growth, and picks the next free CIDR blocks for new subnets without
overlapping anything already in the VCN.

```
subnet capacity plan for 10.20.0.0/16 as of 2026-12-23
subnets: 7 (critical=0 warning=2 ok=5)
addresses: 1252 used of 2411 usable

subnet          cidr                 used  usable   use%      full by  level
----------------------------------------------------------------------------
web             10.20.1.0/24          210     253    83%   2027-07-29  warning
app             10.20.2.0/24          120     253    47%   2029-09-30  ok
db              10.20.3.0/24           40     253    16%   2044-09-22  ok
oke-nodes       10.20.4.0/22          780    1021    76%   2027-06-04  warning
legacy          10.20.4.128/25         60     125    48%            -  ok
mgmt            10.20.8.0/24           30     253    12%            -  ok
shared-dr       10.99.0.0/24           12     253     5%            -  ok

next 3 free /24 block(s): 10.20.0.0/24, 10.20.9.0/24, 10.20.10.0/24
  [critical] oke-nodes/legacy: subnets overlap inside 10.20.4.0/22
  [critical] shared-dr: subnet is outside the VCN block 10.20.0.0/16
  [warning] web: 83% of 253 usable addresses used, full around 2027-07-29
  [warning] oke-nodes: 76% of 1021 usable addresses used, full around 2027-06-04
```

## What it counts

OCI reserves three addresses in every IPv4 subnet, so a /24 hands out 253, not
256. A /22 hands out 1021. Getting that wrong is how a subnet "runs out" two
addresses early, so the planner uses the reserved count everywhere.

Exhaustion is `remaining / monthly_growth_ips`, counted in 30.44 day months
from the inventory's `as_of` date, so the date is reproducible from the file
rather than from the clock. A subnet is `critical` at 90% utilisation or when
it fills inside three months, `warning` at 75% or when it fills inside a year,
and `ok` otherwise. Growth beats utilisation: a subnet at 10% that adds 400
addresses a month is a critical finding, because the percentage hides the
date.

The three things a reviewer has to act on come out as findings, worst first:

- two subnets whose blocks overlap (a nested /25 inside a /22 is the classic),
- a subnet outside the VCN block, which usually means a copy and paste from
  another VCN,
- a VCN with no room left for the blocks that were requested.

## Quick start

```bash
git clone https://github.com/rajatkumarpradhan/oci-subnet-capacity-planner
cd oci-subnet-capacity-planner

make test    # unit tests
make plan    # the sample report above
```

Plan your own VCN:

```bash
python3 -m subplan.cli inventory.json --new-prefix-length 24 --new-count 2
python3 -m subplan.cli inventory.json --new-prefix-length 24 --new-count 2 --json
python3 -m subplan.cli inventory.json --fail-on critical
```

`--fail-on critical` exits 2 when a critical finding is present, so a scheduled
job can treat an exhausted subnet or an overlap as a failure. Exit codes: `0`
clean, `1` bad input, `2` findings at the chosen level or worse. Other flags:
`--warn-utilization 0.75`, `--critical-utilization 0.90`.

## Inventory format

```json
{
  "vcn_cidr": "10.20.0.0/16",
  "as_of": "2026-12-23",
  "subnets": [
    {"name": "web", "cidr": "10.20.1.0/24", "used_ips": 210, "monthly_growth_ips": 6}
  ]
}
```

`monthly_growth_ips` defaults to 0, which means no growth is recorded and the
subnet gets no exhaustion date. The loader rejects a missing VCN block, a date
that is not `YYYY-MM-DD`, an empty subnet list, a duplicate name, a fractional
or negative used count, and a used count larger than the subnet can hold, with
a message naming the subnet.

## Applying the plan

`terraform/` creates one subnet per planned block, private by default
(`prohibit_public_ip_on_vnic = true`), named from the block it carries. The
variables reject a prefix outside /16..\/28, an invalid block, a repeated block
and an empty plan, so a plan that reaches `apply` is the same list the review
saw.

```bash
cd terraform
terraform init -backend=false
terraform validate
terraform test     # six mocked runs, four of them expected validation failures
```

## Tests

```
python3 -m unittest discover -s tests -t . -v    # 44 tests
terraform test                                   # 6 runs, 6 assertions, 4 expected failures
```

The unit tests cover CIDR parsing and its rejections, the reserved address
count, overlap detection, free block selection including the no-space paths,
the projection arithmetic and dates, every risk level, the inventory loader
rejections and the CLI exit codes.

## Deployment status

**Not deployed.** No VCN, subnet or tenancy is involved: the tests and CI run
offline against a mocked provider, and `samples/inventory.json` is a written
example, not an export. Treat a plan as a review artefact: it decides CIDR
arithmetic and dates, and it does not know about route tables, security lists,
service gateways, reserved OCI ranges or peering, which still have to be
checked before a subnet is created in a shared VCN.

## Limits

- IPv4 only; IPv6 subnets and ULA ranges are not modelled.
- Growth is linear from one number per subnet, not a fitted trend.
- The planner reads a JSON inventory; there is no import from a live VCN.

MIT licensed.
