from __future__ import annotations

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .realtime import organization_group, publish, user_group


class NotificationConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return
        self.notification_groups = await self._authorized_groups(user.pk, user.is_superuser)
        for group in self.notification_groups:
            await self.channel_layer.group_add(group, self.channel_name)
        await self.accept()
        await self.send_json({"event": "connected"})

    async def disconnect(self, close_code):
        for group in getattr(self, "notification_groups", ()):
            await self.channel_layer.group_discard(group, self.channel_name)

    async def receive_json(self, content, **kwargs):
        if content.get("event") == "ping":
            await self.send_json({"event": "pong"})

    async def notification_message(self, event):
        payload = {
            "event": event.get("event", "notification"),
            "title": event.get("title", "اعلان جدید"),
            "message": event.get("message", ""),
            "level": event.get("level", "info"),
            "link": event.get("link", ""),
        }
        for key in (
            "part_request_id",
            "seller_id",
            "sender_id",
            "unread_delta",
            "is_closed",
            "close_reason",
        ):
            if key in event:
                payload[key] = event[key]
        await self.send_json(payload)

    @database_sync_to_async
    def _authorized_groups(self, user_id, is_superuser):
        from saas.models import AccountProfile, Organization, OrganizationMembership

        groups = {user_group(user_id)}
        organization_ids = set(
            OrganizationMembership.objects.filter(user_id=user_id, status="active")
            .values_list("organization_id", flat=True)
        )
        organization_ids.update(
            Organization.objects.filter(owner_id=user_id).values_list("id", flat=True)
        )
        groups.update(organization_group(pk) for pk in organization_ids)
        if is_superuser:
            groups.add("rt_platform_admins")
        if AccountProfile.objects.filter(
            user_id=user_id, public_role="supplier", status="active"
        ).exists():
            groups.add("rt_suppliers")
        return tuple(sorted(groups))


class PartChatConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        from urllib.parse import parse_qs

        user = self.scope.get("user")
        if not await self._platform_chat_enabled():
            await self.close(code=4403)
            return
        self.part_request_id = int(self.scope["url_route"]["kwargs"]["part_request_id"])
        query = parse_qs((self.scope.get("query_string") or b"").decode("utf-8", errors="ignore"))
        requested_seller_id = (query.get("seller") or [""])[0]
        try:
            requested_seller_id = int(requested_seller_id) if requested_seller_id else None
        except (TypeError, ValueError):
            requested_seller_id = None
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return
        self.access = await self._access_context(
            user.pk,
            user.is_superuser,
            self.part_request_id,
            requested_seller_id,
        )
        if not self.access.get("allowed") or not self.access.get("seller_id"):
            await self.close(code=4403)
            return
        self.thread_seller_id = int(self.access["seller_id"])
        self.group_name = f"part_chat_{self.part_request_id}_{self.thread_seller_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        payload = await self._recent_messages(
            self.part_request_id,
            self.thread_seller_id,
            user.pk,
        )
        await self.send_json({"event": "connected", "seller_id": self.thread_seller_id, **payload})

    @database_sync_to_async
    def _platform_chat_enabled(self):
        from .part_chat import platform_part_chat_enabled

        return platform_part_chat_enabled()

    async def disconnect(self, close_code):
        if getattr(self, "group_name", None):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive_json(self, content, **kwargs):
        if content.get("event") == "ping":
            await self.send_json({"event": "pong"})
            return
        message = (content.get("message") or "").strip()
        moderation = await self._moderate_message(message)
        if not moderation["ok"]:
            await self.send_json({"event": "error", "error": moderation["reason"]})
            return
        result = await self._save_message(
            self.part_request_id,
            self.scope["user"].pk,
            self.thread_seller_id,
            message[:1200],
        )
        if not result.get("ok"):
            await self.send_json({
                "event": "chat_state",
                "is_closed": True,
                "close_reason": result.get("close_reason", "گفتگو بسته شده است."),
            })
            return
        saved = result["message"]
        await self.channel_layer.group_send(
            self.group_name,
            {"type": "chat_message", "message": saved, "seller_id": self.thread_seller_id},
        )
        await self._publish_unread_notification(saved)

    @database_sync_to_async
    def _moderate_message(self, message):
        from .chat_moderation import validate_chat_message

        result = validate_chat_message(message)
        return {"ok": result.ok, "reason": result.reason, "category": result.category}

    async def chat_message(self, event):
        if int(event.get("seller_id") or self.thread_seller_id) != self.thread_seller_id:
            return
        message = dict(event["message"])
        message["mine"] = bool(message.get("sender_id") == self.scope["user"].pk)
        if not message["mine"]:
            await self._mark_message_seen(
                message.get("id"),
                self.scope["user"].pk,
                self.part_request_id,
                self.thread_seller_id,
            )
        await self.send_json({"event": "message", "seller_id": self.thread_seller_id, "message": message})

    async def part_chat_state(self, event):
        await self.send_json({
            "event": "chat_state",
            "seller_id": self.thread_seller_id,
            "is_closed": bool(event.get("is_closed")),
            "close_reason": event.get("close_reason", ""),
        })

    @database_sync_to_async
    def _access_context(self, user_id, is_superuser, part_request_id, requested_seller_id=None):
        from django.contrib.auth import get_user_model
        from saas.models import Organization, OrganizationMembership
        from .part_chat import PART_MARKET_MEMBER_ROLES
        from .models import PartOffer, PartRequest, PartRequestChatMessage, PartSeller
        from .security import panel_role_for_user

        user = get_user_model().objects.filter(pk=user_id).first()
        if user is None or panel_role_for_user(user) == "technician":
            return {"allowed": False, "seller_id": None}

        part_request = (
            PartRequest.all_objects.select_related("organization", "repair")
            .filter(pk=part_request_id)
            .first()
        )
        if not part_request:
            return {"allowed": False, "seller_id": None}

        own_seller = PartSeller.objects.filter(user_id=user_id, is_active=True).first()
        if own_seller:
            if requested_seller_id and int(requested_seller_id) != own_seller.pk:
                return {"allowed": False, "seller_id": None}
            participated = (
                PartOffer.all_objects.filter(part_request=part_request, seller=own_seller).exists()
                or PartRequestChatMessage.all_objects.filter(part_request=part_request, seller=own_seller).exists()
            )
            if part_request.status in {"open", "quoted"} or participated:
                return {"allowed": True, "seller_id": own_seller.pk}
            return {"allowed": False, "seller_id": None}

        requested_seller = (
            PartSeller.objects.filter(pk=requested_seller_id, is_active=True).first()
            if requested_seller_id
            else None
        )
        if not requested_seller:
            return {"allowed": False, "seller_id": None}
        participated = (
            PartOffer.all_objects.filter(part_request=part_request, seller=requested_seller).exists()
            or PartRequestChatMessage.all_objects.filter(part_request=part_request, seller=requested_seller).exists()
        )
        if not participated and not is_superuser:
            return {"allowed": False, "seller_id": None}
        if is_superuser:
            return {"allowed": True, "seller_id": requested_seller.pk}
        if part_request.created_by_id == user_id:
            return {"allowed": True, "seller_id": requested_seller.pk}
        organization_id = part_request.organization_id
        owns = Organization.objects.filter(pk=organization_id, owner_id=user_id).exists()
        member = OrganizationMembership.objects.filter(
            organization_id=organization_id,
            user_id=user_id,
            status="active",
            role__in=PART_MARKET_MEMBER_ROLES,
        ).exists()
        if owns or member:
            return {"allowed": True, "seller_id": requested_seller.pk}
        repair_org_id = getattr(part_request.repair, "organization_id", None)
        if repair_org_id and repair_org_id != organization_id:
            owns_repair = Organization.objects.filter(pk=repair_org_id, owner_id=user_id).exists()
            member_repair = OrganizationMembership.objects.filter(
                organization_id=repair_org_id,
                user_id=user_id,
                status="active",
                role__in=PART_MARKET_MEMBER_ROLES,
            ).exists()
            if owns_repair or member_repair:
                return {"allowed": True, "seller_id": requested_seller.pk}
        return {"allowed": False, "seller_id": None}

    @database_sync_to_async
    def _recent_messages(self, part_request_id, seller_id, user_id):
        from .models import PartRequest, PartRequestChatMessage
        from .part_chat import serialize_state, unread_part_chat_summary

        part_request = PartRequest.all_objects.filter(pk=part_request_id).first()
        thread = PartRequestChatMessage.all_objects.filter(
            part_request_id=part_request_id,
            seller_id=seller_id,
        )
        rows = list(thread.select_related("sender", "seller").order_by("-created_at")[:50])
        unread_ids = list(
            thread.exclude(sender_id=user_id)
            .exclude(seen_by__id=user_id)
            .values_list("id", flat=True)
        )
        if unread_ids:
            through = PartRequestChatMessage.seen_by.through
            through.objects.bulk_create(
                [through(partrequestchatmessage_id=message_id, user_id=user_id) for message_id in unread_ids],
                ignore_conflicts=True,
            )
        user = self.scope.get("user")
        remaining, _, _ = unread_part_chat_summary(user)
        return {
            "messages": [self._serialize(row) for row in reversed(rows)],
            "remaining_unread": remaining,
            **serialize_state(part_request),
        }

    @database_sync_to_async
    def _mark_message_seen(self, message_id, user_id, part_request_id, seller_id):
        from .models import PartRequestChatMessage

        if not message_id or not user_id:
            return
        exists = PartRequestChatMessage.all_objects.filter(
            pk=message_id,
            part_request_id=part_request_id,
            seller_id=seller_id,
        ).exists()
        if not exists:
            return
        through = PartRequestChatMessage.seen_by.through
        through.objects.get_or_create(partrequestchatmessage_id=message_id, user_id=user_id)

    @database_sync_to_async
    def _save_message(self, part_request_id, user_id, seller_id, message):
        from django.db import transaction
        from .models import PartRequest, PartRequestChatMessage
        from .part_chat import part_chat_state

        with transaction.atomic():
            part_request = PartRequest.all_objects.select_for_update().get(pk=part_request_id)
            state = part_chat_state(part_request)
            if state.is_closed:
                return {"ok": False, "close_reason": state.reason}
            row = PartRequestChatMessage.all_objects.create(
                organization_id=part_request.organization_id,
                part_request_id=part_request_id,
                sender_id=user_id,
                seller_id=seller_id,
                message=message,
                is_system=False,
            )
        row.sender = self.scope["user"]
        return {"ok": True, "message": self._serialize(row)}

    @database_sync_to_async
    def _publish_unread_notification(self, saved):
        from .models import PartRequest
        from .part_chat import participant_user_ids

        part_request = PartRequest.all_objects.get(pk=self.part_request_id)
        targets = participant_user_ids(
            part_request,
            thread_seller_id=self.thread_seller_id,
            sender_user_id=saved.get("sender_id"),
        )
        groups = [user_group(user_id) for user_id in targets]
        if groups:
            publish(
                groups,
                title="پیام جدید درخواست قطعه",
                message=f"برای درخواست «{part_request.part_name}» پیام تازه‌ای ثبت شد.",
                level="info",
                link=(
                    f"/repairs/parts-market/?chat={part_request.pk}"
                    f"&chat_seller={self.thread_seller_id}#supplierRequests"
                ),
                event="part_chat",
                extra={
                    "part_request_id": part_request.pk,
                    "seller_id": self.thread_seller_id,
                    "sender_id": saved.get("sender_id"),
                    "unread_delta": 1,
                },
            )

    def _serialize(self, row):
        if getattr(row, "is_system", False):
            sender_name = "سامانه"
        else:
            sender_name = (
                getattr(row.sender, "get_full_name", lambda: "")()
                or getattr(row.sender, "username", "کاربر")
            )
            if row.seller_id and row.seller and getattr(row.seller, "user_id", None) == getattr(row.sender, "pk", None):
                sender_name = row.seller.name
        return {
            "id": row.id,
            "sender": sender_name,
            "message": row.message,
            "created_at": row.created_at.strftime("%H:%M"),
            "sender_id": getattr(row.sender, "pk", None),
            "is_system": bool(getattr(row, "is_system", False)),
            "mine": bool(getattr(row.sender, "pk", None) == getattr(self.scope.get("user"), "pk", None)),
        }
