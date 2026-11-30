"""Policy drift must deny reuse before opening producer stdio."""
from copy import deepcopy
import unittest

import worker


class Admission(unittest.TestCase):
    def setUp(self):
        self.ref = "1" * 64
        self.image = "sha256:" + "2" * 64
        self.name, self.labels = worker.binding("example", "1")
        self.info = {
            "Id": self.ref, "Image": self.image, "Name": self.name,
            "Config": {"Labels": self.labels, "User": "1000:1000", "WorkingDir": "/workspace",
                       "Entrypoint": "/usr/bin/tini", "Cmd": ["-s", "--", "/usr/bin/sleep", "infinity"],
                       "CreateCommand": ["podman", "create", "--userns=auto"]},
            "EffectiveCaps": [], "BoundingCaps": None,
            "HostConfig": {
                "ReadonlyRootfs": True, "Privileged": False, "NetworkMode": "none",
                "PidMode": "private", "IpcMode": "private", "UsernsMode": "private",
                "SecurityOpt": ["no-new-privileges"], "Devices": [],
                "IDMappings": {"UidMap": ["0:1:65536"], "GidMap": ["0:1:65536"]},
                "Tmpfs": {"/tmp": "rw,nodev,nosuid,noexec"},
            },
            "Mounts": [{"Destination": path, "Name": self.name + suffix, "Type": "volume",
                        "Driver": "local", "RW": True}
                       for path, suffix in (("/workspace", "-work"), ("/state", "-state"))],
        }

    def check(self, record):
        worker.validate_profile(record, self.ref, self.name, self.labels, self.image)

    def test_profile(self):
        self.check(self.info)
        for group, field, value in [
            ("HostConfig", "PidMode", "container:other"), ("HostConfig", "NetworkMode", "host"),
            ("HostConfig", "IpcMode", ""), ("HostConfig", "UsernsMode", "ns:/unknown"),
            ("HostConfig", "SecurityOpt", []), ("HostConfig", "Privileged", True), ("Config", "CreateCommand", []),
            ("HostConfig", "ReadonlyRootfs", False), ("HostConfig", "Devices", ["extra"]),
            ("HostConfig", "Tmpfs", {"/tmp": "rw", "/extra": "rw"}), ("Config", "User", "0"),
            ("Config", "Labels", {}), (None, "BoundingCaps", ["CAP_SYS_ADMIN"]),
            (None, "Mounts", self.info["Mounts"] + [{"Type": "bind"}]),
        ]:
            with self.subTest(field=field, value=value):
                bad = deepcopy(self.info)
                (bad[group] if group else bad)[field] = value
                with self.assertRaises(worker.Blocked):
                    self.check(bad)

    def test_named_volume_has_no_driver_overrides(self):
        name = self.name + "-work"
        volume = {"Name": name, "Driver": "local", "Options": {}, "Labels": self.labels}
        worker.validate_volume(volume, name, self.labels)
        for field, invalid in (("Name", "other"), ("Driver", "other"),
                               ("Options", {"device": "/unrelated"}), ("Labels", {})):
            with self.subTest(field=field), self.assertRaises(worker.Blocked):
                worker.validate_volume(volume | {field: invalid}, name, self.labels)

    def test_exact_recorded_id(self):
        for ref in ("", "short", "latest", "-" + self.ref):
            with self.subTest(ref=ref), self.assertRaises(worker.Blocked):
                worker.exec_argv(ref, ["node"])

    def test_binding_rejects_ambiguous_input(self):
        for order, generation in [("example", "0"), ("a/../b", "1"), ("example", "-1")]:
            with self.assertRaises(worker.Blocked):
                worker.binding(order, generation)


if __name__ == "__main__":
    unittest.main()
