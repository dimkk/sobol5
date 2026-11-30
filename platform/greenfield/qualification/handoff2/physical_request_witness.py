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
                               p.body_digest,p.work_order_id,p.turn_attempt,j.run AS run_id,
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
            self.observations.append({"phase": "installed-wire-reservation", "ordinal": ordinal,
                                      "bodySha256": digest, "committedReserves": [dict(row) for row in rows]})
            return handler(request, ordinal)
        return reply

    def verify(self, fixture, *, model_alias="inert", request_count=2, allow_unsettled=False, expected_model=None):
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
        registered = json.dumps(["opencode", selection], ensure_ascii=False, separators=(",", ":")).encode()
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
                        or not row["turn_attempt"] or not row["run_id"] or row["model"] != selection or row["model_id"] != model_id
                        or (row["input_rate"], row["output_rate"]) != (rates["inputMinorUnits"], rates["outputMinorUnits"])
                        or (row["max_input"], row["max_output"]) != (ceiling["maxInputTokens"], ceiling["maxOutputTokens"])
                        or json.loads(row["amount"]) != expected_hold or row["settlement"] is not None):
                    raise AssertionError("physical POST lacked an open, bounded, attributed wallet reserve")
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
