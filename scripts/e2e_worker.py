"""Only the isolated E2E server invokes this worker."""

import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
directory = Path(os.environ["WORKBENCH_E2E_DATA"]).resolve()
if not directory.is_relative_to((ROOT / ".runtime").resolve()):
    raise RuntimeError("E2E worker requires an isolated scratch directory")
from e2e_network_guard import install  # noqa: E402

install(directory)
from workbench.errors import DomainError  # noqa: E402
from workbench.resources import research  # noqa: E402


async def owned_web(_database, _config, _key, endpoint, body):
    query = body.get("query", "")
    if endpoint != "search" or not query.startswith("e2e-web-"):
        raise DomainError("e2e_web_scope", "自制浏览器服务只处理明确的测试查询")
    if query.startswith("e2e-web-failure"):
        raise DomainError(
            "web_provider",
            "自制服务返回 HTTP 500",
            502,
            details={
                "request_sent": True,
                "outcome_known": True,
                "diagnostics": {"http_status": 500},
            },
        )
    return {
        "results": [
            {
                "url": "https://example.com/" + query,
                "title": "自制来源",
                "content": "只用于浏览器执行回执验收",
            }
        ],
        "usage": {"credits": 1},
    }


research.tavily_request = owned_web
runpy.run_path(str(ROOT / "scripts/worker.py"), run_name="__main__")
