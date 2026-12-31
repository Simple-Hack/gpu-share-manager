"""Desktop startup uses temporary state only; no host sampling or external connections."""
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from support import LocalCase
import hosts_store
import platform_compat


class DesktopStartupTests(LocalCase):
    def run_desktop(self, *commands):
        # Keep optional features out of startup without a wall-clock threshold in CI.
        script = """
import sys
sys.path.insert(0, sys.argv[1])
for name in ('asyncio', 'easytier_engine', 'ssh_scanner', 'updater'):
    sys.modules[name] = None
import backend
backend.main()
"""
        monitor = hosts_store.data_dir() / "monitor"
        monitor.mkdir(parents=True, exist_ok=True)
        with (monitor / "sampler.lock").open("a+b") as lock:
            platform_compat.lock_file_nonblocking(lock)
            data = "".join(json.dumps(cmd) + "\n" for cmd in (*commands, {"op": "quit"}))
            result = subprocess.run(
                [sys.executable, "-IB", "-X", "utf8", "-c", script, str(Path(hosts_store.__file__).parent)],
                input=data, text=True, encoding="utf-8", stdout=subprocess.PIPE, timeout=20, check=True)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_empty_start_then_attach_host(self):
        first, attached, saved = self.run_desktop({"op": "save_host", "host": self.host})
        self.assertEqual((first["kind"], first["hosts"], first["rows"]), ("state", [], []))
        self.assertEqual(attached["available"], ["lab"])
        self.assertEqual(saved, {"kind": "host_saved", "id": "lab"})

    def test_first_state_includes_attached_history_and_aliases(self):
        hosts_store.save_hosts({"lab": self.host})
        root = hosts_store.host_data_dir("lab")
        root.mkdir(parents=True, exist_ok=True)
        unit = "gpu-lease-aaaaaaaaaaaaaaaa"
        row = dict(state="已停止", created=1, peer_id="client", sealed_profile="private")
        (root / "history.json").write_text(json.dumps({unit: row}), encoding="utf-8")
        (hosts_store.data_dir() / "device_aliases.json").write_text('{"client": "example"}', encoding="utf-8")
        state, = self.run_desktop()
        self.assertEqual(state["available"], ["lab"])
        lease, = state["rows"]
        self.assertEqual((lease["unit"], lease["device_alias"]), (unit, "example"))
        self.assertNotIn("sealed_profile", lease)

    def test_batch_rereads_registry_under_lock_and_releases_removed_targets(self):
        before = {"lab": self.host, "removed": dict(self.host, id="removed", port=24091)}
        after = {"lab": dict(self.host, port=24111)}
        with patch.object(hosts_store, "load_hosts", side_effect=[before, after]) as read:
            self.core.attach_hosts()
        self.assertEqual(read.call_count, 2)
        self.assertEqual(list(self.core.managers), ["lab"])
        self.assertEqual(self.core.managers["lab"].config["port"], 24111)
        with (hosts_store.host_data_dir("removed") / "manager.lock").open("a+b") as lock:
            platform_compat.lock_file_nonblocking(lock)
