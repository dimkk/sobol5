"""Observe the stock producer's actual recordPlan call and its next model request."""
import hashlib
import json


def objects(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child)
    elif isinstance(value, str):
        yield value


def capsule(request):
    prefix = "[Sobol managed work plan] "
    values = [json.loads(part[len(prefix):]) for message in request["messages"] if message["role"] == "user"
              for part in objects(message.get("content")) if part.startswith(prefix)]
    if len(values) != 1:
        raise AssertionError("a physical managed request needs one native producer plan capsule")
    return values[0]


def record_first(order, steps, revision, handler, *, before_record=None):
    plan = {"steps": [{k: row[k] for k in ("text", "verify")} for row in steps]}
    encoded = json.dumps(plan, ensure_ascii=False, separators=(",", ":")).encode()
    expected = "sha256:" + hashlib.sha256(encoded).hexdigest()
    view = {"workOrderId": order, "revision": revision, "planRef": expected, "steps": plan["steps"], "requests": []}

    def reply(request, ordinal):
        snap = capsule(request)
        functions = [tool["function"]["name"] for tool in request.get("tools", [])]
        if not view["requests"]:
            if before_record:
                before_record(request)
            if snap["planRevision"] != revision-1 or snap["requiresPlan"] is not True or functions != ["recordPlan"]:
                raise AssertionError("fresh producer did not offer its native recordPlan before the edit")
            view["requests"].append({"ordinal": ordinal, "capture": snap, "tools": functions})
            return {"name": "recordPlan", "arguments": plan}
        if (snap["planRevision"], snap["planRef"], snap["steps"], snap["requiresPlan"]) != (revision, expected, plan["steps"], False):
            raise AssertionError("a later physical model request saw different committed plan bytes")
        if len(view["requests"]) == 1 and not any(
                expected in part for m in request["messages"] if m["role"] == "tool" for part in objects(m["content"])):
            raise AssertionError("the next physical model request missed the real recordPlan tool acknowledgement")
        view["requests"].append({"ordinal": ordinal, "capture": snap})
        return handler(request, ordinal)
    return reply, view


def match_office(read, scope, order, witness):
    public = read("plan.get", scope, arguments={"workOrderId": order})["data"]
    if (public["workOrderId"] != order or public["planVersion"] != witness["revision"]
            or public["planRef"]["digest"] != witness["planRef"] or len(witness["requests"]) < 2
            or [{"text": s["text"], "verify": s["verify"]} for s in public["steps"]] != witness["steps"]):
        raise AssertionError("Office and the physical native producer saw different committed plan versions")
    return public
