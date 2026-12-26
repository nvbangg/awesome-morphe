from pathlib import Path
from urllib.parse import parse_qs

import httpx2
import pytest

from cli import telegram as send_telegram


@pytest.fixture(autouse=True)
def prepare_notification(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, Path]:
    path = tmp_path / "notification.html"
    path.write_text(
        '- <a href="https://github.com/owner/repo?ref=main&amp;name=a_b">owner/repo</a>\n- <code>x &lt; y</code>\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("TG_TOKEN", "test-token")
    monkeypatch.setenv("TG_CHAT", "test-chat")
    return "Updates <daily> & news", path


def test_notification_payload_sends_html_and_escapes_title(block_network, prepare_notification) -> None:
    block_network.side_effect = None
    send_telegram.run(*prepare_notification)
    block_network.assert_called_once()
    request = block_network.call_args.args[0]
    payload = parse_qs(request.content.decode("utf-8"))
    assert request.method == "POST"
    assert payload["chat_id"] == ["test-chat"]
    assert payload["parse_mode"] == ["HTML"]
    text = payload["text"][0]
    assert text.startswith("<b>Updates &lt;daily&gt; &amp; news</b>\n\n")
    assert 'href="https://github.com/owner/repo?ref=main&amp;name=a_b"' in text
    assert "<code>x &lt; y</code>" in text


@pytest.mark.parametrize("failure_kind", ("api", "network"))
def test_notification_failure_stops_with_error(failure_kind, block_network, prepare_notification) -> None:
    if failure_kind == "api":
        block_network.side_effect = None
        block_network.return_value = httpx2.Response(400, json={"description": "Request rejected for test-token"})
    else:
        block_network.side_effect = httpx2.ConnectError(
            "Connection failed for https://api.telegram.org/bottest-token/sendMessage"
        )
    with pytest.raises(SystemExit) as raised:
        send_telegram.run(*prepare_notification)
    block_network.assert_called_once()
    assert raised.value.code not in (None, 0)
    assert "test-token" not in str(raised.value)


@pytest.mark.parametrize("missing", (True, False))
def test_missing_or_empty_file_skips_notification_without_credentials(
    missing, block_network, prepare_notification, monkeypatch
) -> None:
    title, path = prepare_notification
    if missing:
        path.unlink()
    else:
        path.write_text("\n", encoding="utf-8")
    monkeypatch.delenv("TG_TOKEN")
    monkeypatch.delenv("TG_CHAT")
    send_telegram.run(title, path)
    block_network.assert_not_called()
