"""Explicit live-release smoke test using only eight SHA-pinned owned fixtures.

Never starts a server, Worker, database or business model. Every message has
execute=False and include_images=False. Only the newly created private chat and
its own uploads/jobs may be mutated. Response bodies and credentials are never
printed or saved. --validate-only performs no HTTP requests.
"""

import argparse
import hashlib
import json
import mimetypes
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
INSPECTION = ROOT.parent / ".runtime-inspection"
NATIVE = INSPECTION / "attachment-parser-20261027/verification-native/samples"
DOC = INSPECTION / "attachment-doc-20261028/live-final-v3/samples/normal.doc"
FIXTURES = (
    (
        "MD",
        "sample.md",
        "cd1a6fe0a4970d60feed29cbdcb8e5d6249d6d84e9c3ca5982710c1945119c6e",
        ("Original text 123",),
    ),
    (
        "PNG",
        "sample.png",
        "91152c62c5e8177b6583e9e7fdd2aeed1f1221280d23d3794bcd20b2a1641493",
        ("123",),
    ),
    (
        "PDF",
        "native.pdf",
        "c7cf88ea80febf0abdddb0fcf0df743ad747523f119fb81cd636510df8dd6c35",
        ("PAGE 1", "PAGE 2", "Alpha"),
    ),
    (
        "DOCX",
        "sample.docx",
        "0948a71afceb85328c033e4b595777e3acd229dce31cb7d3a308ffa7d4171862",
        ("Word paragraph 123",),
    ),
    (
        "XLSX",
        "sample.xlsx",
        "38d8178f161073001156cd7f36c5cb3691ce829528312b3f12d8aba1e49e83ad",
        ("CELL", "MERGED"),
    ),
    (
        "PPTX",
        "sample.pptx",
        "b044ff6802c667ed5733f0a3018426cb6d473735c119a0f1bd125815f2582791",
        ("Synthetic slide 123", "Synthetic notes"),
    ),
    (
        "ZIP",
        "sample.zip",
        "76c5105e69856df423b0b10fb44d4abe4e2e748a091eeae78f2dad0e75e8f44d",
        ("Original text 123",),
    ),
    (
        "DOC",
        "normal.doc",
        "a2b6896923118317b433e149dba5ac1f0ce1fe08c080576c980c85721a311285",
        ("MAC DOC NORMAL 123", "ALPHA"),
    ),
)
ZIP_MEMBER = "selected/sample.md"
ACTIVE = {"queued", "running", "pending", "cancel_requested"}
HEALTH_KEYS = (
    "status",
    "version",
    "attachment_contract",
    "active_workers",
    "incompatible_workers",
    "workflow_count",
    "running_issue_count",
)


class SmokeError(Exception):
    def __init__(self, code, **metadata):
        super().__init__(code)
        self.code, self.metadata = code, metadata


def require(condition, code, **metadata):
    if not condition:
        raise SmokeError(code, **metadata)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fixtures(args):
    output = []
    for format_name, name, expected, markers in FIXTURES:
        supplied = args.doc_sample if format_name == "DOC" else args.samples / name
        path = supplied.resolve()
        require(
            path.is_relative_to(INSPECTION.resolve())
            and supplied.is_file()
            and not supplied.is_symlink(),
            "fixture_scope",
            format=format_name,
        )
        data = path.read_bytes()
        require(
            len(data) <= 1024 * 1024 and sha(data) == expected, "fixture_hash", format=format_name
        )
        output.append(
            {
                "format": format_name,
                "name": name,
                "path": path,
                "bytes": data,
                "sha256": expected,
                "markers": markers,
            }
        )
    return output


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, _req, _fp, _code, _msg, _headers, _newurl):
        raise SmokeError("redirect_refused")


class ReleaseSmoke:
    def __init__(self, args, owned):
        self.args, self.owned = args, owned
        origin = urlsplit(args.base_url)
        require(
            origin.scheme in {"http", "https"}
            and origin.hostname
            and not origin.username
            and not origin.password
            and origin.path in {"", "/"}
            and not origin.query
            and not origin.fragment,
            "base_url_must_be_explicit_origin",
        )
        self.base = args.base_url.rstrip("/")
        self.output = args.output.resolve()
        self.started = time.monotonic()
        self.deadline = self.started + args.budget_seconds
        self.work_deadline = self.deadline - 30
        self.client = build_opener(ProxyHandler({}), NoRedirect())
        self.headers = {"Accept": "application/json"}
        if args.token_env:
            token = os.environ.get(args.token_env)
            require(bool(token), "explicit_token_env_missing")
            self.headers["Authorization"] = "Bearer " + token
        if args.settings_token and not args.validate_only:
            # Explicitly authorized deployment authentication only. Never expose
            # Settings or any credential in output, logs, saved argv or reports.
            sys.path.insert(0, str(ROOT / "backend"))
            from workbench.config import get_settings

            token = get_settings().api_token.get_secret_value()
            if token:
                self.headers["Authorization"] = "Bearer " + token
        self.conversation = None
        self.items, self.jobs, self.representations = {}, set(), set()
        self.requests = Counter()
        self.cleanup = False
        self.run_id = uuid4().hex[:12]
        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d")
        self.title = f"附件发布验收 {today} {self.run_id}"
        self.report = {
            "schema_version": 1,
            "base_url": self.base,
            "title": self.title,
            "run_id": self.run_id,
            "mode": "live_api_resident_worker_execute_false",
            "cases": [],
            "passed": False,
            "http_requests": {},
            "limitations": [
                "Global workflow counts can be affected by concurrent user work; no other chat bodies or database are read.",
                "Private-chat deletion is unsupported; owned-only rollback cancels its active attachment jobs and archives the chat, preserving evidence.",
            ],
        }

    def save(self):
        self.report["http_requests"] = dict(self.requests)
        self.report["elapsed_seconds"] = round(time.monotonic() - self.started, 2)
        temporary = self.output / "release-smoke.json.pending"
        temporary.write_text(
            json.dumps(self.report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(self.output / "release-smoke.json")

    def remaining(self):
        remaining = (self.deadline if self.cleanup else self.work_deadline) - time.monotonic()
        require(remaining > 0, "global_wait_budget_exhausted")
        return remaining

    def guard(self, method, path, payload):
        route = urlsplit(path)
        require(
            not route.scheme and not route.netloc and route.path.startswith("/api/"),
            "request_scope",
        )
        route = route.path
        conversation = self.conversation["id"] if self.conversation else None
        if method == "GET":
            if route in {"/api/health", "/api/agents"}:
                return
            if conversation and route in {
                f"/api/conversations/{conversation}",
                f"/api/conversations/{conversation}/messages",
                f"/api/conversations/{conversation}/attachments",
            }:
                return
            for identity, item in self.items.items():
                base = f"/api/attachments/{identity}/versions/{item['version']}"
                if route in {base, base + "/original"}:
                    return
                match = re.fullmatch(
                    re.escape(base)
                    + r"/representations/([0-9a-f-]{36})/(?:manifest|content|assets/[A-Za-z0-9_-]{1,120})",
                    route,
                )
                if match and match[1] in self.representations:
                    return
        if method == "POST" and route == "/api/conversations" and not self.conversation:
            require(
                payload.get("kind") == "private"
                and payload.get("title") == self.title
                and len(payload.get("members", [])) == 1,
                "conversation_creation_scope",
            )
            return
        if (
            conversation
            and method == "POST"
            and route == f"/api/conversations/{conversation}/attachments"
        ):
            return
        if (
            conversation
            and method == "POST"
            and route == f"/api/conversations/{conversation}/messages"
        ):
            require(
                payload.get("execute") is False
                and all(
                    ref.get("include_images") is False for ref in payload.get("attachment_refs", [])
                ),
                "model_execution_forbidden",
            )
            return
        if method == "POST" and any(
            route == f"/api/attachment-jobs/{identity}/actions" for identity in self.jobs
        ):
            require(payload.get("action") in {"retry", "cancel"}, "job_action_forbidden")
            return
        if conversation and method == "PATCH" and route == f"/api/conversations/{conversation}":
            require(
                payload.get("title") == self.title and payload.get("archived") is True,
                "archive_scope",
            )
            return
        raise SmokeError("request_scope", method=method, path=route)

    def call(
        self,
        method,
        path,
        *,
        payload=None,
        body=None,
        content_type=None,
        key=None,
        binary=False,
        expected=200,
        max_bytes=20 * 1024 * 1024,
    ):
        self.guard(method, path, payload)
        headers = dict(self.headers)
        if payload is not None:
            require(body is None, "request_encoding")
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            content_type = "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        if key:
            headers["Idempotency-Key"] = "release-smoke-" + self.run_id + "-" + key
        self.requests[method] += 1
        try:
            with self.client.open(
                Request(self.base + path, data=body, headers=headers, method=method),
                timeout=min(20, self.remaining()),
            ) as response:
                require(
                    response.status == expected,
                    "http_status",
                    status=response.status,
                    method=method,
                    path=urlsplit(path).path,
                )
                length = response.headers.get("Content-Length")
                require(not length or int(length) <= max_bytes, "response_budget")
                data = response.read(max_bytes + 1)
                require(len(data) <= max_bytes, "response_budget")
                if binary:
                    return data, {
                        name: response.headers.get(name, "")
                        for name in (
                            "Content-Type",
                            "Content-Security-Policy",
                            "X-Content-Type-Options",
                            "Content-Disposition",
                        )
                    }
                return json.loads(data)
        except HTTPError as error:
            # Never echo the response body; it may contain credentials or input.
            raise SmokeError(
                "http_status", status=error.code, method=method, path=urlsplit(path).path
            ) from None
        except (URLError, TimeoutError) as error:
            raise SmokeError(
                "http_transport",
                failure_type=type(error).__name__,
                method=method,
                path=urlsplit(path).path,
            ) from None

    def health(self):
        data = self.call("GET", "/api/health")
        return {key: data.get(key) for key in HEALTH_KEYS}

    def remember(self, item):
        require(
            item.get("conversation_id") == self.conversation["id"], "attachment_conversation_scope"
        )
        self.items[item["id"]] = item
        if item.get("job"):
            self.jobs.add(item["job"]["id"])
        if item.get("representation"):
            self.representations.add(item["representation"]["id"])
        return item

    def settle(self, item):
        deadline = min(self.work_deadline, time.monotonic() + self.args.job_wait_seconds)
        observed = []
        while True:
            item = self.remember(
                self.call("GET", f"/api/attachments/{item['id']}/versions/{item['version']}")
            )
            state = item.get("job", {}).get("status")
            if not observed or observed[-1] != state:
                observed.append(state)
            if state not in ACTIVE:
                return item, observed
            require(time.monotonic() < deadline, "attachment_wait_budget", attachment_id=item["id"])
            time.sleep(min(0.5, self.remaining(), max(0, deadline - time.monotonic())))

    def content(self, base, representation, selector):
        cursor, seen, segments = None, set(), []
        for _ in range(100):
            query = {"limit": 50, "selector": json.dumps(selector)}
            if cursor:
                query["cursor"] = cursor
            page = self.call(
                "GET", base + f"/representations/{representation}/content?" + urlencode(query)
            )
            segments.extend(page["segments"])
            cursor = page.get("next_cursor")
            if not cursor:
                return segments
            require(cursor not in seen, "content_cursor_loop")
            seen.add(cursor)
        raise SmokeError("content_page_budget")

    def sample(self, fixture):
        boundary = "mac-release-smoke-" + uuid4().hex
        mime = mimetypes.guess_type(fixture["name"])[0] or "application/octet-stream"
        body = (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="options"\r\n\r\n{{}}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{fixture["name"]}"\r\nContent-Type: {mime}\r\n\r\n'
            ).encode()
            + fixture["bytes"]
            + f"\r\n--{boundary}--\r\n".encode()
        )
        item = self.remember(
            self.call(
                "POST",
                f"/api/conversations/{self.conversation['id']}/attachments",
                body=body,
                content_type="multipart/form-data; boundary=" + boundary,
                expected=201,
                key="upload-" + fixture["format"],
            )
        )
        row = {
            "format": fixture["format"],
            "filename": fixture["name"],
            "attachment_id": item["id"],
            "version_id": item["version_id"],
            "source_sha256": fixture["sha256"],
        }
        self.report["cases"].append(row)
        self.save()
        item, observed = self.settle(item)
        row["observed_job_statuses"] = observed
        base = f"/api/attachments/{item['id']}/versions/{item['version']}"
        selector = {}
        if fixture["format"] == "ZIP":
            require(
                item["status"] == "needs_selection" and item["job"]["status"] == "succeeded",
                "zip_inventory_required",
            )
            old = item["representation"]
            self.call(
                "POST",
                f"/api/attachment-jobs/{item['job']['id']}/actions",
                payload={
                    "action": "retry",
                    "expected_revision": item["job"]["revision"],
                    "options": {"zip_members": [ZIP_MEMBER]},
                },
                key="zip-selection",
            )
            item, retry_observed = self.settle(item)
            require(
                item["representation"] and item["representation"]["id"] != old["id"],
                "zip_retry_representation",
            )
            old_manifest = self.call("GET", base + f"/representations/{old['id']}/manifest")
            require(old_manifest["sha256"] == old["sha256"], "zip_inventory_immutable")
            row.update(
                zip_selection_then_retry=True,
                zip_inventory_preserved=True,
                retry_job_statuses=retry_observed,
            )
            selector = {"zip_members": [ZIP_MEMBER]}
        require(
            item["status"] in {"ready", "partial"}
            and item["job"]["status"] == "succeeded"
            and item["job"].get("attempt", 0) >= 1,
            "resident_worker_parse_failed",
            format=fixture["format"],
            status=item["status"],
        )
        require(
            item["sha256"] == fixture["sha256"] and item["size"] == len(fixture["bytes"]),
            "uploaded_source_hash",
        )
        original, original_headers = self.call("GET", base + "/original", binary=True)
        require(
            original == fixture["bytes"] and sha(original) == fixture["sha256"],
            "original_download_hash",
        )
        require(
            original_headers["Content-Security-Policy"] == "sandbox"
            and original_headers["X-Content-Type-Options"] == "nosniff",
            "original_download_headers",
        )
        representation = item["representation"]
        manifest = self.call("GET", base + f"/representations/{representation['id']}/manifest")
        require(manifest["sha256"] == representation["sha256"], "representation_manifest_hash")
        segments = self.content(base, representation["id"], selector)
        text = "\n".join(segment["text"] for segment in segments)
        require(
            all(marker in text for marker in fixture["markers"]),
            "parsed_content_markers",
            format=fixture["format"],
        )
        if fixture["format"] in {"DOC", "DOCX", "PDF"}:
            require(
                any(segment["kind"] in {"table_cell", "table"} for segment in segments),
                "table_structure",
                format=fixture["format"],
            )
        if fixture["format"] == "ZIP":
            require(
                "UNSELECTED BODY MUST NOT BE READ" not in text
                and all(
                    segment.get("locator", {}).get(
                        "zip_member", segment.get("locator", {}).get("member")
                    )
                    == ZIP_MEMBER
                    for segment in segments
                ),
                "zip_selected_scope",
            )
        assets = manifest.get("assets", [])
        require(len(assets) <= 32, "asset_count_budget")
        for asset in assets:
            asset_id = asset.get("asset_id", asset.get("id"))
            payload, headers = self.call(
                "GET",
                base + f"/representations/{representation['id']}/assets/{asset_id}",
                binary=True,
            )
            require(
                sha(payload) == asset["sha256"] and len(payload) == asset["size"],
                "derived_asset_hash",
            )
            require(
                headers["Content-Security-Policy"] == "sandbox"
                and headers["X-Content-Type-Options"] == "nosniff",
                "derived_asset_headers",
            )
        if fixture["format"] in {"PNG", "PDF", "DOC"}:
            require(bool(assets), "expected_derived_asset", format=fixture["format"])
        if fixture["format"] == "DOC":
            require(
                any(asset.get("kind") == "converted_document" for asset in assets),
                "doc_converted_asset",
            )
        network = manifest.get("parser", {}).get("network", {})
        require(network.get("blocked_attempts") == 0, "parser_external_network_attempts")
        ref = {
            "attachment_id": item["id"],
            "version_id": item["version_id"],
            "representation_id": representation["id"],
            "selector": selector,
            "include_images": False,
        }
        execution = self.call(
            "POST",
            f"/api/conversations/{self.conversation['id']}/messages",
            payload={
                "content": "附件发布验收：保存自制材料引用，不执行模型。 " + fixture["format"],
                "execute": False,
                "max_calls": 1,
                "attachment_refs": [ref],
            },
            expected=202,
            key="freeze-" + fixture["format"],
        )
        require(
            execution.get("workflow_id") is None
            and execution.get("run_id") is None
            and execution.get("used_calls") == 0
            and execution.get("status") in {"draft", "succeeded"}
            and not execution.get("steps"),
            "business_model_execution_detected",
        )
        row.update(
            status=item["status"],
            job_status=item["job"]["status"],
            job_attempt=item["job"]["attempt"],
            original_hash_verified=True,
            content_markers_verified=True,
            segments=len(segments),
            derived_hashes_verified=len(assets),
            parser_network_attempts=0,
            representation_id=representation["id"],
            representation_sha256=representation["sha256"],
            execution_id=execution["id"],
            source_message_id=execution["source_message_id"],
            selector=selector,
            execution_status=execution["status"],
            execute_false=True,
            workflow_id=None,
            run_id=None,
            used_calls=0,
            warning_codes=[warning.get("code") for warning in manifest.get("warnings", [])],
        )
        self.save()
        print(fixture["format"] + ": source/parse/assets/unexecuted-reference verified", flush=True)

    def frozen_messages(self):
        page = self.call("GET", f"/api/conversations/{self.conversation['id']}/messages")
        require(not page.get("has_more"), "owned_message_page_unexpected")
        messages = {message["id"]: message for message in page["messages"]}
        require(
            len(messages) == len(self.report["cases"])
            and all(message["role"] == "user" for message in messages.values()),
            "unexpected_owned_messages",
        )
        for row in self.report["cases"]:
            references = messages[row["source_message_id"]].get("attachment_refs", [])
            require(len(references) == 1, "frozen_reference_missing")
            ref = references[0]
            require(
                ref.get("frozen") is True
                and ref.get("attachment_id") == row["attachment_id"]
                and ref.get("version_id") == row["version_id"]
                and ref.get("sha256") == row["source_sha256"]
                and ref.get("representation_id") == row["representation_id"]
                and ref.get("representation_sha256") == row["representation_sha256"]
                and ref.get("selector") == row["selector"]
                and ref.get("include_images") is False,
                "frozen_reference_integrity",
            )
            row["frozen_reference_verified"] = True

    def owned_archive(self):
        current = self.call("GET", f"/api/conversations/{self.conversation['id']}")
        require(
            current["title"] == self.title and current["kind"] == "private",
            "rollback_conversation_scope",
        )
        payload = {
            key: current.get(key)
            for key in (
                "owner_agent_id",
                "description_mentions",
                "run_settings",
                "title",
                "description",
                "parent_issue_id",
            )
        }
        payload.update(expected_revision=current["revision"], archived=True)
        archived = self.call("PATCH", f"/api/conversations/{current['id']}", payload=payload)
        require(archived.get("archived") is True, "owned_archive_failed")
        return {"archived": True, "revision": archived["revision"], "recoverable": True}

    def rollback(self):
        self.cleanup = True
        result = {
            "scope": "Only attachment IDs returned to this run; no service/config/DB rollback. Unknown committed upload outcomes need manual review of this owned chat.",
            "jobs": [],
            "archive": None,
            "errors": [],
        }
        if self.conversation:
            for known in list(self.items.values()):
                if not known.get("job") or known["job"]["status"] not in ACTIVE:
                    continue
                observation = {"attachment_id": known["id"]}
                result["jobs"].append(observation)
                try:
                    path = f"/api/attachments/{known['id']}/versions/{known['version']}"
                    current = self.remember(self.call("GET", path))
                    job = current["job"]
                    observation["id"] = job["id"]
                    if job["status"] in {"queued", "running"}:
                        self.call(
                            "POST",
                            f"/api/attachment-jobs/{job['id']}/actions",
                            payload={"action": "cancel", "expected_revision": job["revision"]},
                        )
                        observation["cancel_requested"] = True
                    while current["job"]["status"] in ACTIVE:
                        self.remaining()
                        time.sleep(min(0.2, self.remaining()))
                        current = self.remember(self.call("GET", path))
                    observation.update(
                        final_status=current["job"]["status"], terminal_confirmed=True
                    )
                except Exception as error:
                    observation["terminal_confirmed"] = False
                    result["errors"].append(
                        {
                            "attachment_id": known["id"],
                            "code": error.code
                            if isinstance(error, SmokeError)
                            else type(error).__name__,
                        }
                    )
            try:
                result["archive"] = (
                    {"skipped": "explicit_keep_owned"}
                    if self.args.keep_owned
                    else self.owned_archive()
                )
            except Exception as error:
                result["errors"].append(
                    {"operation": "archive", "failure_type": type(error).__name__}
                )
        result["complete_for_known_ids"] = not result["errors"]
        self.report["rollback"] = result

    def run(self):
        try:
            before = self.health()
            self.report["health_before"] = before
            require(
                before.get("status") == "ok"
                and before.get("attachment_contract") == 1
                and before.get("active_workers", 0) >= 1
                and before.get("incompatible_workers", 0) == 0,
                "resident_worker_not_ready",
            )
            agents = self.call("GET", "/api/agents")
            require(bool(agents) and agents[0].get("version_id"), "existing_agent_required")
            self.conversation = self.call(
                "POST",
                "/api/conversations",
                payload={
                    "kind": "private",
                    "title": self.title,
                    "description": "仅本脚本自制附件发布验收；所有消息execute=false；run="
                    + self.run_id,
                    "members": [{"agent_version_id": agents[0]["version_id"], "alias": "附件验收"}],
                },
                expected=201,
            )
            self.report["conversation_id"] = self.conversation["id"]
            self.report["rollback_plan"] = {
                "conversation_id": self.conversation["id"],
                "expected_title": self.title,
                "actions": [
                    "cancel only queued/running attachment jobs belonging to this conversation",
                    "archive this private conversation using its latest revision",
                ],
                "deletion": "private chat deletion unsupported; preserve immutable evidence",
            }
            self.save()
            for fixture in self.owned:
                self.sample(fixture)
            self.frozen_messages()
            after = self.health()
            self.report["health_after"] = after
            self.report["no_model"] = {
                "all_messages_execute_false": True,
                "owned_workflows_created": 0,
                "owned_model_calls": 0,
                "global_workflow_count_unchanged": before.get("workflow_count")
                == after.get("workflow_count"),
                "other_chat_bodies_read": False,
                "model_or_runtime_actions_called": False,
            }
            require(
                before.get("workflow_count") == after.get("workflow_count"),
                "global_workflow_count_changed_concurrent_work_possible",
            )
            if self.args.archive_owned:
                self.report["archive"] = self.owned_archive()
            self.report["passed"] = len(self.report["cases"]) == 8
        except BaseException as error:
            self.report["failure"] = (
                {"code": error.code, **error.metadata}
                if isinstance(error, SmokeError)
                else {
                    "code": "interrupted"
                    if isinstance(error, KeyboardInterrupt)
                    else "smoke_internal_error",
                    "failure_type": type(error).__name__,
                }
            )
            self.rollback()
        finally:
            self.save()
        print(
            json.dumps(
                {
                    "passed": self.report["passed"],
                    "title": self.title,
                    "conversation_id": self.report.get("conversation_id"),
                    "formats_checked": len(self.report["cases"]),
                    "failure": self.report.get("failure"),
                    "report": str(self.output / "release-smoke.json"),
                },
                ensure_ascii=False,
            )
        )
        return 0 if self.report["passed"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url", required=True, help="Explicit API origin, without /api or URL credentials"
    )
    parser.add_argument(
        "--confirm-live",
        action="store_true",
        required=True,
        help="Authorize only this script's clearly labelled private-chat smoke writes",
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="New directory below .runtime-inspection"
    )
    parser.add_argument("--samples", type=Path, default=NATIVE)
    parser.add_argument("--doc-sample", type=Path, default=DOC)
    parser.add_argument("--budget-seconds", type=int, default=900)
    parser.add_argument("--job-wait-seconds", type=int, default=220)
    parser.add_argument(
        "--token-env",
        help="Read only this explicitly named environment variable as the bearer token; never save it",
    )
    parser.add_argument(
        "--settings-token",
        action="store_true",
        help="Explicit permission to read only local Settings.api_token for deployment authentication, in memory",
    )
    parser.add_argument(
        "--archive-owned",
        action="store_true",
        help="Archive only the newly created smoke chat after success",
    )
    parser.add_argument(
        "--keep-owned",
        action="store_true",
        help="Keep the new chat even on failure for coordinated UI acceptance; active owned jobs may still be cancelled",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate pinned fixtures and CLI configuration with zero HTTP requests",
    )
    args = parser.parse_args()
    try:
        require(
            60 <= args.budget_seconds <= 1800
            and 10 <= args.job_wait_seconds <= args.budget_seconds - 30,
            "wait_budget_invalid",
        )
        require(not (args.token_env and args.settings_token), "choose_one_explicit_auth_source")
        require(not (args.archive_owned and args.keep_owned), "choose_one_owned_archive_policy")
        output = args.output.resolve()
        require(
            not output.exists() and output.is_relative_to(INSPECTION.resolve()),
            "new_inspection_output_required",
        )
        owned = fixtures(args)
        output.mkdir(parents=True)
        smoke = ReleaseSmoke(args, owned)
        if args.validate_only:
            smoke.report.update(
                mode="validate_only_zero_http",
                passed=True,
                fixtures=[
                    {
                        "format": item["format"],
                        "name": item["name"],
                        "sha256": item["sha256"],
                        "size": len(item["bytes"]),
                    }
                    for item in owned
                ],
            )
            smoke.save()
            print(
                json.dumps(
                    {"validated_formats": len(owned), "http_requests": 0, "production_writes": 0}
                )
            )
            return 0
        return smoke.run()
    except SmokeError as error:
        print(json.dumps({"passed": False, "failure": {"code": error.code, **error.metadata}}))
        return 1
    except Exception as error:
        # In particular, never let configuration validation print a credential.
        print(
            json.dumps(
                {
                    "passed": False,
                    "failure": {"code": "preflight_failed", "failure_type": type(error).__name__},
                }
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
