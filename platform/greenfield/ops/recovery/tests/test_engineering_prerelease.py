import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import engineering_prerelease as kit


class Draft(unittest.TestCase):
    def test_lagging_list_and_unpublished_tag_use_known_release_id(self):
        self.exercise(existing=False)

    def test_retry_reuses_draft_and_previously_acknowledged_asset(self):
        self.exercise(existing=True)

    def exercise(self, existing):
        tag="engineering-test"
        commit="d"*40
        endpoint=f"https://uploads.github.com/repos/{kit.REPO}/releases/43/assets"
        release={"id":43,"tag_name":tag,"target_commitish":commit,"assets":[],"draft":True,
                 "prerelease":True,"body":"public engineering note","html_url":"synthetic",
                 "upload_url":endpoint+"{?name,label}"}
        plan={"tag":tag,"target":commit,"assets":{n:{"bytes":4,"sha256":"d"*64} for n in kit.ASSETS}}
        def asset(n):
            return {"name":n,"state":"uploaded","size":4,"digest":"sha256:"+"d"*64}
        if existing:
            release["assets"].append(asset(kit.BUNDLE))
        created=[]
        def request(path,body=None,**opts):
            if path.startswith("git/ref/") or path=="releases/latest":
                return None
            if path.startswith("releases?"):
                return [release] if existing else []
            if path=="releases" and opts["method"]=="POST":
                created.append(True)
                return dict(release)
            self.assertEqual(path,"releases/43")
            if body:
                self.assertEqual(body,{"draft":False,"prerelease":True,"make_latest":"false"})
                release["draft"]=False
            return dict(release)
        uploaded=[]
        def upload(*args):
            self.assertEqual(args[:3],("api","--method","POST"))
            url=args[3]
            self.assertTrue(url.startswith(endpoint+"?name="))
            name=url.split("?name=")[1]
            self.assertEqual(args[-1],Path("/private")/name)
            uploaded.append(name)
            record=asset(name);release["assets"].append(record)
            return json.dumps(record).encode()
        with patch.object(kit,"api",side_effect=request),patch.object(kit,"gh",side_effect=upload):
            self.assertEqual(kit.publish(plan,"public engineering note",Path("/private")),"synthetic")
        self.assertEqual(created,[] if existing else [True])
        self.assertEqual(uploaded,list(kit.ASSETS[1:] if existing else kit.ASSETS))
