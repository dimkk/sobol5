"""Generate native-shaped synthetic message views and verify a private offline import."""
import argparse
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from uuid import UUID
import message_archive as m


def native_send(adapter,root):
    # The pinned sender writes through a filesystem fixture with no network client or runtime grant.
    class Missing(Exception):
        code="request_not_found"
    class Files:
        BrokerError=Missing
        REQUEST_DIRECTORY=root
        AUDIT_FILE=root/"journal"
        def request_path(self,identity): return root/(identity+".json")
        def load_request(self,identity):
            path=self.request_path(identity)
            if not path.exists(): raise Missing()
            return json.loads(path.read_bytes())
        def write_request(self,doc): self.request_path(doc["message_id"]).write_text(json.dumps(doc))
        def audit(self,*args,**kwargs): self.AUDIT_FILE.touch()
        def utc_now(self): return "2026-11-01T00:00:00+00:00"
        def validate_runtime_route(self,route,_field): return route
    root.mkdir()
    backend=Files()
    context={"installation_id":"synthetic-installation","principal_id":"archived.sender",
             "oauth_connection_id":"fixture-connection","expires_at":"2050-01-01T00:00:00+00:00",
             "client_digest":"3"*64,"binding_revision":1,"policy_revision":1,
             "message_recipients":{"archived.receiver":{"execution_authority":False,"projects":["orchard"],"target_route":"synthetic"}}}
    sent=adapter.apply(backend,"message_send",{"project":"orchard","recipient":"archived.receiver",
          "kind":"status","body":"The local measurement finished.","idempotency_key":"unique-synthetic",
          "ttl_seconds":300},"synthetic-opaque-ref",context)
    assert sent.pop("duplicate") is False and sent["message_id"]==sent["conversation_id"]
    visible=adapter.view(backend.load_request(sent["message_id"]))
    assert m.validate(visible)==sent and "external_message" not in visible
    return visible


def qualify(cli, *, upstream=None):
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp)
        repo=base/"source"
        stage=base/"stage"
        repo.mkdir()
        folder=repo/"visible"
        folder.mkdir()
        def git(*args):
            return subprocess.check_output(["git","-C",repo,*args],stderr=subprocess.DEVNULL).decode().strip()
        git("init","-q")
        git("config","user.name","Synthetic Archivist")
        git("config","user.email","archivist@fixture.invalid")
        key=base/"test_signer"
        subprocess.run(["ssh-keygen","-q","-t","ed25519","-f",key,"-N",""],check=True)
        trust=base/"signers"
        trust.write_text("fixture-archive "+key.with_suffix(".pub").read_text())
        git("config","gpg.format","ssh")
        git("config","user.signingKey",str(key))
        def commit(signed=False):
            git("add","visible")
            git("commit","-q","-S" if signed else "--no-gpg-sign","-m","Synthetic archival observation")
            return git("rev-parse","HEAD")
        dataset=str(UUID(int=31))
        doc={"schema_version":"sobol.message.v1","message_id":str(UUID(int=1)),"conversation_id":str(UUID(int=2)),
             "project":"orchard","installation_id":"desk-fixture","sender_principal_id":"sender.synthetic",
             "recipient_principal_id":"recipient.synthetic","kind":"question","body":"How many fixtures are ready?",
             "content_digest":"1"*64,"created_at":"2026-09-01T11:00:00+00:00","updated_at":"2026-09-01T11:00:00+00:00",
             "expires_at":"2026-09-01T11:15:00+00:00","status":"pending","result_summary":None,
             "execution_authority":False,"source_text_is_untrusted":True,"revision":1,
             "receipts":{"durable":"accepted","delivery":"durable_only","business":"pending","client_read":False,
                         "client_acknowledged":False}}
        adapter=None
        if upstream:
            assert m.sha(upstream.read_bytes())==m.VIEW_SOURCE_SHA256
            spec=importlib.util.spec_from_file_location("legacy_fixture_source",upstream)
            adapter=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(adapter)
            # An actual creation from the pinned sender has a self conversation. Leave a second
            # imported fixture's historical reference dangling in order to exercise partial captures.
            emitted=native_send(adapter,base/"old-broker-store")
            (folder/"emitted.json").write_bytes(m.canonical(emitted))
        artifact=folder/"message.json"
        def publish():
            row=doc
            if adapter:
                # Execute only the explicit pinned vendor module's pure reader, on this synthetic object.
                native_doc={**doc,"reply_revision":doc["revision"],"message_kind":doc["kind"],
                            "transport":{"status":doc["receipts"]["delivery"]},"client_read":doc["receipts"]["client_read"],
                            "client_acknowledged":doc["receipts"]["client_acknowledged"]}
                row=adapter.view(native_doc)
                assert row==doc
            artifact.write_bytes(m.canonical(row))
        publish()
        first=commit()
        doc["receipts"]["client_read"]=True
        publish()
        second=commit(True)
        doc.update(revision=3,result_summary="Two were checked.",status="completed",updated_at="2026-09-01T11:05:00+00:00")
        doc["receipts"]["business"]="completed"
        publish()
        third=commit(True)
        doc["sender_principal_id"]="replacement.synthetic"
        publish()
        # The conversation root arrives in a later capture under a name sorted after its reply.
        (folder/"z-conversation.json").write_bytes(m.canonical({**doc,"message_id":doc["conversation_id"],
            "revision":1,"status":"pending","result_summary":None,"receipts":{**doc["receipts"],"business":"pending"}}))
        last=commit()
        def run(tip,dest=stage):
            return m.run(repo,first,tip,"visible",dataset,dest,cli,trust,"fixture-archive")
        partial=run(second)
        assert partial["visibleObservations"]==(4 if adapter else 2) and partial["archiveSignatures"]=={"unsigned":1,"archive-signature-verified":1}
        result=run(last)
        assert result==run(last)
        assert result["archiveSignatures"]=={"unsigned":2,"archive-signature-verified":2}
        assert result["nativeMessages"]==(3 if adapter else 2) and result["visibleObservations"]==(9 if adapter else 5) and result["historyIssues"]=={
            "unresolved-conversation":3,"revision-gap":1,"conflicting-history":1}
        sql=sqlite3.connect(stage/"message-history.sqlite")
        try:
            assert sql.execute("SELECT count(*) FROM sobol_org_events").fetchone()[0]==(12 if adapter else 7)
            assert not sql.execute("SELECT name FROM sqlite_schema WHERE name IN ('sobol_bindings','sobol_delegation_grants','sobol_tool_reservations')").fetchall()
        finally: sql.close()
        store=m.Store(stage)
        view=m.native(cli,stage/"message-history.sqlite",{"op":"view","branch":"broker-archive"})
        notes=[]
        conversation_links=[]

        for node in view["entities"]:
            assert node["kind"]=="message" and node["key"].startswith("b.") and not any(k in node for k in ("model","text"))
            refs={r["kind"]:r["oid"] for r in node["refs"]}
            if "message-provenance" in refs:
                provenance=m.load(store.git("cat-file","blob",refs["message-provenance"]))
                notes.append(provenance)
                if any(link["rel"]=="observed-conversation" for link in node["links"]):
                    conversation_links.append(provenance["commit"])

                assert store.git("cat-file","blob",refs["source-message"])==m.git(repo,"show",provenance["commit"]+":"+provenance["path"])
                assert store.git("cat-file","blob",refs["source-commit"])==m.git(repo,"cat-file","commit",provenance["commit"])
                for oid,packed in provenance["treeProof"]:
                    assert store.git("cat-file","blob",packed)==m.git(repo,"cat-file","tree",oid)
        assert conversation_links==[last]
        assert len(notes)==result["visibleObservations"] and all(r["issuerSignature"]=="not-exposed-by-format" for r in notes)
        assert m.signed_commit(m.git(repo,"cat-file","commit",third),trust,"different-archive-principal")=="signature-present-unverified"
        # Exercise the cross-file normalization separately using real, retained source locators.
        sample=next(r for r in notes if r["path"]=="visible/message.json" and r["commit"]==first)
        original=m.load(store.git("cat-file","blob",sample["blob"]))
        def row(view,name):
            return view,{**sample,"path":name,"blob":store.blob(m.canonical(view))}
        for cut,conflicts in [
            ([row({**original,"revision":2},"a.json"),row(original,"z.json")],0),
            ([row({**original,"result_summary":"Different claim"},"a.json"),row(original,"z.json")],2),
        ]:
            projected,issues=m.facts(dataset,cut,store)
            assert issues["conflicting-history"]==conflicts
            assert sum(e["state"]=="legacy-conflict" for e in projected.values())==conflicts
        return {**result,"pinnedSourceReaderExercised":bool(adapter),"pinnedNativeMessageCreation":bool(adapter),"sameCutVersionsAndAmbiguityChecked":True,"sameCommitLinkResolvedWithoutBackdating":True,"rawCommitAndTreeProofsMatched":True,
                "resumedAndReplayedWithoutDuplicates":True,"foreignSignerDeclined":True}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli",type=Path)
    parser.add_argument("--pinned-reader",type=Path)
    args=parser.parse_args()
    print(json.dumps(qualify(args.cli,upstream=args.pinned_reader),sort_keys=True,indent=2))
