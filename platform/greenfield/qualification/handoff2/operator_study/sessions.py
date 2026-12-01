"""Local invitation, timing and visual-review collection for actual independent people."""
import argparse
import hashlib
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import time
from urllib.parse import quote, unquote, urlsplit

from packet import HERE, check, digest, member, official, read, write

SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS invitations (person TEXT PRIMARY KEY, role TEXT NOT NULL, code TEXT UNIQUE, session TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS tasks (person TEXT, task TEXT, started INTEGER NOT NULL, boot TEXT NOT NULL, answer TEXT, elapsed INTEGER, PRIMARY KEY(person,task));
CREATE TABLE IF NOT EXISTS viewed (person TEXT, label TEXT, PRIMARY KEY(person,label));
CREATE TABLE IF NOT EXISTS judgments (person TEXT, code TEXT, outcome TEXT, notes TEXT, PRIMARY KEY(person,code));
"""


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def db(work):
    con=sqlite3.connect(work/"recordings.sqlite",timeout=10)
    con.row_factory=sqlite3.Row
    con.executescript(SCHEMA)
    anchor=sha("".join(digest(work/n) for n in ("identity.json","dossier.json","oracle.json","pages.json","shots.json")))
    con.execute("INSERT OR IGNORE INTO metadata VALUES('packet',?)",(anchor,))
    check(con.execute("SELECT value FROM metadata WHERE key='packet'").fetchone()[0]==anchor,"Packet changed after enrollment")
    con.commit()
    return con


def register(work, person, role):
    check(person.strip() and len(person)<=100,"Use one distinct, non-identifying participant code")
    token=secrets.token_urlsafe(24)
    with db(work) as con:
        con.execute("INSERT INTO invitations(person,role,code) VALUES(?,?,?)",(person,role,sha(token)))
    print(token)


def baseline(work, draft, approval):
    proof=read(approval); anchor=digest(draft)
    check(proof.get("decision")=="approved" and proof.get("independent") is True and proof.get("reviewer")
          and proof.get("sha256")==anchor,"Missing independent approval for the supplied reference bytes")
    check(draft.read_bytes()[:8]==b"\x89PNG\r\n\x1a\n","The visible reference must be the approved PNG")
    import shutil
    if (work/"baseline.json").exists(): raise ValueError("Reference already recorded")
    shutil.copyfile(draft,work/"baseline.png");write(work/"baseline.json",{"sha256":anchor,"reviewer":proof["reviewer"],"decision":"approved"})


def export(work):
    with db(work) as con:
        people=con.execute("SELECT * FROM invitations WHERE session IS NOT NULL ORDER BY person").fetchall()
        entries=[]; decisions=[]
        for person in people:
            name=person["person"]
            if person["role"]=="participant":
                answers={r["task"]:{"answer":json.loads(r["answer"]),"elapsedMs":r["elapsed"]/1_000_000}
                         for r in con.execute("SELECT * FROM tasks WHERE person=? AND answer IS NOT NULL",(name,))}
                check(set(answers)==set(official.TASKS),"Incomplete participant: "+name)
                entries.append({"participant":name,"independent":True,"tasks":answers})
            else:
                result={}
                for row in con.execute("SELECT * FROM judgments WHERE person=?",(name,)):
                    code=row["code"]; bundle=read(work/"dossier.json")
                    result[code]={"outcome":row["outcome"],"observations":row["notes"],
                                  "examined":{k:bundle["screenshots"][k]["sha256"] for k in official.VISUALS[code]}}
                    if code=="VIS-01": result[code]["baselineSha256"]=digest(work/"baseline.png")
                check(set(result)==set(official.VISUALS),"Incomplete independent visual review")
                decisions.append({"dossierSha256":digest(work/"dossier.json"),"reviewer":name,"independent":True,"visuals":result})
        check(len(decisions)==1,"A complete independent visual review is required")
        write(work/"judgments.json",decisions[0])
        write(work/"observations.json",{"fixtureSha256":digest(work/"oracle.json"),"sessions":entries})


def serve(work,port,office):
    target=urlsplit(office)
    check(target.scheme in {"http","https"} and target.hostname in {"127.0.0.1","localhost","::1"} and not
          (target.username or target.password or target.query or target.fragment or target.path.strip("/")),"Use a loopback installed Office origin")
    prepared=(work/"pages.json").is_file() and (work/"oracle.json").is_file() and (work/"shots.json").is_file()
    pages=read(work/"pages.json") if prepared else {}
    shots=read(work/"shots.json") if prepared else {}
    bundle=read(work/"dossier.json") if prepared else {}
    registry=read(HERE.parent/"TEST_CASE_REGISTRY.json")["testCases"]
    rubrics={row["id"]:row["assertion"] for row in registry if row["id"] in official.VISUALS}
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_): pass
        def respond(self,body,kind="application/json",status=200,cookie=None):
            data=body if isinstance(body,bytes) else json.dumps(body,ensure_ascii=False).encode()
            self.send_response(status);self.send_header("Content-Type",kind);self.send_header("Content-Length",str(len(data)))
            self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Referrer-Policy","no-referrer")
            if cookie: self.send_header("Set-Cookie","study="+cookie+"; HttpOnly; SameSite=Strict; Path=/")
            self.end_headers();self.wfile.write(data)
        def identity(self,con):
            jar=SimpleCookie();jar.load(self.headers.get("Cookie",""))
            sid=jar.get("study");row=con.execute("SELECT person,role FROM invitations WHERE session=?",(sha(sid.value) if sid else "",)).fetchone()
            check(row is not None,"Use the invitation provided by the coordinator")
            return row["person"],row["role"]
        def do_GET(self):
            try:
                if self.path in {"/","/study.js"}:
                    f=HERE/("study.html" if self.path=="/" else "study.js")
                    return self.respond(f.read_bytes(),"text/html; charset=utf-8" if self.path=="/" else "text/javascript; charset=utf-8")
                if not prepared and self.path=="/session":
                    return self.respond({"role":"preview","tasks":list(official.TASKS.values()),"visuals":rubrics})
                check(prepared,"The candidate study has no bound source dossier")
                with db(work) as con:
                    person,role=self.identity(con)
                    if self.path=="/session":
                        if role=="participant":
                            done=[r[0] for r in con.execute("SELECT task FROM tasks WHERE person=? AND answer IS NOT NULL",(person,))]
                            task=next((k for k in official.TASKS if k not in done),None)
                            return self.respond({"role":role,"done":len(done),"task":task})
                        done={r[0] for r in con.execute("SELECT code FROM judgments WHERE person=?",(person,))}
                        code=next((k for k in official.VISUALS if k not in done),None)
                        labels=list(official.VISUALS.get(code,()))
                        if code=="VIS-01": labels.append("approved-baseline")
                        return self.respond({"role":role,"code":code,"labels":labels,"done":len(done),
                            "requirement":rubrics.get(code),"urls":[office.rstrip("/")+p for p in pages["visualRoutes"].get(code,[])]})
                    if self.path.startswith("/shot/") and role=="reviewer":
                        k=unquote(self.path.removeprefix("/shot/"))
                        if k=="approved-baseline":
                            file=member(work,"baseline.png");expected=read(work/"baseline.json")["sha256"]
                        else:
                            file=member(work,shots[k]);expected=bundle["screenshots"][k]["sha256"]
                        check(digest(file)==expected,"Image changed")
                        con.execute("INSERT OR IGNORE INTO viewed VALUES (?,?)",(person,k))
                        return self.respond(file.read_bytes(),"image/png")
                    self.respond({"error":"Unknown endpoint"},status=404)
            except (ValueError, KeyError, OSError, sqlite3.Error) as exc: self.respond({"error":str(exc)},status=400)
        def do_POST(self):
            try:
                check(prepared,"The coordinator must bind all source pointers before enrollment")
                check(self.path=="/action" and self.headers.get("Origin")=="http://"+self.headers["Host"]
                      and self.headers["Host"] in {"127.0.0.1:"+str(port),"localhost:"+str(port)},"Wrong request origin")
                size=int(self.headers.get("Content-Length","0"));check(0<size<=65536,"Invalid form size")
                args=json.loads(self.rfile.read(size));act=args["action"]
                with db(work) as con:
                    con.execute("BEGIN IMMEDIATE")
                    if act=="join":
                        check(args.get("independent") is True,"Independent participation must be confirmed")
                        token=secrets.token_urlsafe(32)
                        upd=con.execute("UPDATE invitations SET code=NULL, session=? WHERE code=? AND session IS NULL",
                                        (sha(token),sha(args["code"])))
                        check(upd.rowcount==1,"Unknown or consumed invitation")
                        con.commit();return self.respond({"ok":True},cookie=token)
                    person,role=self.identity(con)
                    if role=="participant":
                        known=[r[0] for r in con.execute("SELECT task FROM tasks WHERE person=? AND answer IS NOT NULL",(person,))]
                        k=next((k for k in official.TASKS if k not in known),None)
                        check(k is not None and args.get("task")==k,"Task is not the next unrecorded task")
                        if act=="start":
                            con.execute("INSERT OR IGNORE INTO tasks(person,task,started,boot) VALUES(?,?,?,?)",(person,k,time.monotonic_ns(),boot))
                            return self.respond(dict(pages[k],office=office.rstrip("/")+pages[k]["path"]))
                        check(act=="answer" and isinstance(args.get("answer"),list),"Enter answers as a JSON list")
                        row=con.execute("SELECT started,boot FROM tasks WHERE person=? AND task=?",(person,k)).fetchone()
                        check(row and row["boot"]==boot,"The task timer was not started on this host")
                        elapsed=time.monotonic_ns()-row["started"];check(elapsed>0,"Invalid measured interval")
                        con.execute("UPDATE tasks SET elapsed=?, answer=? WHERE person=? AND task=? AND answer IS NULL",
                                    (elapsed,json.dumps(args["answer"],ensure_ascii=False),person,k))
                    else:
                        code=args.get("criterion");check(act=="judge" and code in official.VISUALS,"Unknown visual criterion")
                        needed=set(official.VISUALS[code]) | ({"approved-baseline"} if code=="VIS-01" else set())
                        seen={r[0] for r in con.execute("SELECT label FROM viewed WHERE person=?",(person,))}
                        check(needed<=seen and args.get("examined") is True,"Inspect each pinned image and confirm personal review")
                        check(args["outcome"] in {"accepted","rejected"} and args["notes"].strip(),"Record an actual decision and observations")
                        con.execute("INSERT INTO judgments VALUES(?,?,?,?)",(person,code,args["outcome"],args["notes"].strip()))
                    con.commit(); return self.respond({"ok":True})
            except (ValueError,KeyError,AttributeError,TypeError,OSError,sqlite3.Error) as exc: self.respond({"error":str(exc)},status=400)
    with ThreadingHTTPServer(("127.0.0.1",port),Handler) as server:
        print(f"http://127.0.0.1:{port}/",flush=True);server.serve_forever()


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--work",type=Path,required=True)
    s=p.add_subparsers(dest="command",required=True)
    a=s.add_parser("invite");a.add_argument("role",choices=("participant","reviewer"));a.add_argument("person")
    a=s.add_parser("baseline");a.add_argument("png",type=Path);a.add_argument("approval",type=Path)
    a=s.add_parser("serve");a.add_argument("--port",type=int,default=8790);a.add_argument("--office-origin",required=True)
    args=p.parse_args();work=args.work.resolve()
    if args.command=="invite":register(work,args.person,args.role)
    elif args.command=="baseline":baseline(work,args.png,args.approval)
    else:serve(work,args.port,args.office_origin)
