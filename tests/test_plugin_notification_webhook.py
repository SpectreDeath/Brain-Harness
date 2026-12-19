"""Tests for notification_webhook plugin."""

from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from harness.kernel.context import ServiceContext
from harness.services.notification import (
    NOTIFICATION_SERVICE_KEY,
    NotificationService,
    TaskEventResult,
    WebhookDeliveryResult,
)
from plugins.integration_and_io.notification_webhook.main import (
    NotificationWebhookPlugin,
    notify_chat_channel,
    notify_task_event,
    notify_webhook,
)


@pytest.mark.unit
class TestNotificationWebhookPlugin:
    def test_notify_webhook_success(self) -> None:
        mock_response = MagicMock()
        mock_response.getcode.return_value = 200
        mock_response.read.return_value = b'{"ok": true}'
        mock_opener = MagicMock()
        mock_opener.open.return_value.__enter__.return_value = mock_response
        fake_dns = [(2, 1, 6, "", ("93.184.216.34", 443))]

        with patch("socket.getaddrinfo", return_value=fake_dns), patch("urllib.request.build_opener", return_value=mock_opener):
            res = notify_webhook("https://webhook.site/test", {"event": "ping"})
            assert res["status"] == "ok"
            assert res["delivered"] is True
            assert res["status_code"] == 200

    def test_notify_chat_channel_slack(self) -> None:
        mock_response = MagicMock()
        mock_response.getcode.return_value = 200
        mock_response.read.return_value = b"ok"
        mock_opener = MagicMock()
        mock_opener.open.return_value.__enter__.return_value = mock_response
        fake_dns = [(2, 1, 6, "", ("93.184.216.34", 443))]

        with patch("socket.getaddrinfo", return_value=fake_dns), patch("urllib.request.build_opener", return_value=mock_opener):
            res = notify_chat_channel(
                platform="slack",
                webhook_url="https://hooks.slack.com/services/T00/B00/X00",
                title="Task Succeeded",
                message="All 12 plugins loaded.",
                status="success",
                fields={"Duration": "4.2s", "Tests": "165 passed"},
            )
            assert res["status"] == "ok"
            assert res["delivered"] is True

    def test_notify_chat_channel_discord(self) -> None:
        mock_response = MagicMock()
        mock_response.getcode.return_value = 204
        mock_response.read.return_value = b""
        mock_opener = MagicMock()
        mock_opener.open.return_value.__enter__.return_value = mock_response
        fake_dns = [(2, 1, 6, "", ("93.184.216.34", 443))]

        with patch("socket.getaddrinfo", return_value=fake_dns), patch("urllib.request.build_opener", return_value=mock_opener):
            res = notify_chat_channel(
                platform="discord",
                webhook_url="https://discord.com/api/webhooks/00/xx",
                title="System Alert",
                message="Warning event observed.",
                status="warning",
            )
            assert res["status"] == "ok"
            assert res["delivered"] is True

    def test_notify_task_event_local(self) -> None:
        res = notify_task_event(
            event_type="TASK_COMPLETED",
            task_name="Index repository code",
            details={"chunks_indexed": 42},
        )
        assert res["status"] == "ok"
        assert res["event"]["event_type"] == "TASK_COMPLETED"
        assert res["event"]["task_name"] == "Index repository code"
        assert res["event"]["details"]["chunks_indexed"] == 42

    @pytest.mark.asyncio
    async def test_plugin_ioc_lifecycle_and_async_dispatch(self) -> None:
        plugin = NotificationWebhookPlugin()
        assert plugin.name == "plugin.notification_webhook"
        assert NOTIFICATION_SERVICE_KEY in plugin.provides

        ctx = ServiceContext()
        await plugin.on_load(ctx)
        await plugin.on_enable()

        service = ctx.require(NOTIFICATION_SERVICE_KEY)
        assert isinstance(service, NotificationService)

        mock_response = MagicMock()
        mock_response.getcode.return_value = 200
        mock_response.read.return_value = b'{"received": true}'
        mock_opener = MagicMock()
        mock_opener.open.return_value.__enter__.return_value = mock_response
        fake_dns = [(2, 1, 6, "", ("93.184.216.34", 443))]

        with patch("socket.getaddrinfo", return_value=fake_dns), patch("urllib.request.build_opener", return_value=mock_opener):
            async_res = await service.notify_webhook_async(
                "https://api.test/webhook", {"alert": "high_cpu"}
            )
            assert isinstance(async_res, WebhookDeliveryResult)
            assert async_res.status == "ok"
            assert async_res.delivered is True

            card_res = await service.notify_chat_channel_async(
                platform="slack",
                webhook_url="https://hooks.slack.com/services/x/y/z",
                title="Async Deploy Success",
                message="Pipeline green.",
                status="success",
            )
            assert isinstance(card_res, WebhookDeliveryResult)
            assert card_res.delivered is True

        event_res = await service.notify_task_event_async(
            event_type="TASK_STARTED",
            task_name="Async Deep Architecture",
        )
        assert isinstance(event_res, TaskEventResult)
        assert event_res.status == "ok"
        assert event_res.event["event_type"] == "TASK_STARTED"

        await plugin.on_disable()
        await plugin.on_unload()

    @pytest.mark.asyncio
    async def test_webhook_and_openapi_resolver_block_cgnat_ssrf(self) -> None:
        from pathlib import Path
        from harness.ingestion.resolvers import OpenAPISourceResolver

        for bad_url in ("http://100.64.0.1/hook", "http://127.0.0.1/hook", "file:///etc/passwd"):
            res = notify_webhook(bad_url, {"a": 1})
            assert res["status"] == "error" and res["delivered"] is False

        resolver = OpenAPISourceResolver()
        with pytest.raises(ValueError, match="Blocked"):
            await resolver.resolve("openapi:http://100.64.0.1/openapi.json", target_base_dir=Path("."))
