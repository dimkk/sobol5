"""Compare wire bytes to the native writer's committed per-request wallet journal."""
import contextlib
import hashlib
import json
import sqlite3


class PhysicalRequestWitness:
    def __init__(self, database, work_order, provider, observations):
        self.database = database
        self.work_order = work_order
        self.provider = provider
        self.observations = observations

    @contextlib.contextmanager
    def reader(self):
        with contextlib.closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as database:
            database.row_factory = sqlite3.Row
            yield database

    def receive(self, handler):
        def reply(request, ordinal):
            # The HTTP receiver hashes the exact raw bytes and assigns this index
            # before invoking the script. Do not reserialize the parsed request.
            digest = self.provider.request_digests[ordinal - 1]
            with self.reader() as db:
                rows = []
                if db.execute("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_prices'").fetchone():
                    rows = db.execute("""
                        SELECT p.attempt,p.logical_id,p.session_id,p.model,p.endpoint,p.generation,
                               p.body_digest,p.work_order_id,p.turn_attempt,j.run AS run_id,j.instance AS instance_id,j.thread AS thread_id,
                               p.max_input,p.max_output,h.branch,h.rev,h.amount,c.settlement,
                               price.model_id,price.input_rate,price.output_rate
                        FROM sobol_control_native_physical p
                        JOIN sobol_control_native_prices price ON price.attempt=p.attempt
                        JOIN sobol_control_native_orders j ON j.attempt=p.turn_attempt
                        JOIN sobol_control_charges c ON c.attempt=p.attempt
                        JOIN sobol_control_charge_evidence h ON h.attempt=p.attempt AND h.action='reserve'
                          AND h.work=j.order_key AND h.account=c.account AND h.branch=c.branch
                        WHERE j.order_id=? AND p.work_order_id=j.order_id AND p.body_digest=? AND p.session_id=j.native_session
                          AND p.model=j.model AND p.generation=(
                            SELECT generation+1 FROM sobol_control_activations WHERE id=j.activation)
                        """, (self.work_order, digest)).fetchall()
            observation = {"phase":"installed-wire-reservation","ordinal":ordinal,"bodySha256":digest,
                           "committedReserves":[dict(row) for row in rows]}
            if getattr(self.provider, "profiles", None):
                pins = [event for event in self.provider.received if event.get("sha256")==digest
                        and event.get("acceptedOrdinal")==ordinal]
                if len(pins)!=1:
                    raise AssertionError("a physical request must resolve to one observed local destination")
                observation["wireEndpoint"]={key:pins[0][key] for key in ("sha256","port","providerId","ordinal","acceptedOrdinal")}
            self.observations.append(observation)
            # The first matching signed-return primary POST is the end of this diagnostic run.
            # The response is never delivered to the model. The checked release remains unchanged.
            if len(rows) == 1:
                import os
                import re
                from native_plan_witness import objects
                charge = dict(rows[0])
                with self.reader() as db:
                    job = db.execute("""SELECT j.*,a.id AS operation FROM sobol_control_native_orders j
                        JOIN sobol_control_activations a ON a.id=j.activation
                        JOIN sobol_control_native_physical p ON p.turn_attempt=j.attempt AND p.session_id=j.native_session
                          AND p.work_order_id=j.order_id AND p.kind='primary' AND p.attempt=? AND p.body_digest=?
                        WHERE j.order_id=? AND j.previous_thread IS NOT NULL AND j.repair_marker IS NOT NULL""",
                        (charge["attempt"],digest,self.work_order)).fetchone()
                    if job is not None:
                        prior = db.execute("SELECT sealed_tree FROM sobol_control_native_orders WHERE thread=? AND order_id=? AND settled=1",
                                           (job["previous_thread"],job["order_id"])).fetchone()
                        imported = [json.loads(row[0]) for row in db.execute("""SELECT response FROM sobol_control_input_imports
                          WHERE json_extract(response,'$.purpose')='managed-work-plan' AND json_extract(response,'$.workOrderId')=?""",(job["order_id"],))]
                        plan_posts = [dict(r) for r in db.execute("""SELECT n.context,s.revision,s.digest
                          FROM sobol_control_native_plan_posts n JOIN sobol_control_plan_snapshots s ON s.thread=n.thread AND s.context=n.context
                          WHERE n.thread=? AND n.attempt=?""",(job["thread"],charge["attempt"]))]
                        earlier = db.execute("SELECT COUNT(*) FROM sobol_control_plan_versions WHERE thread=? AND order_id=?", (job["thread"],job["order_id"])).fetchone()[0]
                        origin_versions = [dict(r) for r in db.execute("SELECT revision,digest FROM sobol_control_plan_versions WHERE thread=? AND order_id=? ORDER BY revision",(job["previous_thread"],job["order_id"]))]
                        packet = json.loads(job["repair_evidence"])
                        report = json.loads(packet["report"])
                        assert prior is not None and prior["sealed_tree"] == job["tree_oid"] and packet["marker"] == job["repair_marker"]
                        assert report["body"]["decision"]=="repair" and report["body"]["binding"]["workOrderId"]==self.work_order and report.get("signature")
                        assert charge["settlement"] is None and charge["turn_attempt"]==job["attempt"] and charge["run_id"]==job["run"]
                        assert observation["wireEndpoint"]["sha256"]==digest and observation["wireEndpoint"]["acceptedOrdinal"]==ordinal
                        prefix="[Sobol managed work plan] "
                        original=[part for msg in request["messages"] if msg.get("role")=="user" for part in objects(msg.get("content")) if part.startswith(prefix)]
                        capture=json.loads(original[0][len(prefix):]) if len(original)==1 else {}
                        tools=[tool.get("function",{}).get("name") for tool in request.get("tools",[])]
                        known={"recordPlan","browser_screenshot","shell","execute","search","read","write","edit","patch","glob","grep","task","todo","webfetch"}
                        def sha(raw): return hashlib.sha256(raw).hexdigest()
                        def canon(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
                        evidence={"format":"sobol.h2.actual-first-repair-post.v1","ordinal":ordinal,"bodySha256":digest,
                          "nativeAttemptSha256":sha(canon([job[k] for k in ("order_id","thread","run","attempt","native_session")])),
                          "chargeSha256":sha(canon([charge["attempt"],charge["turn_attempt"],charge["rev"],charge["amount"],charge["model_id"],charge["body_digest"]])),
                          "heldBeforePost":True,"settlementAtPost":False,"repairEvidenceSha256":sha(canon(report)),
                          "capsuleCount":len(original),"capsuleSha256":sha(original[0].encode()) if len(original)==1 else None,
                          "planRevision":capture.get("planRevision") if type(capture.get("planRevision")) is int else None,
                          "requiresPlan":capture.get("requiresPlan") if type(capture.get("requiresPlan")) is bool else None,
                          "planDigest":capture.get("planRef") if re.fullmatch(r"sha256:[a-f0-9]{64}",str(capture.get("planRef"))) else None,
                          "toolCount":len(tools),"toolNames":[t for t in tools if t in known],"otherToolSha256":[sha(canon(t)) for t in tools if t not in known],
                          "seenRecordPlan":tools.count("recordPlan"),"seenBrowserScreenshot":tools.count("browser_screenshot"),
                          "managedImports":len(imported),"withWorkerPreview":sum(isinstance(i.get("workerPreview"),dict) for i in imported),
                          "repairHasInput":bool(json.loads(job["prompt"]).get("reviewInput")),
                          "childPlansBeforePost":earlier,"sourcePlans":[[v["revision"],v["digest"]] for v in origin_versions if re.fullmatch(r"[a-f0-9]{64}",str(v["digest"]))],
                          "currentSnapshots":[[v["revision"],v["digest"]] for v in plan_posts if v["digest"] is None or re.fullmatch(r"[a-f0-9]{64}",str(v["digest"]))]}
                        print("SOBOL_SIGNED_CHILD_PREPLAN "+json.dumps(evidence,sort_keys=True,separators=(",",":")),flush=True)
                        os._exit(72)
            return handler(request, ordinal)
        return reply

    def verify(self, fixture, *, model_alias="inert", request_count=2, allow_unsettled=False, expected_model=None,
               expected_instance=None):
        observed = [entry for entry in self.observations if entry["phase"] == "installed-wire-reservation"]
        if request_count < 1 or len(observed) != request_count or any(len(entry["committedReserves"]) != 1 for entry in observed):
            raise AssertionError("each expected native POST requires one committed reserve for its exact wire bytes")
        reservations = [entry["committedReserves"][0] for entry in observed]
        if len({row["attempt"] for row in reservations}) != len(reservations):
            raise AssertionError("physical provider POSTs shared a wallet attempt")
        pricing = fixture["pricing"]
        ceiling = pricing["perAttemptReservation"]
        rates = pricing["ratesPerToken"][model_alias]
        selection = expected_model or self.provider.selection
        instance = expected_instance or getattr(self.provider,"instance_id","opencode")
        profile = None
        if expected_instance is not None:
            matches = [item for item in self.provider.profiles if item["instanceId"]==instance and item["selection"]==selection]
            if len(matches)!=1:
                raise AssertionError("authorized installed model and provider instance have no unique physical receiver")
            profile = matches[0]
        registered = json.dumps([instance, selection], ensure_ascii=False, separators=(",", ":")).encode()
        model_id = "t3." + hashlib.sha256(registered).hexdigest()
        expected_hold = {"money": {"currency": pricing["currency"],
                                  "minorUnits": ceiling["maxInputTokens"] * rates["inputMinorUnits"]
                                  + ceiling["maxOutputTokens"] * rates["outputMinorUnits"]},
                         "tokens": ceiling["maxInputTokens"] + ceiling["maxOutputTokens"], "wallTimeMs": None}
        expected_usage = fixture["provider"]["defaultUsage"]
        usage = [expected_usage["inputTokens"], expected_usage["outputTokens"]]
        expected_cost = usage[0] * rates["inputMinorUnits"] + usage[1] * rates["outputMinorUnits"]
        expected_settlement = {"money": {"currency": pricing["currency"], "minorUnits": expected_cost},
                               "tokens": sum(usage), "wallTimeMs": None}
        with self.reader() as db:
            for event, row in zip(observed, reservations):
                if (not all(row[key] for key in ("logical_id", "session_id", "model", "endpoint", "generation"))
                        or row["body_digest"] != event["bodySha256"] or row["work_order_id"] != self.work_order
                        or not row["turn_attempt"] or not row["run_id"] or row["instance_id"] != instance
                        or row["model"] != selection or row["model_id"] != model_id
                        or (row["input_rate"], row["output_rate"]) != (rates["inputMinorUnits"], rates["outputMinorUnits"])
                        or (row["max_input"], row["max_output"]) != (ceiling["maxInputTokens"], ceiling["maxOutputTokens"])
                        or json.loads(row["amount"]) != expected_hold or row["settlement"] is not None):
                    raise AssertionError("physical POST lacked an open, bounded, attributed wallet reserve")
                if profile is not None:
                    actual = event["wireEndpoint"]
                    if (actual["sha256"] != row["body_digest"] or actual["providerId"] != profile["providerId"]
                            or actual["port"] != profile["port"] or row["endpoint"] != profile["baseUrl"]+"/chat/completions"):
                        raise AssertionError("registered profile, actual listener and committed wire destination differ")
                entries = db.execute("""
                    SELECT h.rev,h.amount,c.hold,c.settlement FROM sobol_control_charges c
                    LEFT JOIN sobol_control_charge_evidence h
                      ON c.attempt=h.attempt AND c.branch=h.branch AND c.account=h.account AND h.action='settle'
                    WHERE c.attempt=? AND c.branch=?
                    """, (row["attempt"], row["branch"])).fetchall()
                if len(entries) != 1 or json.loads(entries[0]["hold"]) != expected_hold:
                    raise AssertionError("physical reservation disappeared or changed after dispatch")
                actual = entries[0]
                if allow_unsettled and actual["rev"] is None and actual["settlement"] is None:
                    event.update(outcome="reserved", outstandingHold=expected_hold)
                    continue
                if (actual["rev"] is None or actual["rev"] <= row["rev"] or not actual["settlement"]
                        or json.loads(actual["settlement"]) != usage or json.loads(actual["amount"]) != expected_settlement):
                    raise AssertionError("physical provider usage disagrees with its individual settlement")
                event.update(outcome="settled", settledRevision=actual["rev"], settledUsage=usage,
                             settledAmount=json.loads(actual["amount"]))
        return observed
