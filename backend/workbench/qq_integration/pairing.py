from secrets import token_hex, token_urlsafe

from sqlalchemy import delete, select

from workbench.common import fingerprint, now
from workbench.errors import Conflict, DomainError, NotFound
from workbench.permissions.policy import write_audit
from workbench.qq_integration.models import QQBot, QQDestination, QQGrant, QQPairing, QQTarget


def issue_pairing(db, destination, data):
    bot = db.get(QQBot, data.app_id)
    if bot is None or not bot.enabled:
        raise NotFound("已启用的 QQ 机器人")
    if not destination.active:
        raise Conflict("请先启用 QQ 接入入口")
    if data.allow_publish and destination.chat_scope != "group":
        raise DomainError("qq_group_required", "仅群聊入口可以授权主动发布")
    db.execute(delete(QQPairing).filter_by(destination_id=destination.id, app_id=bot.app_id))
    code = token_urlsafe(16)
    expires_at = now() + 600
    db.add(
        QQPairing(
            destination_id=destination.id,
            app_id=bot.app_id,
            code_hash=fingerprint(code),
            expires_at=expires_at,
            grant_access=data.grant_access,
            allow_publish=data.allow_publish,
        )
    )
    return {"code": code, "expires_at": expires_at}


def find_target(db, app_id, scope, chat_id):
    return db.scalar(select(QQTarget).filter_by(app_id=app_id, chat_scope=scope, chat_id=chat_id))


def capture_pairing(db, event, code):
    pair = db.scalar(select(QQPairing).filter_by(code_hash=fingerprint(code)))
    if not pair or pair.app_id != event["app_id"] or pair.expires_at <= now() or pair.proof:
        return "绑定码无效或已使用，请到 MAC 生成新的绑定码。"
    destination = db.get(QQDestination, pair.destination_id)
    if not destination.active or destination.chat_scope != event["chat_scope"]:
        return "请在 MAC 设置所选类型的私聊或群里提交绑定码。"
    target = db.scalar(
        select(QQTarget).filter_by(destination_id=destination.id, app_id=pair.app_id)
    )
    other_target = find_target(db, pair.app_id, event["chat_scope"], event["chat_id"])
    if other_target and other_target.destination_id != destination.id:
        return "这个聊天已经绑定到另一个 MAC 入口。"
    if target and target.chat_id != event["chat_id"]:
        return "请在已绑定的聊天中使用此码。更换聊天需要先在 MAC 解除绑定。"
    if destination.chat_scope == "group" and event.get("member_role") not in ("admin", "owner"):
        if (
            not target
            or not target.active
            or not pair.grant_access
            or pair.allow_publish is not None
        ):
            return "请由群主或管理员完成群绑定和发布授权。"
    pair.chat_id = event["chat_id"]
    pair.sender_id = event["sender_id"]
    pair.proof = token_hex(3).upper()
    return f"绑定验证号 {pair.proof}。请在 MAC 设置中核对并确认。"


def confirm_pairing(db, destination, pending_id):
    pair = db.get(QQPairing, pending_id)
    if (
        not pair
        or pair.destination_id != destination.id
        or pair.expires_at <= now()
        or not pair.chat_id
        or not pair.sender_id
        or not pair.proof
    ):
        raise Conflict("请重新向 QQ 机器人发送有效绑定码")
    bot = db.get(QQBot, pair.app_id)
    if not destination.active or not bot or not bot.enabled:
        raise Conflict("请先启用入口和机器人")
    target = find_target(db, pair.app_id, destination.chat_scope, pair.chat_id)
    if target and target.destination_id != destination.id:
        raise Conflict("这个聊天已绑定到另一个入口")
    if target is None:
        if db.scalar(
            select(QQTarget.id).filter_by(destination_id=destination.id, app_id=pair.app_id)
        ):
            raise Conflict("解除原绑定后才能更换聊天")
        target = QQTarget(
            destination_id=destination.id,
            app_id=pair.app_id,
            chat_scope=destination.chat_scope,
            chat_id=pair.chat_id,
        )
        db.add(target)
    target.active = True
    target.allow_publish = bool(
        target.allow_publish if pair.allow_publish is None else pair.allow_publish
    )
    target.updated_at = now()
    db.flush()
    if pair.grant_access and db.get(QQGrant, (target.id, pair.sender_id)) is None:
        db.add(QQGrant(target_id=target.id, sender_id=pair.sender_id))
    db.delete(pair)
    write_audit(
        db,
        "qq.target.confirm",
        "确认 QQ 入口绑定",
        {
            "id": destination.id,
            "app_id": bot.app_id,
        },
    )
