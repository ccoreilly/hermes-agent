"""Matrix tells the room when an inbound encrypted event could not be decrypted (#undecryptable).

mautrix drops a ``DecryptionError`` event with one crypto WARNING and returns, so a voice note whose
Megolm session was never shared vanishes without the agent ever seeing it. The adapter registers a
``m.room.encrypted`` handler that notices the drop and asks the sender to resend.
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from gateway.config import PlatformConfig


def _make_adapter():
    from plugins.platforms.matrix.adapter import MatrixAdapter
    config = PlatformConfig(
        enabled=True,
        token="syt_test_token",
        extra={"homeserver": "https://matrix.example.org", "user_id": "@bot:example.org"},
    )
    return MatrixAdapter(config)


def _event(event_id="$ev1", sender="@ciaran:example.org", room_id="!room:example.org"):
    return MagicMock(event_id=event_id, sender=sender, room_id=room_id, type="m.room.encrypted")


def _adapter_with(decryptable, sent):
    adapter = _make_adapter()
    adapter._client = MagicMock()
    crypto = MagicMock()
    if decryptable:
        crypto.decrypt_megolm_event = AsyncMock(return_value=MagicMock())
    else:
        crypto.decrypt_megolm_event = AsyncMock(side_effect=RuntimeError("no session with given ID X"))
    adapter._client.crypto = crypto

    async def _send(room_id, text, reply_to=None, metadata=None):
        sent.append((room_id, text))
        return MagicMock(success=True)

    adapter.send = _send
    adapter._is_allowed_matrix_room_event = AsyncMock(return_value=True)
    return adapter


@pytest.fixture(autouse=True)
def _no_grace_delay(monkeypatch):
    import plugins.platforms.matrix.adapter as module
    monkeypatch.setattr(module, "_UNDECRYPTABLE_GRACE_SECONDS", 0.0)


class TestUndecryptableNotice:

    @pytest.mark.asyncio
    async def test_undecryptable_event_gets_a_resend_notice(self):
        sent = []
        adapter = _adapter_with(decryptable=False, sent=sent)
        await adapter._on_undecryptable_event(_event())
        assert len(sent) == 1
        assert sent[0][0] == "!room:example.org"
        assert "couldn't decrypt" in sent[0][1]

    @pytest.mark.asyncio
    async def test_decryptable_event_stays_silent(self):
        """The handler fires for every encrypted event, including ones the crypto pass decrypts."""
        sent = []
        adapter = _adapter_with(decryptable=True, sent=sent)
        await adapter._on_undecryptable_event(_event())
        assert sent == []

    @pytest.mark.asyncio
    async def test_own_and_bridge_events_stay_silent(self):
        sent = []
        adapter = _adapter_with(decryptable=False, sent=sent)
        adapter._is_self_sender = lambda sender: sender == "@bot:example.org"
        await adapter._on_undecryptable_event(_event(sender="@bot:example.org"))
        assert sent == []

    @pytest.mark.asyncio
    async def test_same_event_notified_once(self):
        sent = []
        adapter = _adapter_with(decryptable=False, sent=sent)
        await adapter._on_undecryptable_event(_event())
        await adapter._on_undecryptable_event(_event())
        assert len(sent) == 1

    @pytest.mark.asyncio
    async def test_notice_storm_is_capped_per_room(self):
        """A backlog of unrecoverable events must not become a message storm."""
        sent = []
        adapter = _adapter_with(decryptable=False, sent=sent)
        import plugins.platforms.matrix.adapter as module
        for i in range(6):
            await adapter._on_undecryptable_event(_event(event_id=f"$ev{i}"))
        assert len(sent) == module._UNDECRYPTABLE_NOTICE_LIMIT

    @pytest.mark.asyncio
    async def test_unauthorized_room_is_not_noticed(self):
        sent = []
        adapter = _adapter_with(decryptable=False, sent=sent)
        adapter._is_allowed_matrix_room_event = AsyncMock(return_value=False)
        await adapter._on_undecryptable_event(_event())
        assert sent == []
