import hashlib
import json
import socket

import httpx
import pytest

from evomesh import Agent
from evomesh.capabilities import WebPageChanged, web_tool


@pytest.fixture
def web_response(monkeypatch):
    response = {"text": "", "media_type": "text/plain"}
    real_client = httpx.Client
    real_getaddrinfo = socket.getaddrinfo

    def resolve(host, *args, **kwargs):
        if host == "example.com":
            return [
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", 443))
            ]
        # MySQL fixtures and connection pools still need their real resolver.
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)

    def handler(request):
        return httpx.Response(
            200, headers={"content-type": response["media_type"]}, text=response["text"]
        )

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)
    )
    return response


def test_web_fixture_keeps_database_address_resolution(web_response):
    addresses = socket.getaddrinfo("127.0.0.1", 3306, type=socket.SOCK_STREAM)
    assert addresses and all(item[0] == socket.AF_INET for item in addresses)
    assert all(item[4] == ("127.0.0.1", 3306) for item in addresses)


@pytest.mark.parametrize(
    "content,media_type,expected",
    [
        (
            "<h1>Hi</h1><script>hidden</script><p>中文🙂</p>",
            "Text/HTML; charset=utf-8",
            "Hi\n中文🙂",
        ),
        ("  <tag>literal</tag>\n&copy;\t", "text/plain", "  <tag>literal</tag>\n&copy;\t"),
        (
            '{"value":"<tag>literal</tag>&copy;"}',
            "application/json",
            '{"value":"<tag>literal</tag>&copy;"}',
        ),
    ],
)
def test_web_preserves_non_html_and_pages_extracted_characters(
    web_response, content, media_type, expected
):
    web_response.update(text=content, media_type=media_type)
    reader = web_tool(["example.com"])
    arguments = {"url": "https://example.com/page", "limit": 5}
    pieces = []
    while True:
        page = json.loads(reader.invoke(json.dumps(arguments)))
        pieces.append(page["text"])
        assert page["total_chars"] == len(expected)
        assert page["sha256"] == hashlib.sha256(expected.encode()).hexdigest()
        if page["next_offset"] is None:
            break
        arguments.update(offset=page["next_offset"], expected_sha256=page["sha256"])
    assert "".join(pieces) == expected


def test_web_long_pages_survive_agent_serialization_without_data_loss(web_response, store, project):
    content = 'PRIVATE_BODY 中文🙂\x01\t\\"' * 1500
    web_response["text"] = content
    received = []

    class Model:
        def complete(self, messages, tools):
            arguments = {"url": "https://example.com/PRIVATE_URL"}
            if messages[-1]["role"] == "tool":
                raw = messages[-1]["content"]
                assert len(raw) <= 18000
                page = json.loads(raw)
                assert page["offset"] == len("".join(received))
                received.append(page["text"])
                if page["next_offset"] is None:
                    return {"role": "assistant", "content": "Read every character"}
                arguments.update(offset=page["next_offset"], expected_sha256=page["sha256"])
            return {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": str(len(received)),
                        "type": "function",
                        "function": {
                            "name": "read_web",
                            "arguments": json.dumps(arguments),
                        },
                    }
                ],
            }

    agent = Agent(Model(), store, [web_tool(["example.com"])], project=project)
    assert agent.run("Read a synthetic page") == "Read every character"
    assert "".join(received) == content
    assert agent.metrics["tool_errors"] == agent.metrics["tool_output_truncations"] == 0
    assert not store.observations(project)


def test_web_change_is_recoverable_source_linked_evidence(web_response, store, project):
    reader = web_tool(["example.com"])
    web_response["text"] = "PRIVATE_OLD" * 10
    first = json.loads(reader.invoke('{"url":"https://example.com/PRIVATE_URL","limit":5}'))
    web_response["text"] = "PRIVATE_NEW" * 10
    arguments = {
        "url": "https://example.com/PRIVATE_URL",
        "offset": first["next_offset"],
        "expected_sha256": first["sha256"],
    }
    with pytest.raises(WebPageChanged):
        reader.invoke(json.dumps(arguments))

    class Model:
        def complete(self, messages, tools):
            if messages[-1]["role"] == "tool":
                feedback = json.loads(messages[-1]["content"])
                assert feedback["error"] == "WebPageChanged"
                assert "Restart at offset zero" in feedback["feedback"]
                return {"role": "assistant", "content": "Must restart reading"}
            return {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "read",
                        "type": "function",
                        "function": {
                            "name": "read_web",
                            "arguments": json.dumps(arguments),
                        },
                    }
                ],
            }

    agent = Agent(Model(), store, [reader], project=project)
    assert agent.run("Read next page") == "Must restart reading"
    assert agent.metrics["tool_errors"] == 1
    rows = store.observations(project)
    assert len(rows) == 1 and rows[0]["kind"] == "tool_error"
    detail = json.loads(rows[0]["detail"])
    assert detail["capability"] == "web"
    assert detail["source_paths"] == ["src/evomesh/capabilities.py", "src/evomesh/tools.py"]
    assert "PRIVATE_" not in json.dumps(rows)
    restarted = json.loads(reader.invoke('{"url":"https://example.com/PRIVATE_URL"}'))
    assert restarted["text"] == web_response["text"]
    assert restarted["sha256"] != first["sha256"]


def test_web_page_bounds_empty_content_and_response_limits(web_response):
    reader = web_tool(["example.com"])
    page = json.loads(reader.invoke('{"url":"https://example.com"}'))
    assert page["text"] == "" and page["next_offset"] is None and page["total_chars"] == 0
    with pytest.raises(ValueError, match="Offset"):
        reader.invoke('{"url":"https://example.com","offset":1}')
    web_response["text"] = "x" * 1_000_001
    with pytest.raises(ValueError, match="1 MB"):
        reader.invoke('{"url":"https://example.com"}')
    web_response.update(text="payload", media_type="application/json-untrusted")
    with pytest.raises(ValueError, match="Only text"):
        reader.invoke('{"url":"https://example.com"}')


def test_opt_in_links_resolve_relative_urls_and_preserve_default_text(web_response):
    web_response.update(
        media_type="text/html",
        text="""<p>Guide</p>
        <a href="../next?q=1&amp;x=2">Read <b>next</b></a>
        <a href="https://other.example/path">External</a>
        <a href="#section">Section</a>""",
    )
    reader = web_tool(["example.com"])
    args = {"url": "https://example.com/docs/start"}
    plain = json.loads(reader.invoke(json.dumps(args)))
    assert plain["text"] == "Guide\nRead\nnext\nExternal\nSection"
    linked = json.loads(reader.invoke(json.dumps({**args, "include_links": True})))
    assert linked["include_links"] is True
    assert "[Link: https://example.com/next?q=1&x=2]" in linked["text"]
    assert "[Link: https://other.example/path]" in linked["text"]
    assert "[Link: https://example.com/docs/start#section]" in linked["text"]
    assert linked["sha256"] != plain["sha256"]
    with pytest.raises(ValueError, match="configured host"):
        reader.invoke('{"url":"https://other.example/path"}')


def test_links_honor_first_valid_https_base(web_response):
    web_response.update(
        media_type="text/html",
        text="""
        <base href="javascript:ignore"><base href="/manual/">
        <base href="https://other.example/ignored/">
        <a href="chapter">Chapter</a>""",
    )
    page = json.loads(
        web_tool(["example.com"]).invoke('{"url":"https://example.com/start","include_links":true}')
    )
    assert page["text"] == "Chapter\n[Link: https://example.com/manual/chapter]"


@pytest.mark.parametrize(
    "href",
    [
        "javascript:alert(1)",
        "data:text/plain,secret",
        "mailto:a@example.com",
        "http://example.com/",
        "https://user:pass@example.com/",
        "https://example.com:8443/",
        "https://[broken/",
        "https://example.com/" + "x" * 8192,
    ],
)
def test_ineligible_destinations_are_omitted_but_labels_remain(web_response, href):
    web_response.update(media_type="text/html", text=f'<a href="{href}">Label</a>')
    page = json.loads(
        web_tool(["example.com"]).invoke('{"url":"https://example.com/start","include_links":true}')
    )
    assert page["text"] == "Label"


def test_link_pages_are_bounded_and_cover_complete_extracted_snapshot(web_response):
    web_response.update(
        media_type="text/html",
        text="".join(
            f'<a href="/page/{i}?x=&quot;quoted&quot;">中文🙂 {i}</a>' for i in range(600)
        ),
    )
    reader = web_tool(["example.com"])
    args = {"url": "https://example.com/start", "include_links": True}
    parts, digest = [], None
    while True:
        raw = reader.invoke(json.dumps(args))
        assert len(raw) <= 18000
        page = json.loads(raw)
        assert page["offset"] == len("".join(parts))
        digest = digest or page["sha256"]
        assert page["sha256"] == digest
        parts.append(page["text"])
        if page["next_offset"] is None:
            break
        args.update(offset=page["next_offset"], expected_sha256=digest)
    content = "".join(parts)
    assert len(parts) > 1 and content.count("[Link:") == 600
    assert hashlib.sha256(content.encode()).hexdigest() == digest
    assert '[Link: https://example.com/page/599?x="quoted"]' in content


def test_changed_link_target_records_private_web_evidence(web_response, store, project):
    reader = web_tool(["example.com"])
    web_response.update(media_type="text/html", text='<a href="/PRIVATE_OLD">Same label</a>')
    first = json.loads(
        reader.invoke('{"url":"https://example.com/PRIVATE_PAGE","include_links":true}')
    )
    web_response["text"] = '<a href="/PRIVATE_NEW">Same label</a>'

    class Model:
        def complete(self, messages, tools):
            if messages[-1]["role"] == "tool":
                assert json.loads(messages[-1]["content"])["error"] == "WebPageChanged"
                return {"role": "assistant", "content": "Restart reading links"}
            return {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "read",
                        "function": {
                            "name": "read_web",
                            "arguments": json.dumps(
                                {
                                    "url": first["url"],
                                    "include_links": True,
                                    "expected_sha256": first["sha256"],
                                }
                            ),
                        },
                    }
                ],
            }

    agent = Agent(Model(), store, [reader], project=project)
    assert agent.run("Read synthetic links") == "Restart reading links"
    assert agent.metrics["tool_errors"] == 1
    rows = store.observations(project)
    assert len(rows) == 1
    detail = json.loads(rows[0]["detail"])
    assert detail["capability"] == "web"
    assert detail["source_paths"] == ["src/evomesh/capabilities.py", "src/evomesh/tools.py"]
    assert "PRIVATE" not in json.dumps(rows)


def test_link_expansion_is_bounded_even_for_small_response(web_response):
    web_response.update(media_type="text/html", text='<a href="item">Label</a>' * 200)
    url = "https://example.com/" + "x" * 8000 + "/"
    reader = web_tool(["example.com"])
    with pytest.raises(ValueError, match="Extracted HTML exceeds"):
        reader.invoke(json.dumps({"url": url, "include_links": True}))
    # Opt-in link expansion does not change ordinary extraction.
    assert json.loads(reader.invoke(json.dumps({"url": url})))["text"].count("Label") == 200


def test_unclosed_and_nested_anchors_do_not_drop_destinations(web_response):
    web_response.update(media_type="text/html", text='<a href="/one">One<a href="/two">Two')
    page = json.loads(
        web_tool(["example.com"]).invoke('{"url":"https://example.com/start","include_links":true}')
    )
    assert (
        page["text"] == "One\n[Link: https://example.com/one]\nTwo\n[Link: https://example.com/two]"
    )
