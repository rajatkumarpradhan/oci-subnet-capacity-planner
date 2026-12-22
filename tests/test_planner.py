"""CIDR arithmetic, exhaustion projection and the CLI."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path

from subplan import cidr
from subplan.cli import main
from subplan.planner import (
    CRITICAL,
    OK,
    WARNING,
    InventoryError,
    Subnet,
    assess,
    findings,
    load_inventory,
    plan,
)

AS_OF = date(2026, 12, 23)


def net(text):
    return cidr.parse_network(text)


class ParseTest(unittest.TestCase):
    def test_parses_a_block(self):
        self.assertEqual(str(net("10.20.1.0/24")), "10.20.1.0/24")

    def test_keeps_host_bits_as_written(self):
        self.assertEqual(str(net("10.20.1.7/24")), "10.20.1.0/24")

    def test_rejects_a_block_without_a_prefix(self):
        with self.assertRaises(cidr.CidrError):
            net("10.20.1.0")

    def test_rejects_ipv6(self):
        with self.assertRaises(cidr.CidrError):
            net("fd00::/64")

    def test_rejects_an_empty_value(self):
        with self.assertRaises(cidr.CidrError):
            net("")


class UsableTest(unittest.TestCase):
    def test_a_slash_24_keeps_253_addresses(self):
        self.assertEqual(cidr.usable_addresses(net("10.0.0.0/24")), 253)

    def test_a_slash_22_keeps_1021(self):
        self.assertEqual(cidr.usable_addresses(net("10.0.4.0/22")), 1021)

    def test_a_slash_30_has_one_usable_address(self):
        self.assertEqual(cidr.usable_addresses(net("10.0.0.0/30")), 1)


class FitsTest(unittest.TestCase):
    def test_a_subnet_fits_its_vcn(self):
        self.assertTrue(cidr.fits_in(net("10.20.1.0/24"), net("10.20.0.0/16")))

    def test_a_block_outside_the_vcn_does_not_fit(self):
        self.assertFalse(cidr.fits_in(net("10.99.0.0/24"), net("10.20.0.0/16")))


class OverlapTest(unittest.TestCase):
    def test_detects_a_nested_block(self):
        overlaps = cidr.find_overlaps([("a", net("10.20.4.0/22")), ("b", net("10.20.4.128/25"))])
        self.assertEqual(len(overlaps), 1)
        self.assertEqual(overlaps[0].first, "a")

    def test_sibling_blocks_do_not_overlap(self):
        self.assertEqual(
            cidr.find_overlaps([("a", net("10.20.1.0/24")), ("b", net("10.20.2.0/24"))]), []
        )


class FreeBlocksTest(unittest.TestCase):
    def test_skips_used_blocks(self):
        blocks = cidr.next_free_blocks(
            net("10.20.0.0/16"), [net("10.20.1.0/24"), net("10.20.2.0/24")], 24, 2
        )
        self.assertEqual([str(b) for b in blocks], ["10.20.0.0/24", "10.20.3.0/24"])

    def test_skips_a_whole_supernet(self):
        blocks = cidr.next_free_blocks(net("10.20.0.0/16"), [net("10.20.0.0/22")], 24, 1)
        self.assertEqual(str(blocks[0]), "10.20.4.0/24")

    def test_rejects_a_block_larger_than_the_parent(self):
        with self.assertRaises(cidr.CidrError):
            cidr.next_free_blocks(net("10.20.0.0/24"), [], 16, 1)

    def test_rejects_a_prefix_under_30(self):
        with self.assertRaises(cidr.CidrError):
            cidr.next_free_blocks(net("10.20.0.0/16"), [], 32, 1)

    def test_rejects_a_count_of_zero(self):
        with self.assertRaises(cidr.NoSpaceError):
            cidr.next_free_blocks(net("10.20.0.0/16"), [], 24, 0)

    def test_reports_when_the_vcn_cannot_hold_the_request(self):
        with self.assertRaises(cidr.NoSpaceError):
            cidr.next_free_blocks(net("10.20.0.0/24"), [], 25, 3)

    def test_reports_when_every_block_is_taken(self):
        with self.assertRaises(cidr.NoSpaceError):
            cidr.next_free_blocks(net("10.20.0.0/24"), [net("10.20.0.0/25"), net("10.20.0.128/25")], 25, 1)


class AssessTest(unittest.TestCase):
    def test_a_quiet_subnet_is_ok(self):
        result = assess(Subnet("app", "10.20.2.0/24", 100, 2), AS_OF)
        self.assertEqual(result.level, OK)
        self.assertEqual(result.usable, 253)

    def test_high_utilization_warns(self):
        result = assess(Subnet("web", "10.20.1.0/24", 200, 1), AS_OF)
        self.assertEqual(result.level, WARNING)

    def test_near_full_is_critical(self):
        result = assess(Subnet("web", "10.20.1.0/24", 240, 1), AS_OF)
        self.assertEqual(result.level, CRITICAL)

    def test_fast_growth_is_critical_even_when_utilization_is_low(self):
        result = assess(Subnet("k8s", "10.20.4.0/22", 100, 400), AS_OF)
        self.assertEqual(result.level, CRITICAL)
        self.assertLess(result.months_to_exhaustion, 4)

    def test_growth_gives_an_exhaustion_date(self):
        result = assess(Subnet("web", "10.20.1.0/24", 210, 6), AS_OF)
        self.assertAlmostEqual(result.months_to_exhaustion, 43 / 6, places=2)
        self.assertEqual(result.exhaustion_date, "2027-07-29")

    def test_no_growth_has_no_exhaustion_date(self):
        result = assess(Subnet("mgmt", "10.20.8.0/24", 30, 0), AS_OF)
        self.assertIsNone(result.months_to_exhaustion)
        self.assertIsNone(result.exhaustion_date)

    def test_more_used_than_usable_is_rejected(self):
        with self.assertRaises(InventoryError):
            assess(Subnet("web", "10.20.1.0/24", 300, 1), AS_OF)

    def test_a_negative_used_count_is_rejected(self):
        with self.assertRaises(InventoryError):
            assess(Subnet("web", "10.20.1.0/24", -1, 1), AS_OF)

    def test_thresholds_are_configurable(self):
        subnet = Subnet("web", "10.20.1.0/24", 200, 1)
        self.assertEqual(assess(subnet, AS_OF, warn_utilization=0.7).level, WARNING)
        self.assertEqual(assess(subnet, AS_OF, warn_utilization=0.95, critical_utilization=0.99).level, OK)


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "inventory.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, payload):
        self.path.write_text(json.dumps(payload))
        return self.path

    def test_reads_the_inventory(self):
        vcn, as_of, subnets = load_inventory(self._write({
            "vcn_cidr": "10.20.0.0/16",
            "as_of": "2026-12-23",
            "subnets": [{"name": "web", "cidr": "10.20.1.0/24", "used_ips": 10}],
        }))
        self.assertEqual(vcn, "10.20.0.0/16")
        self.assertEqual(as_of, AS_OF)
        self.assertEqual(subnets[0].monthly_growth_ips, 0.0)

    def test_missing_vcn_is_rejected(self):
        with self.assertRaises(InventoryError):
            load_inventory(self._write({"as_of": "2026-12-23", "subnets": [{"name": "web", "cidr": "10.0.0.0/24", "used_ips": 1}]}))

    def test_bad_date_is_rejected(self):
        with self.assertRaises(InventoryError):
            load_inventory(self._write({"vcn_cidr": "10.20.0.0/16", "as_of": "yesterday", "subnets": [{"name": "web", "cidr": "10.20.1.0/24", "used_ips": 1}]}))

    def test_empty_subnet_list_is_rejected(self):
        with self.assertRaises(InventoryError):
            load_inventory(self._write({"vcn_cidr": "10.20.0.0/16", "as_of": "2026-12-23", "subnets": []}))

    def test_duplicate_subnet_is_rejected(self):
        entry = {"name": "web", "cidr": "10.20.1.0/24", "used_ips": 1}
        with self.assertRaises(InventoryError):
            load_inventory(self._write({"vcn_cidr": "10.20.0.0/16", "as_of": "2026-12-23", "subnets": [entry, entry]}))

    def test_fractional_used_count_is_rejected(self):
        with self.assertRaises(InventoryError):
            load_inventory(self._write({"vcn_cidr": "10.20.0.0/16", "as_of": "2026-12-23", "subnets": [{"name": "web", "cidr": "10.20.1.0/24", "used_ips": 1.5}]}))

    def test_bad_json_is_rejected(self):
        self.path.write_text("{oops")
        with self.assertRaises(InventoryError):
            load_inventory(self.path)


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "inventory.json"
        self.path.write_text(json.dumps({
            "vcn_cidr": "10.20.0.0/16",
            "as_of": "2026-12-23",
            "subnets": [
                {"name": "web", "cidr": "10.20.1.0/24", "used_ips": 210, "monthly_growth_ips": 6},
                {"name": "legacy", "cidr": "10.20.4.128/25", "used_ips": 60},
                {"name": "k8s", "cidr": "10.20.4.0/22", "used_ips": 780, "monthly_growth_ips": 45},
                {"name": "dr", "cidr": "10.99.0.0/24", "used_ips": 5},
            ],
        }))

    def tearDown(self):
        self.tmp.cleanup()

    def test_report_counts_and_blocks(self):
        report = plan(self.path, new_prefixlen=24, new_count=2)
        self.assertEqual(report["summary"]["subnets"], 4)
        self.assertEqual(report["summary"]["counts"][WARNING], 2)
        self.assertEqual(len(report["free_blocks"]), 2)
        self.assertEqual(report["free_blocks"][0], "10.20.0.0/24")

    def test_overlap_and_outside_vcn_are_findings(self):
        severities = [f["severity"] for f in findings(plan(self.path))]
        self.assertEqual(severities[0], CRITICAL)
        targets = [f["target"] for f in findings(plan(self.path))]
        self.assertIn("legacy/k8s", targets)
        self.assertIn("dr", targets)

    def test_no_space_is_a_finding(self):
        report = plan(self.path, new_prefixlen=16, new_count=2)
        self.assertIsNotNone(report["space_error"])
        self.assertEqual(report["free_blocks"], [])


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "inventory.json"
        self.path.write_text(json.dumps({
            "vcn_cidr": "10.20.0.0/16",
            "as_of": "2026-12-23",
            "subnets": [{"name": "web", "cidr": "10.20.1.0/24", "used_ips": 210, "monthly_growth_ips": 6}],
        }))

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_text_report_exits_zero(self):
        code, out, _ = self._run(str(self.path))
        self.assertEqual(code, 0)
        self.assertIn("subnet capacity plan", out)

    def test_json_report_parses(self):
        code, out, _ = self._run(str(self.path), "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["summary"]["subnets"], 1)

    def test_fail_on_warning_exits_two(self):
        code, _, _ = self._run(str(self.path), "--fail-on", "warning")
        self.assertEqual(code, 2)

    def test_fail_on_critical_passes_a_warning(self):
        code, _, _ = self._run(str(self.path), "--fail-on", "critical")
        self.assertEqual(code, 0)

    def test_missing_file_is_a_usage_error(self):
        code, _, err = self._run(str(Path(self.tmp.name) / "absent.json"))
        self.assertEqual(code, 1)
        self.assertIn("cannot read", err)

    def test_requested_blocks_appear_in_the_report(self):
        code, out, _ = self._run(str(self.path), "--new-prefix-length", "26", "--new-count", "2", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["free_blocks"]), 2)
