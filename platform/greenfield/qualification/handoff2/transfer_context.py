"""Observe real OpenCode user capsules on opposite sides of the portable boundary."""
import hashlib
import json
import re

from handoff_host import canonical


def user_texts(request):
    texts = []
    for message in request["messages"]:
        if message.get("role")!="user":
            continue
        content = message.get("content")
        if isinstance(content,str):
            texts.append(content)
        elif isinstance(content,list):
            texts.extend(part["text"] for part in content if isinstance(part,dict) and isinstance(part.get("text"),str))
    return texts


def capsules(text):
    for marker in re.finditer(r'\{\s*"plan"\s*:',text):
        try:
            value,_ = json.JSONDecoder().raw_decode(text[marker.start():])
        except ValueError:
            continue
        if {"workOrderId","workspaceTree","criteria","resultDelivery"}<=value.keys():
            yield value


def source_user_inputs(request, order):
    texts = [text for text in user_texts(request) if any(row["workOrderId"]==order for row in capsules(text))]
    if not texts:
        raise AssertionError("the source model request lacks its genuine native work-order capsule")
    return {hashlib.sha256(text.encode()).hexdigest():text for text in texts}


def receiver_user_inputs(request, order, pending, source):
    texts = user_texts(request)
    digests = [hashlib.sha256(text.encode()).hexdigest() for text in texts]
    archived = source["archivedUserSha256"]
    if not archived or set(archived).intersection(digests):
        raise AssertionError("source transcript entered the new receiver user input")
    markers = [source["nativeTool"][1]["clientDiagnostic"]]
    if source.get("lateTool"):
        markers.extend((source["lateTool"]["question"],source["lateTool"]["nativeRequestRef"]["nativeId"]))
    if any(marker in text for text in texts for marker in markers if marker):
        raise AssertionError("old provider question or bounded timeout became receiver instructions")
    current = [row for text in texts for row in capsules(text)]
    if not current or any(row["workOrderId"]!=order for row in current):
        raise AssertionError("fresh physical user input contains an archived worker capsule")
    for row in current:
        original = row.get("reviewInput") or {}
        if (row["workspaceTree"]!=pending["tree"] or original.get("oid")!=pending["inputOid"]
                or original.get("digest")!="sha256:"+pending["inputSha256"]
                or source["physical"]["operationId"] not in canonical(row).decode()):
            raise AssertionError("physical user capsule differs from the retained obligation or workspace")
    return {"userTexts":texts,"userSha256":digests,"workOrderId":order,"workspaceTree":pending["tree"],
            "inputOid":pending["inputOid"],"inputSha256":pending["inputSha256"]}


def elapsed_within(started_ns, completed_ns, limit_ms):
    elapsed=completed_ns-started_ns
    if elapsed<0 or elapsed>limit_ms*1_000_000:
        raise AssertionError("fresh native work exceeded the frozen receiver time limit")
    return elapsed//1_000_000
