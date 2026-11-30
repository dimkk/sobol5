"""Browser-to-MCP and MCP-to-browser qualification on one installed host."""
import contextlib
from pathlib import Path
import subprocess
from uuid import uuid4

from mcp_receiver_evidence import captured, denied, native_call, require
from office_mcp_scenario import receive, send
from resource_scenario import address, descriptor, listen, ack, complete, read as read_resource


@contextlib.contextmanager
def office(args, origin, bootstrap, scope):
    from runtime_health import stop
    script = Path(__file__).with_name("mcp_receiver_office.mjs")
    with subprocess.Popen([args.kit / "generation/bin/node", script, args.playwright_root, args.chromium],
                          text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True) as proc:
        try:
            send(proc, {"origin": origin, "bootstrap": bootstrap, "scope": scope})
            yield proc
        finally:
            if proc.poll() is None:
                stop(proc)


def qualify_push(args, evidence, origin, bootstrap, scope, client, book, new_work, read, provider_count,
                 standard_turn, issue_client, control):
    name = lambda op: book[op]["mcpName"]
    with evidence.attempt("MC-16") as record, office(args, origin, bootstrap, scope) as browser:
        ready = receive(browser)
        record("office.browser-ready", **ready)
        require(ready["ready"] and ready["document"], "Office live document never opened")
        def observe(seq, title=None):
            send(browser, {"observe": {"seq": seq, "title": title}})
            event = receive(browser)
            record("office.live-framed-observation", **event)
            require(event["document"] == ready["document"] and event["visibleSeq"] == seq
                    and event["frame"]["deliveredThroughCommitSeq"] == seq and event["title"] == title,
                    "installed Office did not observe the submitted commit in the original document")
        work = new_work(record)
        receipt = native_call(record, client, name("workOrder.create"), work)
        require(receipt["status"] == "succeeded", "native MCP work creation failed")
        observe(receipt["commitSeq"], work["args"]["title"])
        current = new_work(record)
        fixed = {"mode": "at", "branchId": scope["branchId"], "commitSeq": receipt["commitSeq"]}
        check = {"scope": scope, "requestId": str(uuid4()), "expected": current["expected"],
                 "args": {"fromReadPoint": fixed, "label": "Receiver checkpoint", "continuation": "portable",
                          "closureRequired": True}}
        checkpoint = native_call(record, client, name("checkpoint.create"), check)
        require(checkpoint["status"] == "succeeded" and checkpoint["resultRef"]["kind"] == "checkpoint",
                "checkpoint-only write lacks a durable checkpoint")
        observe(checkpoint["commitSeq"])
        stale = {**work, "requestId": str(uuid4())}
        denied(record, client, name("workOrder.create"), stale, "STALE_REVISION")
        kept = read(record, "operation.get", {"requestId": stale["requestId"]})["data"]["receipt"]
        require(kept["status"] == "rejected" and kept["resultRef"] is None, "missing receipt-only event")
        observe(kept["commitSeq"])
        send(browser, {"stop": True})
        require(browser.wait(timeout=20) == 0, "Office browser did not close cleanly")

    with evidence.attempt("MC-17") as record:
        orders = read(record, "workOrders.list")["data"]["items"]
        if not orders:
            seed = native_call(record, client, name("workOrder.create"), new_work(record))
            require(seed["status"] == "succeeded", "Office edit needs a native work order")
            orders = read(record, "workOrders.list")["data"]["items"]
        old = orders[0]
        if provider_count() == 0:
            witness = captured(record, "receiver.standard-native-turn", {"modelBoundary": "loopback-deterministic"}, standard_turn)
            require(witness["physicalRequests"] == provider_count() == 1, "external model witness did not see the control")
        desc = descriptor(scope, "state", None)
        uri = address(desc)
        receiver_id, subscriber = issue_client(record)
        subscriber.initialize()
        control(record, receiver_id, "control.grant", ["sobol:read"])
        before = captured(record, "mcp.resources/read", {"uri": uri}, lambda: read_resource(subscriber, desc))
        counter = provider_count()
        new_title = "Office receiver " + str(uuid4())
        with listen(subscriber, [uri]) as (sub_id, take):
            try:
                message = take()
                record("mcp.subscriptions/listen", requested=[uri], response=message)
                ack(message, sub_id, [uri])
                with office(args, origin, bootstrap, scope) as browser:
                    ready = receive(browser)
                    record("office.browser-ready", **ready)
                    require(ready["ready"] and ready["initialCommit"] >= before["readPoint"]["commitSeq"],
                            "Office opened before the subscriber's native grant")
                    send(browser, {"update": {"id": old["id"], "title": new_title}})
                    receipt = receive(browser)
                    record("office.visible-receipt", request={"operation":"workOrder.update","id":old["id"],"title":new_title},
                           response=receipt)
                    require(receipt["document"] == ready["document"] and receipt["channel"] == "office"
                            and receipt["commitSeq"] > before["readPoint"]["commitSeq"], "normal Office form did not commit")
                    change = take()
                    record("mcp.directed-notification", response=change)
                    params = change.get("params", {})
                    require(change.get("method") == "notifications/resources/updated" and params.get("uri") == uri
                            and params.get("_meta") == {"io.modelcontextprotocol/subscriptionId": sub_id},
                            "freshly changed Office order had no directed native resource notification")
                    after = captured(record, "mcp.resources/read", {"uri": uri}, lambda: read_resource(subscriber, desc))
                    require(after["readPoint"]["commitSeq"] == receipt["commitSeq"]
                            and any(e["id"] == old["id"] and e["title"] == new_title for e in after["data"]["entities"]),
                            "MCP fresh read omitted Office's committed change")
                    record("receiver.physical-model-requests", before=counter, after=provider_count())
                    require(provider_count() == counter, "Office reaction unexpectedly forced a model request")
                    send(browser, {"stop": True})
                    require(browser.wait(timeout=20) == 0, "Office browser did not close cleanly")
            finally:
                control(record, receiver_id, "control.revoke", ["sobol:read"])
                terminal = take()
                record("mcp.subscription-complete", response=terminal)
                complete(terminal, sub_id)
