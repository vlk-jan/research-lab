"""Tests of what a machine's card counts. A box: a display card and the cards named in lab.json are left out, and a line of the
machine's answer that cannot be read is counted instead of making the box unreachable. A Slurm cluster: nodes are read in a
delimited format, the lines that cannot be read are counted, and nodes are grouped into hardware pools, each counted
once. The answers are recorded text.

    python3 -m unittest discover -s tests        (from the top of the app; no machine is asked)
"""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from unittest import mock

warnings.simplefilter("ignore", ResourceWarning)
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(APP, "tools")); sys.path.insert(0, os.path.join(APP, "app"))
TMP = tempfile.mkdtemp(prefix="lab-test-machines-report-")
atexit.register(shutil.rmtree, TMP, True)
if "project" not in sys.modules:   # the tools read LAB_DIR once: with the other tests in one process, their Lab is used
    os.makedirs(os.path.join(TMP, "proj"))
    subprocess.run(["git", "init", "-q", os.path.join(TMP, "proj")], check=True)
    subprocess.run([sys.executable, os.path.join(APP, "lab.py"), "init", os.path.join(TMP, "proj"), "--name", "Test"], check=True, capture_output=True)
    os.environ["LAB_DIR"] = os.path.join(TMP, "proj", "lab")
    os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # the guard's folder of the owner: never the real home

import project  # noqa: E402
with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):   # no real claude
    import server  # noqa: E402


def box(gpus, apps="", load="1.0 1.0 1.0 1 1 1\n32\nMem: 256 40 200\n"):
    return "#me\nowner\n#gpu\n" + gpus + "#apps\n" + apps + "#load\n" + load + "#mine\n#pids\n#end\n"


# four compute cards busy at 90 %, and a display card at index 3
BUSY = "".join(f"{i}, GPU-{i}, NVIDIA A100, 30000, 50000, 90\n" for i in (0, 1, 2)) + "3, GPU-3, NVIDIA DGX Display, 100, 4096, 0\n4, GPU-4, NVIDIA A100, 30000, 50000, 90\n"
IDLE = BUSY.replace("30000", "0").replace(", 90\n", ", 0\n")


class MachineRead(unittest.TestCase):
    def test_only_authenticated_fixed_queries_read_the_last_check(self):
        import logbook
        machines = [dict(name="pc", kind="box", ssh=["pc"]), dict(name="lab", kind="slurm", ssh=["lab"])]
        pc = server.probe_box(box(BUSY, "owner, 12, 100, GPU-0\nother, 13, 200, GPU-1\n"))
        pc.update(kind="box", via="pc", checked=100, mine=[dict(pid="12", sum="secret")])
        lab = dict(kind="slurm", via="lab", checked=200, ok=True, jobs=[dict(id="12_0"), dict(id="123")], done=[dict(id="12_1")])
        with mock.patch.object(server, "machines_cfg", return_value=machines), mock.patch.object(server, "ssh") as ssh, \
                mock.patch.dict(server.STATUS, hosts=dict(pc=pc, lab=lab)), mock.patch.object(logbook, "caller") as caller:
            def read(name, **args):
                return logbook.post(dict(state=server.STATE, machine=name, **args), "key")
            caller.return_value = None
            self.assertIn("error", read("pc"))
            caller.return_value = dict(kind="job", who="worker")
            for name, args in [("-o", {}), ("unknown", {}), ("pc", dict(cmd="ls")), ("pc", dict(job=None)),
                               ("lab", {}), ("lab", dict(job="12x")), ("lab", dict(job="１２")), ("lab", dict(job="13"))]:
                self.assertIn("error", read(name, **args))
            self.assertEqual(read("lab", job="12"), dict(checked=200, jobs=[dict(id="12_0"), dict(id="12_1")]))
            reply = read("pc")
            self.assertEqual(reply["mine"], [dict(pid="12")])
            self.assertEqual(reply["gpus"][0]["users"][0]["pid"], "12")
            self.assertFalse(reply["gpus"][1]["users"])
            pc["via"] = "old"
            self.assertIn("error", read("pc"))
            ssh.assert_not_called()


class BoxCard(unittest.TestCase):
    def setUp(self):
        path = mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}); path.start(); self.addCleanup(path.stop)   # no real claude

    def test_display_card_is_left_out(self):
        h = server.probe_box(box(BUSY, "other,7,100,GPU-3\nother,8,30000,GPU-0\n"))
        self.assertEqual(([g["index"] for g in h["gpus"]], h["free_gpus"], h["say"], h["state"]), ([0, 1, 2, 4], 0, "busy with other people's work", "busy"))

    def test_a_gpu_user_carries_its_pid(self):
        h = server.probe_box(box(IDLE, "alice,4242,30000,GPU-0\n"))
        self.assertEqual(h["gpus"][0]["users"][0]["pid"], "4242")

    def test_a_process_with_a_number_that_is_not_finite_is_counted(self):
        h = server.probe_box(box(IDLE).replace("#mine\n", "#mine\n11 01:00 nan 100 /usr/bin/python3 a.py\n12 01:00 5.0 2097152 /usr/bin/python3 b.py\n"))
        self.assertEqual(([p["pid"] for p in h["mine"]], h["skipped"]), (["12"], 1))

    def test_a_process_line_that_cannot_be_read_is_counted(self):
        h = server.probe_box(box(IDLE).replace("#mine\n", "#mine\n11 01:00 many 100 python3 a.py\n\uff11\uff12 01:00 5.0 100 python3 b.py\n13 01:00 5.0 100 python3 c.py\n14 1:x 50.0 100 python3 d.py\n15 " + "9" * 400 + "-00:00 5.0 100 python3 e.py\n"))
        self.assertEqual(([p["pid"] for p in h["mine"]], h["skipped"]), (["13"], 4))

    def test_named_card_is_left_out(self):
        h = server.probe_box(box(IDLE), ignore=(4,))
        self.assertEqual([g["index"] for g in h["gpus"]], [0, 1, 2])   # the display card is out too
        self.assertEqual((h["state"], h["dot"], h["free_gpus"]), ("free", "free", 3))

    def test_unreadable_lines_are_counted(self):
        h = server.probe_box(box("0, GPU-0, NVIDIA A100, [N/A], 50000, 90\n1, GPU-1, NVIDIA A100\n2, GPU-2, NVIDIA A100, 0, 50000, 0\n"))
        self.assertEqual(([g["index"] for g in h["gpus"]], h["skipped"]), ([2], 2))
        h = server.probe_box(box("3, GPU-3, NVIDIA DGX Display, [N/A], [N/A], [N/A]\n"))   # a display card is left out before its numbers are read
        self.assertEqual((h["gpus"], h["skipped"]), ([], 0))
        h = server.probe_box(box("0, GPU-0, NVIDIA A100, 0, 50000, 0\n", "owner,1,[N/A],GPU-0\nowner,1,2\n"))
        self.assertEqual((len(h["gpus"]), h["gpus"][0]["users"], h["skipped"]), (1, [], 2))

    def test_numbers_that_are_not_finite_or_not_ascii_are_unreadable(self):
        for bad in ("nan", "inf", "1e400", "\u00b2", "\u0661"):
            h = server.probe_box(box(f"0, GPU-0, NVIDIA A100, {bad}, 50000, 0\n1, GPU-1, NVIDIA A100, 0, 50000, 0\n"), ignore=(5,))
            self.assertEqual(([g["index"] for g in h["gpus"]], h["skipped"]), ([1], 1), bad)
            h = server.probe_box(box(f"{bad}, GPU-0, NVIDIA A100, 0, 50000, 0\n1, GPU-1, NVIDIA A100, 0, 50000, 0\n"), ignore=(5,))
            self.assertEqual(([g["index"] for g in h["gpus"]], h["skipped"]), ([1], 1), bad)
            h = server.probe_box(box("0, GPU-0, NVIDIA A100, 0, 50000, 0\n", f"owner,1,{bad},GPU-0\n"))
            self.assertEqual((h["gpus"][0]["users"], h["skipped"]), ([], 1), bad)
            json.dumps(h, allow_nan=False)

    def test_named_card_that_cannot_be_read_is_not_counted(self):
        h = server.probe_box(box("4, GPU-4, NVIDIA A100, [N/A], [N/A], [N/A]\n0, GPU-0, NVIDIA A100, 0, 50000, 0\n"), ignore=(4,))
        self.assertEqual(([g["index"] for g in h["gpus"]], h["skipped"]), ([0], 0))
        for bad in ("nan", "\u00b2"):
            h = server.probe_box(box(f"4, GPU-4, NVIDIA A100, {bad}, 50000, 0\n3, GPU-3, NVIDIA DGX Display, {bad}, 4096, 0\n0, GPU-0, NVIDIA A100, 0, 50000, 0\n"), ignore=(4,))
            self.assertEqual(([g["index"] for g in h["gpus"]], h["skipped"]), ([0], 0), bad)

    def test_an_answer_with_no_readable_gpu_line_is_an_error(self):
        with self.assertRaises(RuntimeError):
            server.probe_box(box("Failed to initialize NVML: Driver/library version mismatch\n"))

    def test_ignored_cards_do_not_mask_an_unreadable_compute_gpu(self):
        bad = "0, GPU-0, NVIDIA A100, [N/A], 50000, 0\n"
        for ignored in ("4, GPU-4, NVIDIA A100, 0, 50000, 0\n", "3, GPU-3, Display, 0, 1000, 0\n"):
            with self.assertRaises(RuntimeError):
                server.probe_box(box(ignored + bad), ignore=(4,))

    def test_malformed_gpu_process_cannot_mark_the_machine_as_mine(self):
        h = server.probe_box(box(IDLE, "owner,?,100,GPU-0\nowner,１２,100,GPU-0\nother,13,100,GPU-0\n"))
        self.assertEqual([u["pid"] for u in h["gpus"][0]["users"]], ["13"])
        self.assertEqual(h["skipped"], 2)
        self.assertNotEqual(h["dot"], "mine")

    def test_config_checks_ignore_gpus(self):
        for bad in ("2", True, [True], [-1], [64], ["1"], [1.5]):
            cfg, problems = project.check_config(dict(machines=[dict(name="boxa", kind="box", ignore_gpus=bad)]))
            self.assertEqual((cfg["machines"][0]["ignore_gpus"], len(problems)), ([], 1), bad)
        cfg, problems = project.check_config(dict(machines=[dict(name="boxa", kind="box", ignore_gpus=[0, 63])]))
        self.assertEqual((cfg["machines"][0]["ignore_gpus"], problems), ([0, 63], []))
        self.assertEqual(project.check_config(dict(machines=[dict(name="boxa", kind="box")]))[0]["machines"][0]["ignore_gpus"], [])

    def test_capacity_without_a_display_card_is_unchanged(self):
        h = server.probe_box(box("0, GPU-a, NVIDIA A100, 30000, 50000, 90\n1, GPU-b, NVIDIA A100, 0, 50000, 0\n", "owner,1000,30000,GPU-a\n", "9.0 9.0 9.0 1 1 1\n32\nMem: 256 40 200\n"))
        self.assertEqual(([g["index"] for g in h["gpus"]], h["dot"], h["say"], h["free_gpus"]), ([0, 1], "mine", "running my work", 1))

NODE = "poolx|nx01|mix|3/5/0/8|gpu:vendor_modelz_longname:8(S:0-1)|gpu:vendor_modelz_longname:3(IDX:0-2)|4:00:00|"

SUFFIXES = ("", "fast", "long", "extralong")
POOLS = [f"poolx{s}|nx01|mix|3/5/0/8|gpu:vendor_modelz_longname:8(S:0-1)|gpu:vendor_modelz_longname:3(IDX:0-2)|4:00:00|" for s in SUFFIXES] + \
    [f"poolx{s}|nx02|drng|0/0/8/8|gpu:vendor_modelz_longname:8(S:0-1)|gpu:vendor_modelz_longname:0|4:00:00|" for s in SUFFIXES] + \
    [f"cpuy{s}|cy01|alloc|128/0/0/128|(null)|gpu:0|4:00:00|" for s in SUFFIXES] + [f"cpuy{s}|cy02|idle|0/128/0/128|(null)|gpu:0|4:00:00|" for s in SUFFIXES]


def sample(nodes=(NODE,), jobs=(), done=()):
    return "\n".join(["#jobs", *jobs, "#nodes", *nodes, "#done", *done, "#end"])


class MachinesReport(unittest.TestCase):
    def test_probe_uses_only_recent_limits_from_the_same_cluster(self):
        m = dict(name="lab", label="Cluster", kind="slurm", ssh=["lab"], probe_partitions=["poolx"])
        h = server.probe_slurm(sample([NODE.replace("4:00:00", "0:30:15")]))
        h.update(kind="slurm", via="lab", checked=1000)
        rd = dict(where="Cluster", argv=["rci", "submit", "job"])
        with mock.patch.object(server, "machines_cfg", return_value=[m]), mock.patch.object(server, "ssh") as ssh, \
                mock.patch.dict(server.STATUS, hosts=dict(lab=h)), mock.patch.object(server.time, "time", return_value=1001), \
                mock.patch.object(server, "_batch_text", return_value="#SBATCH -p poolx -t 30:16\ntrain"):
            self.assertIn("30 min 15 s", server._probe_assessment(rd)[0])
            rd["argv"] = ["rci", "submit", "-t30:15", "job"]
            self.assertEqual(server._probe_assessment(rd), [])
            rd["argv"] = ["rci", "submit", "job"]
            for change in (dict(ok=False), dict(via="old"), dict(checked=0), dict(checked=1100), dict(pools={})):
                with mock.patch.dict(h, change):
                    self.assertEqual(server._probe_assessment(rd), [])
            m["probe_partitions"] = []
            self.assertIsNone(server._probe_assessment(rd))
            ssh.assert_not_called()

    def test_step_memory_belongs_to_the_exact_array_task(self):
        rows = [f"{job}|train|COMPLETED|00:10:00|01:00:00|8G|{rss}|1|00:05:00|poolx"
                for job, rss in (("12_1", ""), ("12_2.batch", "4G"), ("12_2", ""),
                                 ("12_1.0", "2G"), ("12_2.0", "1G"), ("13.batch", "7G"))]
        jobs = server.probe_slurm(sample(done=rows))["done"]
        self.assertEqual({j["id"]: j["max_gb"] for j in jobs}, {"12_1": 2, "12_2": 4})

    def test_queue_summary_counts_array_tasks_and_distinguishes_suspended_jobs(self):
        rows = [f"{i}|train|{state}|0:00|1:00|gpu|gpu:1|4|16G|node" for i, state in
                [("11_[1-5:2%2]", "PENDING"), ("12", "SUSPENDED"), ("13", "RUNNING")]]
        h = server.probe_slurm(sample(jobs=rows + ["#queue-ok"]))
        self.assertEqual(h["say"], "1 of my jobs running, 3 waiting, 1 suspended")
        single = server.probe_slurm(sample(jobs=[rows[1], "#queue-ok"]))
        self.assertIn("suspended", single["state"])
        self.assertNotIn("waiting", single["say"])
        cut = server.probe_slurm(sample(jobs=[rows[0].replace("1-5:2%2", "1-5,..."), "#queue-ok"]))
        self.assertIn("incomplete queue", cut["say"])
        self.assertNotIn("1 waiting", cut["say"])
        missing = server.probe_slurm(sample(jobs=[rows[1].replace("SUSPENDED", ""), "#queue-ok"]))
        self.assertFalse(missing["queue_complete"])

    def test_only_ended_tasks_count_toward_the_last_fourteen(self):
        rows = [f"{i}|train|{state}|00:10:00|01:00:00|8G||1|00:05:00|poolx"
                for i, state in [("11_0", "COMPLETED"), ("11_1", "FAILED"), ("12", "REQUEUED"), ("13", "SUSPENDED")]]
        h = server.probe_slurm(sample(jobs=["11_1|train|RUNNING|0:00|1:00|gpu|gpu:1|4|16G|node", "#queue-ok"], done=rows))
        server.labjobs.mark(h, dict(kind="slurm", label="Cluster"), launches=[])
        self.assertEqual([j["id"] for j in h["done"]], ["11_0"])
        self.assertEqual(h["job_states"]["13"], "suspended")

    def test_gpu_probe_checks_running_allocations_across_nodes_only_on_fresh_complete_polls(self):
        machine = dict(name="lab", label="Cluster", kind="slurm", ssh=["lab"], probe_partitions=["poolx"], gpu_cap=4)
        row = "41|train|RUNNING|0:00|1:00|poolx|2;gres/gpu:a100:2|4|16G|node[1-2]"
        host = server.probe_slurm(sample(jobs=[row, "#queue-ok"]))
        self.assertEqual(host["gpus_in_use"], 4)
        self.assertEqual(host["jobs"][0]["gres"], "gpu:a100:2")
        host.update(kind="slurm", via="lab", checked=1000)
        rd = dict(where="Cluster", argv=["rci", "submit", "-G1", "job"])
        with mock.patch.object(server, "machines_cfg", return_value=[machine]), mock.patch.dict(server.STATUS, hosts={"lab": host}), \
                mock.patch.object(server.time, "time", return_value=1001), mock.patch.object(server, "_batch_text", return_value="#SBATCH -p poolx -t 10\ntrain"):
            self.assertIn("already meet", server._probe_assessment(rd)[0])
            machine["gpu_cap"] = 5
            self.assertEqual(server._probe_assessment(rd), [])
            for change in (dict(checked=0), dict(queue_complete=False), dict(via="old"), dict(gpus_in_use=None)):
                with mock.patch.dict(host, change):
                    self.assertIn("Cannot check", server._probe_assessment(rd)[0])
                    self.assertEqual(server._probe_assessment(dict(rd, argv=["rci", "submit", "job"])), [])
        for bad in (row.replace("2;", "?;"), row.replace("a100:2", "a100:?")):
            self.assertIsNone(server.probe_slurm(sample(jobs=[bad]))["gpus_in_use"])

    def test_only_running_gpu_resources_count_toward_my_gpus(self):
        rows = [f"{i}|train|{state}|0:00|1:00|gpu|{gres}|4|16G|node" for i, state, gres in (
            (11, "RUNNING", "gres/gpu:a100:2,gres/gpu:h100:1,gres/scratch:50"),
            (12, "RUNNING", "gres/scratch:2"),
            (13, "RUNNING", "gpu:1"),
            (14, "PENDING", "gpu:8"),
        )]
        self.assertEqual(server.probe_slurm(sample(jobs=rows))["gpus_in_use"], 4)

    def test_only_waiting_compact_arrays_offer_a_whole_array_stop(self):
        rows = [f"{i}|train|{state}|0:00|1:00|gpu|gpu:1|4|16G|node" for i, state in
                [("11_[1-5%2]", "PENDING"), ("12_[1-3]", "RUNNING"), ("13_4", "PENDING"), ("14_[1-]", "PENDING")]]
        self.assertEqual([j["id"] for j in server.probe_slurm(sample(jobs=rows + ["#queue-ok"]))["jobs"] if j.get("array")], ["11_[1-5%2]"])

    def test_whole_array_stop_requires_known_task_counts(self):
        import machine_stop
        row = "124_[0-3]|sweep|PENDING|0:00|1:00|gpu|gpu:1|4|16G|(Priority)"
        for tail in ([], ["124_6|cut", "#queue-ok"], [row.replace("[0-3]", "[6-8,...]"), "#queue-ok"]):
            probe = dict(server.probe_slurm(sample(jobs=[row, *tail])), kind="slurm")
            self.assertFalse(probe["jobs"][0].get("array"), tail)
            self.assertIsNone(machine_stop.target({"kind": "slurm"}, probe, "124_[0-3]")[0], tail)
        other = server.probe_slurm(sample(jobs=[row, "1240_6|cut", "#queue-ok"]))
        self.assertTrue(other["jobs"][0]["array"])

    def test_long_gres_name_keeps_its_partition(self):
        r = server.probe_slurm(sample())
        self.assertEqual((r["pools"]["vendor_modelz_longname"]["total"], r["pools"]["vendor_modelz_longname"]["free"]), (8, 5))
        self.assertEqual(r["skipped"], 0)

    def test_lines_not_read_are_counted(self):
        r = server.probe_slurm(sample((NODE, "garbage"), jobs=("12|name|RUNNING",), done=("12|name|COMPLETED",)))
        self.assertTrue(r["ok"])
        self.assertEqual(r["skipped"], 3)
        self.assertEqual(r["pools"]["vendor_modelz_longname"]["free"], 5)

    def test_command_asks_for_cpus_state(self):
        self.assertIn("CPUsState", server.SLURM_CMD)
        self.assertNotIn("Gres:24", server.SLURM_CMD)

    def test_control_character_is_not_understood(self):
        for name in ("nx\x1b[31m01", "\tnx01", "nx01\t"):
            r = server.probe_slurm(sample((NODE.replace("nx01", name),)))
            self.assertEqual(r["skipped"], 1, name)
            self.assertEqual(r["pools"], {}, name)

    def test_overlapping_partitions_count_each_node_once(self):
        r = server.probe_slurm(sample(POOLS))
        self.assertEqual([k for k, d in r["pools"].items() if d["gpu"]], ["vendor_modelz_longname"])
        d = r["pools"]["vendor_modelz_longname"]
        self.assertEqual((d["total"], d["free"], d["nodes"], d["out"]), (8, 5, 2, 1))
        self.assertEqual(d["parts"], sorted("poolx" + s for s in SUFFIXES))
        self.assertEqual(r["say"], "5 GPUs free")

    def test_shared_node_out_of_service_on_either_row_is_not_free(self):
        down = NODE.replace("poolx", "poolxfast").replace("mix", "down*")
        for rows in ((NODE, down), (down, NODE)):
            d = server.probe_slurm(sample(rows))["pools"]["vendor_modelz_longname"]
            self.assertEqual(d["parts"], ["poolx", "poolxfast"])
            self.assertEqual((d["nodes"], d["out"], d["free"], d["total"], d["cores_free"]), (1, 1, 0, 0, 0))

    def test_invalid_core_counts_cannot_inflate_a_pool(self):
        row = "cpuy|cy01|idle|0/8/0/8|(null)|gpu:0|4:00:00|"
        bad = row.replace("cy01", "cy02").replace("0/8/0/8", "0/80/0/8")
        r = server.probe_slurm(sample((row, bad)))
        d = r["pools"]["cpuy"]
        self.assertEqual((r["skipped"], d["nodes"], d["cores"], d["cores_free"]), (1, 1, 8, 8))

    def test_cpu_pool_counts_cores(self):
        d = server.probe_slurm(sample(POOLS))["pools"]["cpuy"]
        self.assertEqual((d["gpu"], d["cores"], d["cores_free"], d["nodes"], d["out"]), (False, 256, 128, 2, 0))

    def test_names_rename_and_merge_pools(self):
        other = "poolw|nw01|idle|0/16/0/16|gpu:vendor_modelz_80g:2|gpu:vendor_modelz_80g:0|4:00:00|"
        r = server.probe_slurm(sample((NODE, other)), {"vendor_modelz_longname": "Z9", "vendor_modelz_80g": "Z9"})
        self.assertEqual(list(r["pools"]), ["Z9"])
        self.assertEqual((r["pools"]["Z9"]["total"], r["pools"]["Z9"]["free"], r["pools"]["Z9"]["parts"]), (10, 7, ["poolw", "poolx"]))

    def test_default_names_of_gpu_pools(self):
        def pools(*models, names=None):
            return list(server.probe_slurm(sample(tuple(f"p{i}|n{i}|idle|0/16/0/16|gpu:{m}:2(S:0-1)|gpu:{m}:0|4:00:00|" for i, m in enumerate(models))), names)["pools"])
        self.assertEqual(sorted(pools("acme_zx900_nvl", "q7", "3g.20gb")), ["3g.20gb", "Q7", "ZX900"])
        self.assertEqual(sorted(pools("acme_zx900_40gb", "acme_zx900_80gb")), ["acme_zx900_40gb", "acme_zx900_80gb"])
        self.assertEqual(pools("acme_zx900_nvl", names={"acme_zx900_nvl": "Mine"}), ["Mine"])
        self.assertEqual(pools("acme-zx900-sxm9-80gb"), ["ZX900"])
        self.assertEqual(pools("acme_zx900_2g.20gb"), ["acme_zx900_2g.20gb"])

    def test_short_gpu_name_cannot_absorb_an_existing_pool(self):
        gpu = "long|n1|idle|0/16/0/16|gpu:acme_zx900_nvl:2|gpu:acme_zx900_nvl:0|4:00:00|"
        cpu = "ZX900|n2|idle|0/8/0/8|(null)|(null)|1:00:00|"
        other = "short|n3|idle|0/8/0/8|gpu:q7:4|gpu:q7:1|1:00:00|"
        for node, labels in ((cpu, {}), (other, {"q7": "ZX900"})):
            for nodes in ((gpu, node), (node, gpu)):
                pools = server.probe_slurm(sample(nodes), labels)["pools"]
                self.assertEqual(set(pools), {"ZX900", "acme_zx900_nvl"})
                self.assertEqual(pools["acme_zx900_nvl"]["parts"], ["long"])
                self.assertEqual(pools["ZX900"]["gpu"], node == other)
        merged = server.probe_slurm(sample((gpu, other)), {"acme_zx900_nvl": "ZX900", "q7": "ZX900"})
        self.assertEqual(merged["pools"]["ZX900"]["total"], 6)

    def test_gres_without_model_stays_gpu(self):
        r = server.probe_slurm(sample(("plain|np01|idle|0/16/0/16|gpu:4(S:0-1)|gpu:0|4:00:00|",)))
        self.assertTrue(r["pools"]["plain"]["gpu"])
        self.assertEqual(r["say"], "4 GPUs free")
        r = server.probe_slurm(sample(("plain|np02|idle|0/16/0/16|gpu:1080ti:4(S:0-1)|gpu:1080ti:0|4:00:00|",)))
        self.assertEqual(r["pools"]["1080ti"]["total"], 4)

    def test_bad_pools_is_named_and_machine_kept(self):
        for bad in (["a", "b"], {"vendor_modelz_longname": "<b>x</b>"}):
            cfg, problems = project.check_config(dict(machines=[dict(name="clu", kind="slurm", pools=bad)]))
            self.assertEqual(len([p for p in problems if "pools" in p]), 1)
            self.assertEqual([(m["name"], m["pools"]) for m in cfg["machines"]], [("clu", {})])

    def test_empty_list_of_pools_is_named(self):
        cfg, problems = project.check_config(dict(machines=[dict(name="clu", kind="slurm", pools=[])]))
        self.assertEqual(len([p for p in problems if "pools" in p]), 1)

    def test_unreadable_gpu_usage_adds_no_free_gpus(self):
        for model in ("modelz", "3g.20gb"):   # a model name may start with digits
            r = server.probe_slurm(sample((f"plain|np02|idle|0/16/0/16|gpu:{model}:8(S:0-1)|gpu:{model}:N/A|4:00:00|",)))
            self.assertEqual(r["pools"].get(model, dict(free=0))["free"], 0)
            self.assertEqual(r["skipped"], 1)
        r = server.probe_slurm(sample(("plain|np02|idle|0/16/0/16|gpu:3g.20gb:8(S:0-1)|gpu:3g.20gb:2(IDX:0-1)|4:00:00|",)))
        self.assertEqual((r["pools"]["3g.20gb"]["total"], r["pools"]["3g.20gb"]["free"]), (8, 6))

    def test_poll_keys_status_by_label(self):
        m = project.check_config(dict(machines=[dict(name="clu", kind="slurm", pools={"vendor_modelz_longname": "Z9"})]))[0]["machines"]
        old = dict(server.STATUS["hosts"])
        try:
            with mock.patch.object(server, "machines_cfg", return_value=m), mock.patch.object(server, "ssh", return_value=sample(POOLS)):
                server.poll_once()
            self.assertEqual(sorted(server.STATUS["hosts"]["clu"]["pools"]), ["Z9", "cpuy"])
        finally:
            server.STATUS["hosts"].clear(); server.STATUS["hosts"].update(old); server.PREV.pop("clu", None)

    def test_accounting_row_of_a_wrong_shape_is_counted(self):
        ok = "13|other|COMPLETED|00:10:00|01:00:00|4G||2|00:05:00|poolx"
        for bad in ("12|name||00:10:00|01:00:00|4G||2|00:05:00|poolx", "12|name|FAILED|00:10:00|01:00:00|4G||" + "9" * 4500 + "|00:05:00|poolx",
                    "12|name|FAILED|ten|01:00:00|4G||2|00:05:00|poolx",
                    "12|name|COMPLETED|00:10:00|01:00:00|4G||" + "9" * 4000 + "|00:00:00|poolx", "12|name|FAILED|" + "9" * 4000 + "-00:10:00|01:00:00|4G||2|00:05:00|poolx"):
            r = server.probe_slurm(sample(done=(bad, ok)))
            self.assertEqual((r["skipped"], [j["id"] for j in r["done"]]), (1, ["13"]), bad)

    def test_unreadable_gpu_count_is_counted(self):
        for gres, used in (("gpu:modelz:8(S:0-1)", "gpu:modelz:N/A"), ("gpu:modelz:8(S:0-1)", "(null)"), ("gpu:modelz:" + "9" * 4500, "gpu:modelz:0(IDX:N/A)")):
            r = server.probe_slurm(sample((NODE, f"poolx|nx02|idle|0/8/0/8|{gres}|{used}|4:00:00|")))
            self.assertEqual((r["skipped"], r["pools"]["vendor_modelz_longname"]["free"], r["pools"]["vendor_modelz_longname"]["nodes"]), (1, 5, 1), used)
            self.assertNotIn("modelz", r["pools"], used)

    def test_idle_gpu_node_is_all_free(self):
        r = server.probe_slurm(sample(("poolx|nx02|idle|0/8/0/8|gpu:modelz:8(S:0-1)|gpu:modelz:0(IDX:N/A)|4:00:00|",)))
        self.assertEqual((r["skipped"], r["pools"]["modelz"]["free"]), (0, 8))

    def test_node_without_gpus_is_read(self):
        r = server.probe_slurm(sample((NODE, "poolx|cx01|idle|0/64/0/64|(null)|gpu:0|4:00:00|")))
        self.assertEqual((r["skipped"], r["pools"]["poolx"]["nodes"], r["pools"]["poolx"]["gpu"], r["pools"]["vendor_modelz_longname"]["free"]), (0, 1, False, 5))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_partition_limits_never_round_up_to_fit_a_longer_job(self):
        with open(os.path.join(server.ASSETS, "app.js")) as f:
            dur = next(line for line in f if line.startswith("const dur = "))
        times = [25, 3599, 3600, 86400]
        expected = ["25s", "59min 59s", "1h", "1d"]
        self.assertEqual(list(map(server.dur, times)), expected)
        js = dur + f"console.log(JSON.stringify({times}.map(dur)))"
        self.assertEqual(json.loads(subprocess.check_output(["node", "-e", js])), expected)

    def test_partitions_keep_their_time_limits(self):
        row = lambda p, t: f"{p}|nx01|mix|3/5/0/8|gpu:vendor_modelz_longname:8(S:0-1)|gpu:vendor_modelz_longname:3(IDX:0-2)|{t}|"   # noqa: E731
        r = server.probe_slurm(sample((row("poolxlong", "3-00:00:00"), row("poolx", "1-00:00:00"), row("poolxfast", "4:00:00"))))
        self.assertEqual((r["skipped"], r["pools"]["vendor_modelz_longname"]["limits"]), (0, dict(poolxfast=14400, poolx=86400, poolxlong=259200)))
        r = server.probe_slurm(sample((row("poolx", "infinite"), row("poolxfast", "30:00"))))
        self.assertEqual((r["skipped"], r["pools"]["vendor_modelz_longname"]["limits"]), (0, dict(poolx=None, poolxfast=1800)))

    def test_unreadable_time_limit_is_counted_and_the_node_kept(self):
        for t in ("4 hours;x", "4:00:\x1b[31m", "n/a", "", "\t4:00:00", "infinite\t", "4:60:00", "30:69"):
            r = server.probe_slurm(sample((NODE.replace("4:00:00", t),)))
            d = r["pools"]["vendor_modelz_longname"]
            self.assertEqual((r["skipped"], d["free"], d["nodes"], d["limits"]), (1, 5, 1, dict(poolx=None)), t)

    def test_empty_last_field_without_a_trailing_separator_keeps_capacity(self):
        missing = NODE.removesuffix("4:00:00|")
        for suffix, skipped, seconds in (("", 1, None), ("   ", 1, None), ("infinite", 0, None), ("59:59", 0, 3599)):
            r = server.probe_slurm(sample((missing + suffix,)))
            self.assertIn("vendor_modelz_longname", r["pools"], suffix)
            d = r["pools"]["vendor_modelz_longname"]
            self.assertEqual((r["skipped"], d["free"], d["limits"]), (skipped, 5, dict(poolx=seconds)))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_card_orders_exact_limits_before_unknown_and_unlimited(self):
        nodes = [NODE.replace("poolx", name).replace("4:00:00", limit) for name, limit in
                 (("plain", "1:00:00"), ("free", "infinite"), ("fast", "59:59"), ("absent", ""))]
        h = server.probe_slurm(sample(nodes, jobs=["#queue-ok"]))
        server.labjobs.mark(h, dict(kind="slurm", label="Cluster"), launches=[])
        with open(os.path.join(server.ASSETS, "app.js")) as f:
            js = f.read()
        script = 'const document = {addEventListener(){}}, esc = String, bar = () => "", ago = () => "", plural = String;\n'
        script += next(line for line in js.splitlines() if line.startswith("const dur = "))
        script += js[js.index("const MSTOP ="):js.index("function workItems()")]
        page = subprocess.check_output(["node", "-e", script + f'console.log(slurmDetail({json.dumps(h)}, 0, "clus"))'], text=True)
        self.assertIn("fast 59min 59s, plain 1h, absent, free</div>", page)

    def test_command_asks_for_the_time_limit(self):
        self.assertIn("Time:|", server.SLURM_CMD)

    def test_page_draws_the_limits_through_esc(self):
        js = open(os.path.join(server.ASSETS, "app.js")).read()
        self.assertIn("esc(p) + (d.limits[p]", js)


if __name__ == "__main__":
    unittest.main()
