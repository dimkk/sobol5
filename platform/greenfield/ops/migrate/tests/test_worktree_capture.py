import contextlib
import hashlib
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
import worktree_capture as w


class Worktree(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src=self.root/"synthetic";self.src.mkdir()
        self.store=self.root/"private"
        self.git(self.src,"init","-q","-b","fixture")
        (self.src/"file").write_text("baseline")
        (self.src/"gone").write_text("remove after staging")
        self.git(self.src,"add",".")
        self.git(self.src,"commit","-qm","initial")
        (self.src/"file").write_text("base revision two")
        self.git(self.src,"add","file")
        self.git(self.src,"commit","-qm","second")
    def git(self,root,*args):
        return subprocess.check_output(["git","-C",root,"-c","user.name=Fixture","-c","user.email=f@example.invalid",
              "-c","core.hooksPath=/dev/null",*args],stderr=subprocess.DEVNULL,
              env={"PATH":os.defpath,"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":"/dev/null","GIT_OPTIONAL_LOCKS":"0"})
    def shape(self):
        return {str(f.relative_to(self.src)):(f.stat().st_ino,f.stat().st_mtime_ns,f.stat().st_ctime_ns,
                hashlib.sha256(f.read_bytes()).digest()) for f in self.src.rglob("*") if f.is_file()}
    def test_all_layers_restore_real_status_modes_in_new_worktree(self):
        (self.src/"file").write_text("staged")
        self.git(self.src,"add","file")
        (self.src/"file").write_text("working")
        (self.src/"file").chmod(0o700)
        (self.src/"gone").unlink()
        (self.src/"new").write_text("selected");(self.src/"new").chmod(0o700)
        (self.src/"excluded").write_text("UNSELECTED-SECRET")
        before=self.shape()
        snapshot=w.capture(self.src,self.store,["new"])
        self.assertEqual(self.shape(),before)
        self.assertEqual(snapshot,w.capture(self.src,self.store,["new"]))
        dest=self.root/"restored"
        w.restore(self.store,snapshot["snapshot"],dest)
        self.assertEqual(self.git(self.src,"rev-parse","HEAD"),self.git(dest,"rev-parse","HEAD"))
        self.assertEqual(self.git(self.src,"symbolic-ref","HEAD"),self.git(dest,"symbolic-ref","HEAD"))
        self.assertEqual(self.git(self.src,"ls-files","--stage"),self.git(dest,"ls-files","--stage"))
        a=self.git(self.src,"status","--porcelain","-z","--no-renames","--untracked-files=all")
        b=self.git(dest,"status","--porcelain","-z","--no-renames","--untracked-files=all")
        self.assertEqual(w.statuses(a,{"new"}),w.statuses(b,{"new"}))
        self.assertEqual((dest/"file").read_text(),"working")
        self.assertEqual(self.git(dest,"show",":file"),b"staged")
        self.assertEqual(self.git(dest,"show","HEAD:file"),b"base revision two")
        self.assertTrue((dest/"file").stat().st_mode&0o100 and (dest/"new").stat().st_mode&0o100)
        self.assertFalse((dest/"gone").exists() or (dest/"excluded").exists())
        self.assertEqual(self.shape(),before)
    def test_race_symlink_lfs_conflict_fail_without_publishing(self):
        with self.assertRaisesRegex(ValueError,"changed across"):
            w.capture(self.src,self.store,[],fault=lambda:(self.src/"file").write_text("concurrent change"))
        repo=self.store/"worktree-assets.git"
        self.assertEqual(w.command(repo,"for-each-ref"),b"")
        (self.src/"link").symlink_to(self.src/"file")
        with self.assertRaisesRegex(ValueError,"linked"):w.capture(self.src,self.store,["link"])
        (self.src/"link").unlink()
        (self.src/"file").write_text("version https://git-lfs.github.com/spec/v1\noid sha256:abc\n")
        with self.assertRaisesRegex(ValueError,"LFS"):
            w.capture(self.src,self.store,[])
        sample=b'100644 '+'a'.encode()*40+b' 2\tfile\0'
        with self.assertRaisesRegex(ValueError,"unmerged"):
            w.flat_entries(sample,index=True)
        with self.assertRaisesRegex(ValueError,"submodule"):
            w.flat_entries(b'160000 commit '+b'a'*40+b'\tmodule\0')

    def test_native_conflict_gitlink_extended_flags_and_locks(self):
        head=self.git(self.src,"rev-parse","HEAD").decode().strip()
        base=self.git(self.src,"rev-parse","HEAD:file").decode().strip()
        idx=f"0 {'0'*40}\tfile\n100644 {base} 1\tfile\n100644 {base} 2\tfile\n100644 {base} 3\tfile\n"
        subprocess.run(["git","-C",self.src,"update-index","--index-info"],input=idx.encode(),check=True)
        with self.assertRaisesRegex(ValueError,"unmerged"):
            w.capture(self.src,self.store,[])
        self.git(self.src,"reset","--hard","HEAD")
        self.git(self.src,"update-index","--add","--cacheinfo","160000",head,"module")
        with self.assertRaisesRegex(ValueError,"submodule"):
            w.capture(self.src,self.store,[])
        self.git(self.src,"reset","--hard","HEAD")
        (self.src/"intent").touch()
        self.git(self.src,"add","--intent-to-add","intent")
        with self.assertRaisesRegex(ValueError,"intent-to-add"):
            w.capture(self.src,self.store,[])
        self.git(self.src,"reset","--hard","HEAD")
        (self.src/".git/index.lock").touch()
        with self.assertRaisesRegex(ValueError,"lock"):
            w.capture(self.src,self.store,[])
        self.assertEqual(w.command(self.store/"worktree-assets.git","for-each-ref"),b"")

    def test_detached_head_restore_and_no_nested_source_write(self):
        self.git(self.src,"checkout","--detach","HEAD")
        before=self.shape()
        snapshot=w.capture(self.src,self.store,[])["snapshot"]
        with self.assertRaisesRegex(ValueError,"outside existing worktrees"):
            w.restore(self.store,snapshot,self.src/"nested")
        dest=self.root/"detached"
        w.restore(self.store,snapshot,dest)
        self.assertEqual(self.git(self.src,"rev-parse","HEAD"),self.git(dest,"rev-parse","HEAD"))
        with self.assertRaises(subprocess.CalledProcessError):
            self.git(dest,"symbolic-ref","HEAD")
        self.assertEqual(self.shape(),before)

    def test_transfer_only_pinned_closure_then_restore_staged_deletion_with_new_bytes(self):
        self.git(self.src,"rm","--cached","file")
        (self.src/"file").write_bytes(b"replacement selected explicitly\n")
        before=self.shape()
        snapshot=w.capture(self.src,self.store,["file"])["snapshot"]
        received=self.root/"received";received.mkdir(mode=0o700)
        source=self.store/"worktree-assets.git"
        target=received/source.name;target.mkdir(mode=0o700)
        w.command(target,"init","--quiet","--bare","--template=")
        pack=w.command(source,"pack-objects","--stdout","--revs",data=(snapshot+"\n").encode())
        w.command(target,"index-pack","--stdin",data=pack)
        w.command(target,"update-ref","refs/sobol/worktrees/"+snapshot,snapshot)
        shutil.rmtree(self.store)
        dest=self.root/"restored"
        w.restore(received,snapshot,dest)
        self.assertEqual(self.git(dest,"status","--porcelain","-z"),self.git(self.src,"status","--porcelain","-z"))
        self.assertEqual((dest/"file").read_bytes(),(self.src/"file").read_bytes())
        self.assertEqual(before,self.shape())
