"""Tests of the hint in the approval box: a shorter partition of the same pool that still covers the time asked.

    python3 -m unittest discover -s tests        (from the top of the app; no server, no model is called)
"""
import os
import re
import sys
import unittest
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "app"))
sys.path.insert(0, os.path.join(APP, "tests"))
import test_judge_first as J  # noqa: E402  its Lab (or the one made before it), its page and the Judge's ruling
import server  # noqa: E402

DAY, H = 86400, 3600
CLUSTER = dict(name="clx", kind="slurm", ssh=["clx"])
LIMITS = dict(poolz=DAY, poolzquick=4 * H, poolzlong=3 * DAY)


def setup(req="clx, partition poolz, 1 node, 2 hours"):
    return re.sub(r"(?m)^(- machine request: ).*", rf"\g<1>{req}", J.SETUP, count=1)


class Hint(J.Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); p.start(); self.addCleanup(p.stop)   # no real claude

    def box(self, req="clx, partition poolz, 1 node, 2 hours", limits=LIMITS, status=True, approve=False, host="clx"):
        J.write_page(setup=setup(req))
        J.ready("clx", 10)
        J.judge("may launch")
        server.experiment.settle(J.NAME)
        if approve:
            self.assertIsNone(server.experiment.approve(J.NAME))
        hosts = {host: dict(ok=True, kind="slurm", via="clx", pools=dict(Z9=dict(parts=sorted(limits), limits=limits)))} if status else {}
        with mock.patch.object(server, "machines_cfg", return_value=[dict(CLUSTER, name=host)]), \
                mock.patch.object(server, "STATUS", dict(hosts=hosts, updated=0)), mock.patch.object(server.REQ, "browser", True, create=True):
            return "".join(server.exp_header(J.NAME))

    def test_names_the_shorter_partition(self):
        h = self.box()
        self.assertIn("Needs your approval", h)
        self.assertIn("poolzquick", h)
        self.assertIn("does not hold the launch", h)

    def test_host_name_with_capitals(self):
        self.assertIn("poolzquick", self.box(host="Clx"))

    def test_too_short_for_the_time_asked(self):
        self.assertNotIn("poolzquick", self.box("clx, partition poolz, 1 node, 5 hours"))

    def test_partition_names_that_differ_only_in_case_are_ambiguous(self):
        limits = dict(poolz=DAY, POOLZ=3 * DAY, quick=4 * H)
        self.assertNotIn("same pool", self.box(limits=limits))

    def test_already_the_short_one(self):
        self.assertNotIn("same pool", self.box("clx, partition poolzquick, 1 node, 2 hours"))

    def test_two_partitions_or_no_time(self):
        self.assertNotIn("poolzquick", self.box("clx, partition poolz, partition poolzlong, 1 node, 2 hours"))
        self.assertNotIn("poolzquick", self.box("clx, partition poolz, 1 node"))

    def test_no_status(self):
        self.assertNotIn("poolzquick", self.box(status=False))

    def test_removed_or_reassigned_machine_has_no_hint(self):
        host = dict(ok=True, kind="slurm", via="clx", pools=dict(Z9=dict(limits=LIMITS)))
        req = server.experiment.request_of("clx, partition poolz, 2 hours")
        with mock.patch.object(server, "STATUS", dict(hosts=dict(clx=host))):
            for machines in ([], [dict(CLUSTER, ssh=["replacement"])]):
                with mock.patch.object(server, "machines_cfg", return_value=machines):
                    self.assertEqual(server.partition_hint(dict(cost=dict(where="clx", request=req))), "")

    def test_null_limits(self):
        h = self.box(limits=dict(poolz=None, poolzquick=4 * H, poolzlong=None))
        self.assertIn("poolzquick", h)   # a null limit counts as longer
        self.assertNotIn("poolzlong", h)   # a null candidate is never offered
        self.assertNotIn("poolzlong", self.box("clx, partition poolzquick, 1 node, 2 hours", limits=dict(poolz=None, poolzquick=4 * H, poolzlong=None)))

    def test_smallest_fitting_limit(self):
        h = self.box(limits=dict(poolz=DAY, poolzquick=8 * H, poolzlong=4 * H))
        self.assertIn("poolzlong of the same pool allows 4h", h)
        self.assertNotIn("poolzquick", h)

    def test_shared_partition_uses_the_shortest_fitting_limit_on_suitable_hardware(self):
        pools = dict(a=dict(gpu=True, limits=dict(poolz=DAY, first=8 * H)),
                     b=dict(gpu=True, limits=dict(poolz=DAY, quick=4 * H)),
                     cpu=dict(gpu=False, limits=dict(poolz=DAY, cpuonly=3 * H)),
                     other=dict(gpu=True, limits=dict(elsewhere=DAY, unrelated=2 * H)))
        status = dict(hosts=dict(clx=dict(ok=True, kind="slurm", via="clx", pools=pools)))
        with mock.patch.object(server, "machines_cfg", return_value=[CLUSTER]), mock.patch.object(server, "STATUS", status):
            for request, name in (("2 GPUs", "quick"), ("2 cores", "cpuonly")):
                req = server.experiment.request_of(f"clx, partition poolz, {request}, 2 hours")
                hint = server.partition_hint(dict(cost=dict(where="clx", request=req)))
                self.assertIn(f"{name} of the same pool", hint)

    def test_cpu_only_setup_avoids_gpu_shortcut(self):
        pools = dict(gpu=dict(gpu=True, limits=dict(poolz=DAY, accel=3 * H)),
                     cpu=dict(gpu=False, limits=dict(poolz=DAY, plain=5 * H)))
        with mock.patch.object(server, "hosts_for_page", return_value=dict(clx=dict(pools=pools))):
            for spec, candidate in (("CPU only", "plain"), ("no GPUs", "plain"), ("1 GPU", "accel")):
                req = server.experiment.request_of(f"clx, partition poolz, {spec}, 2 hours")
                hint = server.partition_hint(dict(cost=dict(where="clx", request=req)))
                self.assertIn(f"{candidate} of the same pool", hint)

    def test_walltime_boundaries(self):
        pools = dict(pool=dict(gpu=False, limits=dict(poolz=DAY, quick=468)))
        with mock.patch.object(server, "hosts_for_page", return_value=dict(clx=dict(pools=pools))):
            for spec, fits in (("0.13 hours", True), ("time limit 7.8 minutes", True),
                               ("0.13001 hours", False), ("0 hours", False), ("time limit 0 min", False)):
                req = server.experiment.request_of(f"clx, partition poolz, {spec}")
                hint = server.partition_hint(dict(cost=dict(where="clx", request=req)))
                self.assertEqual("quick of the same pool" in hint, fits, spec)

    def test_approved_cost_has_no_hint(self):
        self.assertNotIn("poolzquick", self.box(approve=True))


if __name__ == "__main__":
    unittest.main()
