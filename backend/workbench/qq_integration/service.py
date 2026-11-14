import asyncio
import logging
import re
from contextlib import suppress
from datetime import datetime
from importlib.util import find_spec

from sqlalchemy import delete, select, update

from workbench.channels.credentials import CredentialVault
from workbench.common import fingerprint, now
from workbench.conversations.registry import create_conversation
from workbench.conversations.schemas import ConversationCreate, MemberCreate
from workbench.errors import DomainError
from workbench.issues.service import lock_graph
from workbench.project_workflows.models import ProjectWorkflowRun
from workbench.projects.models import Project
from workbench.qq_integration.dispatch import execute_command
from workbench.qq_integration.models import (
    QQBot,
    QQDestination,
    QQGrant,
    QQPairing,
    QQPublication,
    QQReceipt,
    QQTarget,
)
from workbench.qq_integration.pairing import capture_pairing, find_target
from workbench.qq_integration.transport import QQTransport, QQTransportError

logger = logging.getLogger(__name__)
REPLY_SECONDS = 300
PUBLICATION_SECONDS = 300
QQ_MENTION = re.compile(r"<\s*(?:@|qqbot-at-everyone\b)[^>]*>", re.IGNORECASE)


def _event_time(event):
    value = event.get("timestamp")
    if isinstance(value, int):
        return float(value)
    if isinstance(value, str):
        with suppress(ValueError, OverflowError, OSError):
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is not None:
                return parsed.timestamp()
    return None


def _is_chat(bot, event, content):
    if not bot.agent_version_id:
        return False
    if event["chat_scope"] == "group":
        return bot.mode == "agent" and content.partition(" ")[0] == "/问"
    return not content.startswith("/") or content.partition(" ")[0] == "/问"


def _owned_ids(db, target, sender_id, content):
    # Limit lookup to the one identifier the caller requested.
    command, _, argument = content.partition(" ")
    identity = argument.split(maxsplit=1)[0] if argument.strip() else ""
    filters = (QQReceipt.target_id == target.id, QQReceipt.sender_id == sender_id)
    results = {"owned_run_ids": (), "owned_execution_ids": ()}
    if command in ("/进度", "/查看") and identity and len(identity) <= 36:
        key = db.scalar(
            select(QQReceipt.run_id).where(*filters, QQReceipt.run_id == identity).limit(1)
        )
        results["owned_run_ids"] = (key,) if key else ()
    if command == "/结果" and identity and len(identity) <= 36:
        key = db.scalar(
            select(QQReceipt.execution_id)
            .where(
                *filters,
                QQReceipt.execution_id == identity,
            )
            .limit(1)
        )
        results["owned_execution_ids"] = (key,) if key else ()
    return results


def _approved_summary(db, target, destination, content):
    parts = content.split()
    if len(parts) != 3 or parts[0] != "/查看" or destination.chat_scope != "group":
        return None
    publication = db.scalar(
        select(QQPublication)
        .filter_by(target_id=target.id, run_id=parts[1], node_key=parts[2])
        .where(QQPublication.status == "sent")
        .order_by(QQPublication.created_at.desc())
        .limit(1)
    )
    if publication and _workflow_shared(db, destination, publication.run_id):
        return f"{publication.text}\n运行 {publication.run_id} · 步骤 {publication.node_key}"
    return "这个机器人暂无该步骤已公开的摘要。可向总 MAC 查询运行进度。"


def _workflow_shared(db, destination, run_id):
    run = db.get(ProjectWorkflowRun, run_id)
    return run and any(
        binding["workflow_id"] == run.project_workflow_id
        for binding in destination.workflow_aliases.values()
    )


class QQConnector:
    """Runs in the API process. QQ never receives a MAC API credential."""

    def __init__(self, database, settings, artifacts, transport=None):
        self.database = database
        self.settings = settings
        self.artifacts = artifacts
        self.transport = transport if transport is not None else QQTransport(self.receive)
        self.configuration = {}
        self.config_errors = {}
        self.task = None
        self.last_cleanup = 0.0

    def status(self, app_id):
        return self.config_errors.get(app_id) or self.transport.status(app_id)

    async def start(self):
        self.task = asyncio.create_task(self._loop())

    async def close(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
        await self.transport.close()

    async def _loop(self):
        while True:
            try:
                await self.tick()
            except Exception:
                logger.exception("QQ connector polling failed")
            await asyncio.sleep(1)

    def _bot_configs(self):
        with self.database.transaction() as db:
            return dict(
                db.execute(
                    select(QQBot.app_id, QQBot.encrypted_secret).where(
                        QQBot.enabled.is_(True),
                    )
                ).all()
            )

    async def tick(self):
        configs = await asyncio.to_thread(self._bot_configs)
        for app_id in self.configuration.keys() - configs.keys():
            await self.transport.stop(app_id)
            self.config_errors.pop(app_id, None)
        for app_id, encrypted in configs.items():
            if self.configuration.get(app_id) == encrypted:
                continue
            await self.transport.stop(app_id)
            self.config_errors.pop(app_id, None)
            try:
                if find_spec("qqbot_agent_sdk") is None:
                    self.config_errors[app_id] = "dependency_missing"
                    continue
                secret = CredentialVault(self.settings).decrypt(f"qq:{app_id}", encrypted)
                await self.transport.start(app_id, secret)
            except (DomainError, QQTransportError):
                self.config_errors[app_id] = "error"
        self.configuration = configs
        if (configs or self.last_cleanup) and now() - self.last_cleanup >= 60:
            await asyncio.to_thread(self._cleanup)
            self.last_cleanup = now()
        if not configs:
            return
        connected = [app_id for app_id in configs if self.status(app_id) == "connected"]
        if not connected:
            return
        items = await asyncio.to_thread(self._delivery_candidates, connected)
        for model, identity, app_id in items:
            if self.status(app_id) != "connected":
                continue
            delivery = await asyncio.to_thread(self._claim, model, identity)
            if delivery:
                await self._send(model, identity, delivery)

    async def receive(self, event):
        await asyncio.to_thread(self.process_event, event)

    def process_event(self, event):
        if event.get("is_bot"):
            return
        app_id, scope, chat_id = event["app_id"], event["chat_scope"], event["chat_id"]
        if scope not in ("c2c", "group") or not 0 < len(chat_id) <= 128:
            return
        event_time = _event_time(event)
        if event["kind"] in ("group_add", "group_remove"):
            if scope == "group" and event["kind"] == "group_remove":
                self._remove_group(app_id, chat_id, event_time)
            return
        if event["kind"] != "message":
            return
        message_id, sender = event.get("message_id"), event.get("sender_id")
        if not message_id or len(message_id) > 512 or not sender or len(sender) > 128:
            return
        if scope == "c2c" and sender != chat_id:
            return
        received_at = now()
        expires_at = min(event_time or received_at, received_at) + REPLY_SECONDS
        if expires_at <= received_at:
            return
        content = " ".join(event.get("content", "").split(maxsplit=1)).strip()[:6000]
        if not content:
            return
        receipt_id = fingerprint([app_id, scope, chat_id, message_id])
        with self.database.transaction() as db:
            lock_graph(db)
            bot = db.get(QQBot, app_id)
            if not bot or not bot.enabled or db.get(QQReceipt, receipt_id):
                return
            target = find_target(db, app_id, scope, chat_id)
            receipt = QQReceipt(
                id=receipt_id,
                app_id=app_id,
                target_id=target.id if target else None,
                chat_scope=scope,
                chat_id=chat_id,
                sender_id=sender,
                message_id=message_id,
                status="pending",
                expires_at=expires_at,
            )
            parts = content.split(maxsplit=1)
            if parts[0] == "/绑定" and len(parts) == 2 and len(parts[1]) <= 80:
                receipt.text = capture_pairing(db, event, parts[1])
            elif not target or not target.active:
                return
            else:
                self._dispatch(db, receipt, target, bot, event, content)
            if receipt.text:
                db.add(receipt)

    def _dispatch(self, db, receipt, target, bot, event, content):
        destination = db.get(QQDestination, target.destination_id)
        grant = db.get(QQGrant, (target.id, receipt.sender_id))
        if not destination or not destination.active or not grant:
            return
        project = db.get(Project, destination.project_id) if destination.project_id else None
        if destination.project_id and (not project or project.archived):
            receipt.text = "此 QQ 入口关联的项目已归档。"
            return
        if (public := _approved_summary(db, target, destination, content)) is not None:
            receipt.text = public
            return
        try:
            with db.begin_nested():
                if grant.conversation_id is None and _is_chat(bot, event, content):
                    conversation = create_conversation(
                        db,
                        ConversationCreate(
                            kind="private",
                            title=f"QQ · {destination.label} · {bot.label}",
                            members=[MemberCreate(agent_version_id=bot.agent_version_id)],
                        ),
                    )
                    grant.conversation_id = conversation.id
                speakers = {}
                if bot.mode == "master" and content.startswith("/组队 "):
                    speakers = dict(
                        db.execute(
                            select(QQBot.agent_version_id, QQBot.label)
                            .join(QQTarget, QQTarget.app_id == QQBot.app_id)
                            .where(
                                QQTarget.destination_id == destination.id,
                                QQTarget.active.is_(True),
                                QQBot.enabled.is_(True),
                                QQBot.mode == "agent",
                            )
                            .order_by(QQBot.app_id)
                        ).all()
                    )
                result = execute_command(
                    db,
                    binding={
                        "mode": bot.mode,
                        "agent_version_id": bot.agent_version_id,
                        "conversation_id": grant.conversation_id,
                        "project_id": destination.project_id,
                        "allow_start": destination.allow_start,
                        "allow_chat": bool(bot.agent_version_id),
                        "speakers": speakers,
                        "workflow_aliases": destination.workflow_aliases,
                        **_owned_ids(db, target, receipt.sender_id, content),
                    },
                    event={**event, "content": content},
                    request_key=f"qq-{receipt.id}",
                    settings=self.settings,
                    store=self.artifacts,
                )
        except DomainError as error:
            receipt.text = (
                error.message
                if error.code.startswith("qq_")
                else "请求未能执行，请在 MAC 查看设置或当前运行。"
            )
        else:
            receipt.text = result.text
            receipt.run_id, receipt.execution_id = result.run_id, result.execution_id

    def _remove_group(self, app_id, chat_id, event_time):
        with self.database.transaction() as db:
            lock_graph(db)
            target = find_target(db, app_id, "group", chat_id)
            if target and (event_time is None or event_time + 1 >= target.updated_at):
                target.active, target.allow_publish = False, False
                db.execute(delete(QQGrant).filter_by(target_id=target.id))
                db.execute(
                    delete(QQPairing).filter_by(destination_id=target.destination_id, app_id=app_id)
                )
            db.execute(
                delete(QQPairing).where(
                    QQPairing.app_id == app_id,
                    QQPairing.chat_id == chat_id,
                )
            )

    def _cleanup(self):
        current = now()
        with self.database.transaction() as db:
            for model, expiry in (
                (QQReceipt, QQReceipt.expires_at),
                (QQPublication, QQPublication.created_at + PUBLICATION_SECONDS),
            ):
                db.execute(
                    update(model)
                    .where(model.status == "pending", expiry <= current)
                    .values(status="expired")
                )
                db.execute(
                    update(model)
                    .where(model.status == "sending", expiry <= current)
                    .values(status="unknown")
                )
            db.execute(
                update(QQReceipt)
                .where(QQReceipt.expires_at <= current, QQReceipt.text.is_not(None))
                .values(text=None)
            )
            db.execute(
                delete(QQReceipt).where(
                    QQReceipt.expires_at < current - 86400,
                    QQReceipt.run_id.is_(None),
                    QQReceipt.execution_id.is_(None),
                )
            )
            db.execute(delete(QQPairing).where(QQPairing.expires_at <= current))

    def _delivery_candidates(self, connected):
        with self.database.transaction() as db:
            replies = db.execute(
                select(QQReceipt.id, QQReceipt.app_id)
                .where(QQReceipt.status == "pending", QQReceipt.app_id.in_(connected))
                .order_by(QQReceipt.expires_at)
                .limit(20)
            ).all()
            publications = db.execute(
                select(QQPublication.id, QQTarget.app_id)
                .join(QQTarget, QQTarget.id == QQPublication.target_id)
                .where(QQPublication.status == "pending", QQTarget.app_id.in_(connected))
                .order_by(QQPublication.created_at)
                .limit(10)
            ).all()
        return [(QQReceipt, identity, app) for identity, app in replies] + [
            (QQPublication, identity, app) for identity, app in publications
        ]

    def _claim(self, model, identity):
        with self.database.transaction() as db:
            lock_graph(db)
            row = db.get(model, identity)
            if row is None or row.status != "pending":
                return None
            target = db.get(QQTarget, row.target_id) if row.target_id else None
            if model is QQReceipt:
                app_id, scope, chat_id = row.app_id, row.chat_scope, row.chat_id
                message_id, expiry, content = row.message_id, row.expires_at, row.text
            else:
                if target is None:
                    return None
                app_id, scope, chat_id = target.app_id, "group", target.chat_id
                message_id, expiry = None, row.created_at + PUBLICATION_SECONDS
                content = f"{row.text}\n运行 {row.run_id} · 步骤 {row.node_key}"
            bot = db.get(QQBot, app_id)
            destination = db.get(QQDestination, target.destination_id) if target else None
            valid = (
                bot
                and bot.enabled
                and (target is None or (target.active and destination and destination.active))
            )
            if valid and model is QQPublication:
                project = db.get(Project, destination.project_id)
                valid = (
                    target.allow_publish
                    and project
                    and not project.archived
                    and _workflow_shared(db, destination, row.run_id)
                )
            final = "sending" if valid and expiry > now() else "expired"
            if (
                db.execute(
                    update(model)
                    .where(model.id == identity, model.status == "pending")
                    .values(status=final)
                ).rowcount
                != 1
                or final != "sending"
            ):
                return None
            return app_id, scope, chat_id, content, message_id

    async def _send(self, model, identity, delivery):
        app_id, scope, chat_id, content, message_id = delivery
        if scope == "group":
            content = QQ_MENTION.sub(lambda match: "＜" + match[0][1:-1] + "＞", content)
        try:
            await self.transport.send_text(app_id, scope, chat_id, content, message_id=message_id)
        except QQTransportError as error:
            status = "failed" if error.status_code and 400 <= error.status_code < 500 else "unknown"
            logger.info("QQ message delivery %s (%s)", status, error.code)
        else:
            status = "sent"
        await asyncio.to_thread(self._finish_delivery, model, identity, status)

    def _finish_delivery(self, model, identity, status):
        with self.database.transaction() as db:
            fields = {"status": status}
            if model is QQReceipt:
                fields["text"] = None
            db.execute(
                update(model)
                .where(model.id == identity, model.status == "sending")
                .values(**fields)
            )
