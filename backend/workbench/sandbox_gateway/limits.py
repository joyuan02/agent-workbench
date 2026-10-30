"""Only a delegated cgroup v2 subtree may enforce process and memory limits."""

from contextlib import suppress
from pathlib import Path

from workbench.errors import DomainError


class CgroupLimits:
    def __init__(self, root=None, memory_mb=2048, pids=128):
        self.root = Path(root).resolve() if root else None
        self.memory_mb, self.pids = memory_mb, pids

    def available(self):
        if not self.root:
            return False
        try:
            mounts = []
            for line in Path("/proc/self/mountinfo").read_text().splitlines():
                left, right = line.split(" - ", 1)
                if right.split()[0] == "cgroup2":
                    mounts.append(Path(left.split()[4]))
            if not any(self.root.is_relative_to(p) for p in mounts):
                return False
            if not {"memory", "pids", "cpu"}.issubset(
                (self.root / "cgroup.subtree_control").read_text().split()
            ):
                return False
            self.create("probe").rmdir()
            return True
        except (OSError, ValueError, DomainError):
            return False

    def create(self, identity):
        if not self.root or not identity.replace("-", "").replace("_", "").isalnum():
            raise DomainError("sandbox_resource_limits", "未配置可用的委派cgroup v2资源边界", 503)
        path = self.root / ("workbench-" + identity)
        try:
            path.mkdir()
            (path / "memory.max").write_text(str(self.memory_mb * 1024 * 1024))
            (path / "pids.max").write_text(str(self.pids))
            (path / "cpu.max").write_text("100000 100000")
            if (path / "memory.swap.max").exists():
                (path / "memory.swap.max").write_text("0")
            return path
        except OSError:
            with suppress(OSError):
                path.rmdir()
            raise DomainError(
                "sandbox_resource_limits", "无法创建资源限制，拒绝执行", 503
            ) from None

    def finish(self, path):
        try:
            if (path / "cgroup.kill").exists():
                (path / "cgroup.kill").write_text("1")
            path.rmdir()
        except OSError:
            pass  # Never reuse a group whose processes have not all exited.
