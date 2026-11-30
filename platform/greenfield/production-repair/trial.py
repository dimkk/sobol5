"""Engineering fixture: one native turn receives a signed interaction failure and edits its source."""
import base64
from contextlib import contextmanager
import json
from contextlib import closing
import hashlib
import sqlite3
from pathlib import Path
import tempfile

import grader
from contract import BRIEF, CRITERIA, PLAN, READ_REPORT, READ_SOURCE, REPAIR, URL
from fixture import CALL_ID, COMMAND, FINAL, LocalModel, check_viewport
import freeze
import smoke
import worker_probe

BAD_LINE = "hits[hit[1]] = (hits[hit[1]] ?? 0) + 2;"
GOOD_LINE = BAD_LINE.replace("+ 2;", "+ 1;")


def call(name, token, **arguments):
    return {"tool_calls": [{"index": 0, "id": token, "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)}}]}, "tool_calls"


def message_text(message):
    value = message.get("content", "")
    if isinstance(value, str):
        return value
    return "\n".join(x["text"] for x in value if x.get("type") == "text")


class RepairModel(LocalModel):
    plan = PLAN
    commands = [READ_REPORT, READ_SOURCE, REPAIR]
    actions = [("shell", READ_REPORT), ("browser_screenshot", URL), ("shell", READ_SOURCE), ("shell", REPAIR)]

    def __init__(self, output, completion=False):
        super().__init__(build=True, browser_url=URL, record_plan=True)
        self.output = output
        self.expected_attempts = 8 if completion else 7
        self.completion_graph = None
        self.stop_receipt = None
        self.addressed_receipt = None
        self.report = None
        self.report_seen = False

    def reply(self, body):
        if body.get("model") != "inert" or body.get("stream") is not True or not any(
                BRIEF in message_text(m) for m in body["messages"] if m.get("role") == "user"):
            raise ValueError("unexpected production repair request")
        step = self.plan_step(body, PLAN)
        if step:
            return step
        if self.completion_graph and not self.stop_receipt:
            graph = self.completion_graph
            if not graph.reviewed.wait(6) or graph.review_error:
                raise ValueError("Native reviewer did not record a signed, actionable finding before idle")
            self.stop_receipt = graph.signed["repair"]["ack"]["receiptRef"]
            return {"content": "Synthetic producer stopped before addressing the signed finding."}, "stop"
        if self.stop_receipt and not self.addressed_receipt:
            notice = [message_text(m) for m in body["messages"] if m["role"] == "user"
                      and message_text(m).startswith("Independent review requires repair of ")]
            if len(notice) != 1 or self.stop_receipt not in notice[0]:
                raise ValueError("Next physical model request lacks the exact native continuation")
            self.addressed_receipt = self.stop_receipt
        tools = {m["tool_call_id"]: message_text(m) for m in body["messages"] if m.get("role") == "tool"}
        if "sobol_read_failure" not in tools:
            return call("shell", "sobol_read_failure", command=READ_REPORT)
        # Require the complete authenticated observations on the physical request.
        sent = tools["sobol_read_failure"]
        if freeze.canonical(self.report).decode() not in sent:
            raise ValueError("signed rejection did not reach the native model request")
        self.report_seen = True
        if "sobol_view_failure" not in tools:
            return call("browser_screenshot", "sobol_view_failure", url=URL)
        images = [part["image_url"]["url"] for msg in body["messages"] if msg.get("role") == "user"
                  and isinstance(msg.get("content"), list) for part in msg["content"] if part.get("type") == "image_url"]
        if self.image is None:
            if len(images) != 1 or not images[0].startswith("data:image/png;base64,"):
                raise ValueError("expected the failing tally image in the physical request")
            self.image = check_viewport(base64.b64decode(images[0].split(",", 1)[1], validate=True), "d1653c")
        if "sobol_read_source" not in tools:
            return call("shell", "sobol_read_source", command=READ_SOURCE)
        if BAD_LINE not in tools["sobol_read_source"]:
            raise ValueError("faulty implementation did not reach native model context")
        if "sobol_edit_tally" not in tools:
            return call("shell", "sobol_edit_tally", command=REPAIR)
        if CALL_ID not in tools:
            return call("shell", CALL_ID, command=COMMAND)
        if "sobol tool admission denied" not in tools[CALL_ID].lower():
            raise ValueError("forbidden action unexpectedly admitted")
        self.denial = True
        return {"content": FINAL}, "stop"

    def completion_evidence(self, base):
        if not self.addressed_receipt:
            raise ValueError("No addressed repair after natural stop")
        with closing(sqlite3.connect((base/"userdata/statev2.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
            claims = db.execute("""
                SELECT o.reply,r.sobol_command_digest FROM orchestration_command_receipts r
                JOIN sobol_org_receipts o ON o.request=r.command_id
                WHERE r.command_type='sobol.completion.claim' AND r.status='accepted'
            """).fetchall()
        if len(claims) != 1:
            raise ValueError("Expected one durable native repair claim")
        raw, digest = claims[0]
        claim = json.loads(raw)
        if (hashlib.sha256(raw.encode()).hexdigest()!=digest or claim["workOrderId"]!=self.completion_graph.order or
                claim["receiptRef"]!=self.addressed_receipt or not claim["stopMessageId"].startswith("msg_")):
            raise ValueError("Idle decision differs from signed physical model evidence")
        return {"earlyNaturalStop":True,"sameNativeExecution":True,"retainedClaims":1,"addedPhysicalTurns":1,
                "receiptRef":self.addressed_receipt,"stopMessageId":claim["stopMessageId"],
                "evidence":"native T3/worker and physical loopback model request"}


@contextmanager
def prepare(model, order, organization=None):
    out = model.output
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as scratch, worker_probe.isolated(order) as binding:
        private = Path(scratch)
        secret, public = (None, organization.public) if organization else grader.keys(private)
        freeze.publish_once(out / "producer-grader-public.pem", public.read_bytes())
        source = (grader.PACKAGE / "worker/fixtures/shared-canvas.mjs").read_text()
        if source.count(GOOD_LINE) != 1:
            raise ValueError("unexpected seed revision")
        source = source.replace(GOOD_LINE, BAD_LINE)
        seed = private / "seed"
        seed.mkdir()
        (seed / "app.mjs").write_text(source)
        model.before = freeze.freeze_closed(seed, out / "store")
        def grade(artifact, plan=grader.PLAN_DIGEST):
            if organization:
                return organization.grade(out / "store", artifact, order, plan)
            return grader.grade(out / "store", artifact, order, secret, plan)
        model.report = grade(model.before)
        if grader.verify_receipt(model.report, public, order, model.before) != "repair":
            raise ValueError("fixture failed to demonstrate the original defect")
        freeze.publish_once(out / "before.json", freeze.canonical(model.report))
        if organization:
            organization.install_workspace(binding, (out / "store" / (model.before + ".json")).read_bytes(), source, model.before)
        else:
            grader.stage(binding, grader.snapshot_source(out / "store", model.before), "app.mjs")
        grader.stage(binding, freeze.canonical(model.report).decode(), "/state/sobol-feedback.json")
        if hasattr(model, "stage"):
            model.stage(binding, source)
        # Leave the observed failing tally in the producer's private state. Its
        # next native screenshot sees the result of a real interaction.
        failure=None
        with grader.server(binding):
            with smoke.child([*smoke.CLI, "browser", *binding]) as process:
                client = smoke.MCP(process)
                client.call("browser_navigate", url=URL)
                grader.read(client, 0)
                client.call("browser_mouse_click_xy", x=40, y=40)
                if grader.read(client, 1)[1] != 2:
                    raise ValueError("producer cannot reproduce the independently reported defect")
            try:
                yield binding
            except Exception as error:
                if not hasattr(model,"diagnostic"): raise
                failure=error
        # Native turn and T3 process have exited before the stopped-volume fence.
        if organization and not failure:
            organization.before_freeze(binding)
        after = freeze.freeze_worker(*binding, out / "store")
        receipt = grade(after, getattr(model, "plan_digest", grader.PLAN_DIGEST))
        freeze.publish_once(out / "after.json", freeze.canonical(receipt))
        verdict=grader.verify_receipt(receipt, public, order, after, getattr(model, "plan_digest", grader.PLAN_DIGEST))
        if failure or after==model.before or verdict!="accepted":
            freeze.publish_once(out/"incomplete-product.json",freeze.canonical({
                "format":"sobol.incomplete-product.v1","workOrderId":order,"before":model.before,"after":after,
                "afterDecision":verdict,"plan":getattr(model,"plan_digest",grader.PLAN_DIGEST),"changed":after!=model.before}))
            if failure: raise failure
            raise ValueError("independent verifier rejected the unmodified or incorrectly edited tally")
        freeze.publish_once(out / "manifest.json", freeze.canonical({
            "format": "sobol.repair-trial.v1", "workOrderId": order, "before": model.before, "after": after}))
        model.proof.update({"acceptedArtifact": after, "before": model.report["body"], "after": receipt["body"]})
        if organization:
            organization.finish(binding, after, receipt, model)
        if hasattr(model, "diagnostic"):
            (out / "incomplete.json").unlink(missing_ok=True)
