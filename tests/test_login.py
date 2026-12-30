"""Finding the storage channel again after a reinstall."""
import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from tgdrive import service


def channel(id, title=service.CHANNEL, count=0, about="", creator=True, broadcast=True):
    return NS(id=id, title=title, count=count, about=about, creator=creator,
              broadcast=broadcast)


class FakeClient:
    def __init__(self, *channels):
        self.channels, self.created, self.fail = list(channels), 0, False

    async def iter_dialogs(self):
        yield NS(entity=NS(id=1, first_name="A person"))
        for c in self.channels:
            if self.fail:
                raise ConnectionError("offline")
            yield NS(entity=c)

    async def get_messages(self, c, limit):
        return NS(total=c.count)

    async def __call__(self, request):
        if type(request).__name__ == "GetFullChannelRequest":
            return NS(full_chat=NS(about=request.channel.about))
        assert type(request).__name__ == "CreateChannelRequest"
        self.created += 1
        c = channel(900 + self.created, request.title, about=request.about)
        self.channels.append(c)
        return NS(chats=[c])

    async def disconnect(self):
        pass


@pytest.fixture
def sign_in(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "HOME", tmp_path)

    def run(client, api_id=1, api_hash="first"):
        attempt = object.__new__(service.Login)
        attempt.client, attempt.api_id, attempt.api_hash = client, api_id, api_hash
        return asyncio.run(attempt.finish()), service.config()
    return run


def test_reinstall_with_new_api_hash_reuses_channel(sign_in, tmp_path):
    client = FakeClient()
    existed, first = sign_in(client)
    assert not existed and client.created == 1
    (tmp_path / "config.json").unlink()  # fresh install, nothing remembered
    existed, second = sign_in(client, 2, "second")
    assert existed and client.created == 1
    assert second == {"api_id": 2, "api_hash": "second", "channel_id": first["channel_id"]}


def test_renamed_channel_is_recognised(sign_in):
    client = FakeClient(channel(5, "My files", about=service.ABOUT + " Do not edit."))
    assert sign_in(client)[1]["channel_id"] == 5


def test_other_channels_are_left_alone(sign_in):
    client = FakeClient(channel(5, "My blog", 50, "News"), channel(6, creator=False),
                        channel(7, broadcast=False))
    existed, cfg = sign_in(client)
    assert not existed and cfg["channel_id"] == 901


def test_fullest_channel_wins_unless_one_is_remembered(sign_in, tmp_path):
    client = FakeClient(channel(5, count=1), channel(6, count=40), channel(7, count=2))
    assert sign_in(client)[1]["channel_id"] == 6
    (tmp_path / "config.json").write_text(json.dumps({"channel_id": 7}))
    assert sign_in(client)[1]["channel_id"] == 7


def test_remembered_channel_of_another_account_is_dropped(sign_in, tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"channel_id": 7}))
    assert sign_in(FakeClient(channel(5)))[1]["channel_id"] == 5


def test_failed_search_never_creates_a_second_channel(sign_in):
    client = FakeClient(channel(5))
    client.fail = True
    with pytest.raises(ConnectionError):
        sign_in(client)
    assert client.created == 0 and service.config() == {}


@pytest.mark.parametrize("ttl, sent", [(86400, 1), (None, 0)])
def test_auto_delete_is_turned_off(ttl, sent):
    from telethon.tl.types import InputPeerChannel
    from tgdrive.backend import keep_forever
    changes = []

    async def client(request):
        if type(request).__name__ == "GetFullChannelRequest":
            return NS(full_chat=NS(ttl_period=ttl))
        changes.append((type(request).__name__, request.period))
    asyncio.run(keep_forever(client, InputPeerChannel(1, 2)))
    assert changes == [("SetHistoryTTLRequest", 0)] * sent
