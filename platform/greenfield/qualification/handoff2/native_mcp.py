"""A black-box MCP client for installed-product qualification (stdlib only)."""
import json
import urllib.error
import urllib.parse
import urllib.request


class ProtocolFailure(RuntimeError):
    pass


def rpc_message(response, message_id, *, correlation=None):
    if response.headers.get_content_type() == "application/json":
        message = json.load(response)
    elif response.headers.get_content_type() == "text/event-stream":
        data = []
        for line in response:
            line = line.decode("utf-8").rstrip("\r\n")
            if line.startswith("data:"):
                data.append(line[5:].lstrip(" "))
            elif not line and data:
                message = json.loads("\n".join(data))
                if message.get("id") == message_id:
                    break
                data.clear()
        else:
            raise ProtocolFailure("MCP stream closed before the response")
    else:
        raise ProtocolFailure("MCP returned an unsupported media type")
    if message.get("jsonrpc") != "2.0" or message.get("id") != message_id:
        raise ProtocolFailure("MCP response ID or version differs")
    if "error" in message:
        raise ProtocolFailure(f"MCP {message['error'].get('code')}: {message['error'].get('message')}")
    if correlation is not None:
        correlation.update(requestId=message_id, responseId=message["id"])
    return message["result"]


class Mcp:
    def __init__(self, origin, token):
        url = urllib.parse.urlsplit(origin)
        if url.scheme != "http" or url.hostname != "127.0.0.1" or url.path not in ("", "/"):
            raise ValueError("qualification requires the disposable loopback origin")
        self.url = origin.rstrip("/") + "/mcp"
        self.token = token
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        self.sequence = 0
        self.session = None
        self.protocol = None

    def post(self, method, params=None, *, notify=False, discard_after=None, correlation=None):
        message = {"jsonrpc": "2.0", "method": method}
        if not notify:
            self.sequence += 1
            message["id"] = self.sequence
        if self.protocol == "2026-07-28":
            meta = {"io.modelcontextprotocol/protocolVersion": self.protocol,
                    "io.modelcontextprotocol/clientInfo": {"name": "sobol-independent-verifier", "version": "1"},
                    "io.modelcontextprotocol/clientCapabilities": {}}
            params = {**(params or {}), "_meta": meta}
        if params is not None:
            message["params"] = params
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
                   "Authorization": "Bearer " + self.token}
        if self.protocol == "2026-07-28":
            headers["Mcp-Method"] = method
            if method == "tools/call":
                headers["Mcp-Name"] = params["name"]
        elif self.session:
            headers["Mcp-Session-Id"] = self.session
        if self.protocol:
            headers["Mcp-Protocol-Version"] = self.protocol
        request = urllib.request.Request(self.url, data=json.dumps(message).encode(), headers=headers)
        with self.http.open(request, timeout=30) as response:
            self.session = response.headers.get("Mcp-Session-Id", self.session)
            if discard_after is not None:
                # A separate connection observes a durable commit while this response is
                # still unread. Closing the original stream simulates a lost acknowledgement.
                return discard_after()
            if notify:
                if response.status not in (200, 202, 204):
                    raise ProtocolFailure("MCP notification was not accepted")
                return None
            return rpc_message(response, message["id"], correlation=correlation)

    def initialize(self):
        welcome = self.post("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                            "clientInfo": {"name": "sobol-independent-verifier", "version": "1"}})
        self.protocol = welcome["protocolVersion"]
        self.post("notifications/initialized", notify=True)
        return welcome

    def catalog(self):
        items = {}
        cursor = None
        seen_cursors = set()
        while True:
            result = self.post("tools/list", {"cursor": cursor} if cursor else {})
            for item in result["tools"]:
                name = item["name"]
                if name in items:
                    raise ProtocolFailure(f"duplicate tool in native MCP catalog: {name}")
                items[name] = item
            cursor = result.get("nextCursor")
            if not cursor:
                return items
            if cursor in seen_cursors:
                raise ProtocolFailure("native MCP repeated a pagination cursor")
            seen_cursors.add(cursor)

    def lose_reply_after(self, name, arguments, committed):
        return self.post("tools/call", {"name": name, "arguments": arguments}, discard_after=committed)

    def call(self, name, arguments, *, correlation=None):
        reply = self.post("tools/call", {"name": name, "arguments": arguments}, correlation=correlation)
        if reply.get("isError"):
            raise ProtocolFailure(f"{name} rejected a valid qualification call: {reply.get('content')}")
        if "structuredContent" in reply:
            return reply["structuredContent"]
        content = [item["text"] for item in reply.get("content", []) if item.get("type") == "text"]
        if len(content) != 1:
            raise ProtocolFailure(f"{name} did not return one contract value")
        return json.loads(content[0])


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProtocolFailure("unexpected redirect on local control endpoint")
