"""Compare wire bytes to the native writer's committed per-request wallet journal."""
import contextlib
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
                if db.execute("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_physical'").fetchone():
                    rows = db.execute("""
                        SELECT p.attempt,p.logical_id,p.session_id,p.model,p.endpoint,p.generation,
                               h.branch,h.rev,h.amount,c.settlement
                        FROM sobol_control_native_physical p
                        JOIN sobol_control_native_orders j ON j.attempt=p.turn_attempt
                        JOIN sobol_control_charges c ON c.attempt=p.attempt
                        JOIN sobol_control_charge_evidence h ON h.attempt=p.attempt AND h.action='reserve'
                          AND h.work=j.order_key AND h.account=c.account AND h.branch=c.branch
                        WHERE j.order_id=? AND p.body_digest=? AND p.session_id=j.native_session
                          AND p.model=j.model AND p.generation=(
                            SELECT generation+1 FROM sobol_control_activations WHERE id=j.activation)
                        """, (self.work_order, digest)).fetchall()
            self.observations.append({"phase": "installed-wire-reservation", "ordinal": ordinal,
                                      "bodySha256": digest, "committedReserves": [dict(row) for row in rows]})
            return handler(request, ordinal)
        return reply

    def verify(self, fixture):
        observed = [entry for entry in self.observations if entry["phase"] == "installed-wire-reservation"]
        if len(observed) != 2 or any(len(entry["committedReserves"]) != 1 for entry in observed):
            raise AssertionError("two native POSTs each require one committed reserve for their exact wire bytes")
        reservations = [entry["committedReserves"][0] for entry in observed]
        if len({row["attempt"] for row in reservations}) != len(reservations):
            raise AssertionError("two physical provider POSTs shared a wallet attempt")
        pricing = fixture["pricing"]
        ceiling = pricing["perAttemptReservation"]
        rates = pricing["ratesPerToken"]["inert"]
        expected_hold = {"money": {"currency": pricing["currency"],
                                  "minorUnits": ceiling["maxInputTokens"] * rates["inputMinorUnits"]
                                  + ceiling["maxOutputTokens"] * rates["outputMinorUnits"]},
                         "tokens": ceiling["maxInputTokens"] + ceiling["maxOutputTokens"], "wallTimeMs": None}
        expected_usage = fixture["provider"]["defaultUsage"]
        usage = [expected_usage["inputTokens"], expected_usage["outputTokens"]]
        with self.reader() as db:
            for event, row in zip(observed, reservations):
                if (not all(row[key] for key in ("logical_id", "session_id", "model", "endpoint", "generation"))
                        or json.loads(row["amount"]) != expected_hold or row["settlement"] is not None):
                    raise AssertionError("physical POST lacked an open, bounded, attributed wallet reserve")
                entries = db.execute("""
                    SELECT h.rev,c.settlement FROM sobol_control_charge_evidence h
                    JOIN sobol_control_charges c ON c.attempt=h.attempt AND c.branch=h.branch
                    WHERE h.attempt=? AND h.action='settle' AND h.branch=? AND h.rev>?
                    """, (row["attempt"], row["branch"], row["rev"])).fetchall()
                if len(entries) != 1 or json.loads(entries[0]["settlement"]) != usage:
                    raise AssertionError("physical provider usage disagrees with its individual settlement")
                event["settledRevision"] = entries[0]["rev"]
                event["settledUsage"] = usage
