from types import SimpleNamespace

import pytest

from travel_parser.bot import admin
from travel_parser.config import AppConfig


@pytest.fixture
def admin_config(monkeypatch, tmp_path):
    config = AppConfig(
        operators=[],
        reports_dir=str(tmp_path),
        admin_ids=[123],
        admin_usernames=["AanoT24"],
    )
    monkeypatch.setattr(admin, "get_config", lambda: config)
    return config


def test_is_admin_accepts_configured_username_case_insensitively(admin_config):
    assert admin.is_admin(999, "@aanot24")
    assert not admin.is_admin(999, "someone_else")


def test_is_admin_keeps_numeric_id_access(admin_config):
    assert admin.is_admin(123)


@pytest.mark.asyncio
async def test_admin_command_opens_panel_for_configured_username(admin_config):
    sent = []

    async def answer(*args, **kwargs):
        sent.append((args, kwargs))

    message = SimpleNamespace(
        from_user=SimpleNamespace(id=999, username="AanoT24"),
        answer=answer,
    )
    await admin.cmd_admin(message)

    assert sent
    assert "администратора" in sent[0][0][0]
