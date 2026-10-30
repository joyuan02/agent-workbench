"""Trusted host launcher: set limits before exec; never uses Python preexec_fn."""

import json
import os
import resource
import sys
from pathlib import Path


def main():
    configuration = Path(sys.argv[1])
    value = json.loads(configuration.read_text())
    configuration.unlink()
    Path(value["cgroup"], "cgroup.procs").write_text(str(os.getpid()))
    resource.setrlimit(resource.RLIMIT_CPU, (600, 601))
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 * 1024, 64 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
    argv = value["argv"]
    os.execv(argv[0], argv)


if __name__ == "__main__":
    main()
