#!/usr/bin/env python3
"""Read-only local Git discovery for a single approved, quiescent source root."""
import argparse
from collections import Counter, defaultdict
import hmac
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata


class Gap(Exception):
    """Reason code safe for an inventory report."""


class Scan:
    def __init__(self, root, scratch, entries, size, seconds, identity_key):
        self.root = root
        self.scratch = scratch
        self.remaining = entries
        self.bytes_left = size
        self.deadline = time.monotonic() + seconds
        self.identity_key = identity_key
        self.gaps = Counter()
        self.git = shutil.which("git")
        if not self.git:
            raise Gap("git_unavailable")
        self.env = {
            "PATH": os.defpath, "HOME": str(scratch), "XDG_CONFIG_HOME": str(scratch),
            "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1", "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "",
        }

    def check(self):
        if self.remaining < 0:
            raise Gap("directory_entry_limit")
        if self.bytes_left < 0:
            raise Gap("metadata_or_output_byte_limit")
        if time.monotonic() >= self.deadline:
            raise Gap("time_limit")

    def children(self, directory):
        result = []
        with os.scandir(directory) as entries:
            for entry in entries:
                self.remaining -= 1
                self.check()
                result.append(Path(entry.path))
        return sorted(result, key=os.fsencode)

    def file(self, path, max_size=None):
        # Scan only regular files. This also avoids device/FIFO hangs.
        if not stat.S_ISREG(path.lstat().st_mode):
            raise Gap("nonregular_metadata")
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            limit = min(self.bytes_left, max_size) if max_size is not None else self.bytes_left
            if os.fstat(f.fileno()).st_size > limit:
                raise Gap("metadata_or_output_byte_limit")
            data = f.read(limit + 1)
        self.bytes_left -= len(data)
        self.check()
        if len(data) > limit:
            raise Gap("metadata_or_output_byte_limit")
        return data

    def contained(self, path):
        # The supplied root is the only trust boundary, even for an absolute gitfile target.
        lexical = Path(os.path.abspath(path))
        if not lexical.is_relative_to(self.root):
            raise Gap("outside_root")
        current = self.root
        for part in lexical.relative_to(self.root).parts:
            current = current / part
            if current.is_symlink():
                raise Gap("symlink_metadata")
        return lexical

    def run(self, args, env=None):
        self.check()
        cmd = [self.git, "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false", *args]
        proc = subprocess.Popen(cmd, env=self.env | (env or {}), cwd=self.scratch,
                                stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                stdout=subprocess.PIPE, start_new_session=True)
        data = bytearray()
        try:
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout, selectors.EVENT_READ)
                sel.register(proc.stderr, selectors.EVENT_READ)
                while sel.get_map():
                    self.check()
                    ready = sel.select(max(0, self.deadline - time.monotonic()))
                    if not ready:
                        raise Gap("time_limit")
                    for key, _mask in ready:
                        block = os.read(key.fd, min(65536, self.bytes_left + 1))
                        if not block:
                            sel.unregister(key.fileobj)
                            continue
                        self.bytes_left -= len(block)
                        self.check()
                        if key.fileobj is proc.stdout:
                            data.extend(block)
                        else:
                            self.gaps["git_reported_diagnostic"] = 1
            if proc.wait(timeout=max(0, self.deadline - time.monotonic())):
                raise Gap("git_query_failed")
            return bytes(data)
        except subprocess.TimeoutExpired:
            raise Gap("time_limit")
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            proc.stdout.close()
            proc.stderr.close()

    def copy(self, src, dst):
        if not os.path.lexists(src):
            return
        mode = src.lstat().st_mode
        if stat.S_ISREG(mode):
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(self.file(src))
        elif stat.S_ISDIR(mode):
            dst.mkdir(parents=True, exist_ok=True)
            for member in self.children(src):
                self.copy(member, dst / member.name)
        else:
            raise Gap("nonregular_metadata")

    def object_directory(self, common):
        # Git can read packs directly without copying large object contents. Reject links,
        # alternates and promisor packs before giving Git this read-only object directory.
        objects = self.contained(common / "objects")
        self.contained(objects / "info")
        for name in ("alternates", "http-alternates"):
            if os.path.lexists(objects / "info" / name):
                raise Gap("alternate_object_store")
        pending = [objects]
        while pending:
            for child in self.children(pending.pop()):
                mode = child.lstat().st_mode
                if stat.S_ISDIR(mode):
                    pending.append(child)
                elif not stat.S_ISREG(mode):
                    raise Gap("nonregular_object_store")
                elif child.suffix == ".promisor":
                    raise Gap("partial_clone")
        return objects

    def discover(self):
        repos = defaultdict(list)
        attributes = set()
        todo = [self.root]
        links = 0
        while todo:
            directory = todo.pop()
            try:
                members = self.children(directory)
                marker = directory / ".git"
                if marker in members:
                    try:
                        mode = marker.lstat().st_mode
                        if stat.S_ISDIR(mode):
                            gitdir = marker
                        else:
                            value = self.file(marker, 8192).rstrip(b"\r\n")
                            if not value.startswith(b"gitdir: "):
                                raise Gap("invalid_gitfile")
                            gitdir = self.contained(directory / os.fsdecode(value[8:]))
                        common = gitdir
                        if os.path.lexists(gitdir / "commondir"):
                            path = os.fsdecode(self.file(gitdir / "commondir", 8192).rstrip(b"\r\n"))
                            common = self.contained(gitdir / path)
                        if not stat.S_ISREG(self.contained(common / "HEAD").lstat().st_mode):
                            raise Gap("missing_git_directory")
                        repos[common].append((directory, gitdir))
                    except (Gap, OSError) as exc:
                        self.gaps[exc.args[0] if isinstance(exc, Gap) else "unreadable_gitfile"] += 1
                    members.remove(marker)
                elif all(directory / name in members for name in ("HEAD", "objects")) and (
                    directory / "refs" in members or directory / "reftable" in members
                ):
                    repos[directory].append((None, directory))
                    continue
                for child in reversed(members):
                    if child.is_symlink():
                        links += 1
                    elif child.is_dir():
                        todo.append(child)
                    elif child.name == ".gitattributes":
                        try:
                            if b"filter=lfs" in self.file(child, 1 << 20):
                                attributes.add(child.parent)
                        except (Gap, OSError):
                            self.gaps["attribute_file_unreadable_or_large"] += 1
            except OSError:
                self.gaps["directory_unreadable"] += 1
            except Gap as exc:
                self.gaps[str(exc)] += 1
                break
        return repos, attributes, links

    def view(self, common, gitdir, worktree, tmp, flags):
        # Read config as data without includes. Never load source config, hooks or filters in
        # a repository invocation. Worktree indices are copied, so no status refresh touches source.
        tmp.mkdir()
        config = {"core.repositoryformatversion": "0", "core.bare": str(worktree is None).lower()}
        for at in (common / "config", gitdir / "config.worktree"):
            if not os.path.lexists(at):
                continue
            self.contained(at)
            if not stat.S_ISREG(at.lstat().st_mode) or at.stat().st_size > 2 << 20:
                raise Gap("invalid_or_large_config")
            # Do not retrieve values of remotes, credentials, filters or other
            # owner settings. Git emits names only; request values only for
            # the six technical format/status keys interpreted below.
            prefix = ["config", "--no-includes", "--file", str(at), "-z"]
            keys = self.run([*prefix, "--name-only", "--list"]).split(b"\0")
            allowed = {b"core.filemode", b"core.ignorecase", b"core.symlinks", b"extensions.objectformat",
                       b"extensions.refstorage", b"core.repositoryformatversion"}
            values = []
            for key in dict.fromkeys(keys):
                if key in allowed:
                    entries = self.run([*prefix, "--get-all", key.decode()]).split(b"\0")[:-1]
                    values.extend((key, value) for value in entries)
                else:
                    values.append((key, b""))
            for key, value in values:
                if key in (b"core.filemode", b"core.ignorecase", b"core.symlinks"):
                    if value.lower() in (b"true", b"false"):
                        config[key.decode()] = value.decode().lower()
                    else:
                        flags.add("unsupported_core_setting")
                elif key in (b"extensions.objectformat", b"extensions.refstorage"):
                    if value not in (b"sha1", b"sha256", b"files", b"reftable"):
                        raise Gap("unknown_repository_format")
                    config[key.decode()] = value.decode()
                    config["core.repositoryformatversion"] = "1"
                elif key == b"core.repositoryformatversion" and value not in (b"0", b"1"):
                    raise Gap("unknown_repository_format")
                elif key.startswith((b"include.", b"includeif.", b"filter.")) or key in (
                    b"core.excludesfile", b"core.sparsecheckout", b"core.attributesfile", b"core.autocrlf",
                    b"core.eol", b"core.ignorestat", b"core.worktree",
                ):
                    flags.add("status_config_omitted")
                elif key.startswith(b"extensions.") and key not in (b"extensions.worktreeconfig", b"extensions.preciousobjects"):
                    raise Gap("unsupported_repository_extension")
        for key, value in config.items():
            self.run(["config", "--file", str(tmp / "config"), key, value])
        (tmp / "objects").mkdir()
        (tmp / "refs").mkdir()
        for name in ("refs", "packed-refs", "reftable", "shallow", "info/exclude", "info/attributes"):
            self.copy(self.contained(common / name), tmp / name)
        if gitdir != common:
            if (tmp / "reftable").exists():
                raise Gap("linked_reftable_unobserved")
            for name in ("refs/bisect", "refs/worktree", "refs/rewritten"):
                dest = tmp / name
                if dest.exists():
                    shutil.rmtree(dest)
                self.copy(self.contained(gitdir / name), dest)
        for name in ("HEAD", "index"):
            self.copy(self.contained(gitdir / name), tmp / name)
        for member in self.children(gitdir):
            if member.name.startswith("sharedindex."):
                self.copy(member, tmp / member.name)
        if (tmp / "shallow").exists():
            flags.add("shallow_history")
        return {"GIT_DIR": str(tmp), **({"GIT_WORK_TREE": str(worktree)} if worktree else {})}

    def repository(self, common, checkouts, attributes, serial, scan_incomplete):
        gaps = set()
        rows = []
        observed_refs = []
        objects = None
        try:
            objects = self.object_directory(common)
        except (Gap, OSError) as exc:
            gaps.add(str(exc) if isinstance(exc, Gap) else "object_store_unreadable")
        # Detect registrations whose checkout lies outside the root, has vanished or was skipped.
        registrations = common / "worktrees"
        try:
            registered = self.children(self.contained(registrations)) if registrations.exists() else []
            for entry in registered:
                backlink = self.contained(entry / "gitdir")
                raw = self.file(backlink, 8192).rstrip(b"\r\n")
                if not os.path.isabs(raw):
                    gaps.add("relative_worktree_backlink")
                    continue
                checkout = self.contained(Path(os.fsdecode(raw))).parent
                if (checkout, entry) not in checkouts:
                    gaps.add("registered_worktree_unobserved")
        except (Gap, OSError) as exc:
            gaps.add(str(exc) if isinstance(exc, Gap) else "worktree_registration_unreadable")

        for i, (worktree, gitdir) in enumerate(sorted(checkouts, key=lambda pair: os.fsencode(pair[1]))):
            state = {"id": i + 1, "kind": "bare" if worktree is None else "worktree",
                     "changes": None, "head": None, "refs_observed": False,
                     "lfs_attribute_marker": worktree in attributes,
                     "gitmodules_marker": bool(worktree and os.path.lexists(worktree / ".gitmodules")),
                     "index_gitlinks": None}
            rows.append(state)
            if objects is None:
                continue
            try:
                tmp = self.scratch / f"view-{serial}-{i}"
                env = self.view(common, gitdir, worktree, tmp, gaps) | {"GIT_OBJECT_DIRECTORY": str(objects)}
                def git(*args):
                    return self.run(list(args), env)
                raw = git("for-each-ref", "--format=%(refname)%00%(objectname)%00%(symref)")
                refs = [line.split(b"\0") for line in raw.splitlines()]
                remote_oids = {oid for name, oid, symref in refs if name.startswith(b"refs/remotes/") and not symref}
                state["refs_observed"] = True
                def cached_publication(oid):
                    if oid in remote_oids:
                        return "seen_at_cached_remote_tip"
                    elif not remote_oids:
                        return "no_cached_remote"
                    elif "shallow_history" in gaps:
                        return "cached_ancestry_incomplete"
                    else:
                        try:
                            missing = git("rev-list", "--max-count=1", oid.decode("ascii"), "--not", "--remotes")
                            return "commits_absent_from_cache" if missing else "reachable_from_cached_remote"
                        except (OSError, Gap):
                            gaps.add("cached_ancestry_incomplete")
                            return "cached_ancestry_incomplete"
                for name, oid, _sym in refs:
                    parts = name.split(b"/", 2)
                    kind = {b"heads": "branch", b"tags": "tag", b"remotes": "remote_tracking"}.get(parts[1], "other")
                    publication = cached_publication(oid) if kind == "branch" else "not_applicable"
                    observed_refs.append((name, oid, kind, publication, i + 1))
                head = self.file(tmp / "HEAD", 8192).strip()
                if head.startswith(b"ref: "):
                    state["head"] = "branch" if any(ref[0] == head[5:] for ref in refs) else "unborn_or_missing"
                else:
                    state["head"] = "detached"
                    state["detached_oid"] = git("rev-parse", "--verify", "HEAD^{commit}").strip()
                    state["detached_publication"] = cached_publication(state["detached_oid"])
                if worktree and scan_incomplete:
                    gaps.add("worktree_traversal_incomplete")
                elif worktree:
                    data = git("-c", "core.untrackedCache=false", "status", "--porcelain=v1", "-z",
                               "--no-renames", "--untracked-files=all", "--ignore-submodules=all")
                    statuses = [entry[:2] for entry in data.split(b"\0") if entry]
                    # Working-tree status ignores submodule execution/config. The index-to-HEAD
                    # comparison is independent and includes newly staged/deleted gitlinks.
                    staged = git("diff", "--cached", "--name-only", "-z", "--no-ext-diff", "--no-textconv",
                                 "--no-renames", "--ignore-submodules=none")
                    state["changes"] = {
                        "staged": sum(bool(path) for path in staged.split(b"\0")),
                        "unstaged": sum(code[1:] not in (b" ", b"?") for code in statuses),
                        "untracked": statuses.count(b"??"),
                    }
                    entries = git("ls-files", "--stage", "-z").split(b"\0")
                    state["index_gitlinks"] = sum(entry.startswith(b"160000 ") for entry in entries)
            except (OSError, Gap) as exc:
                gaps.add(str(exc) if isinstance(exc, Gap) else "metadata_unreadable")
        # Names and commit IDs are private; stable ordinals within this snapshot preserve equality.
        # Worktree-private refs of the same name may point to different objects.
        names = sorted({name for name, *_ in observed_refs})
        ids = {name: idx + 1 for idx, name in enumerate(names)}
        all_oids = {ref[1] for ref in observed_refs} | {r["detached_oid"] for r in rows if "detached_oid" in r}
        oids = {oid: idx + 1 for idx, oid in enumerate(sorted(all_oids))}
        if self.identity_key:
            # Domain separators preserve the distinction between a source locator, a ref and
            # a version. These source tokens are intentionally separate from target identities.
            def token(kind, value):
                return hmac.digest(self.identity_key, kind + b"\0" + value, "sha256").hex()
            locator = os.fsencode(common.relative_to(self.root))
            ids = {name: token(b"ref", locator + b"\0" + name) for name in names}
            oids = {oid: token(b"object", oid) for oid in all_oids}
        for row in rows:
            if "detached_oid" in row:
                row["detached_object"] = oids[row.pop("detached_oid")]

        refs = defaultdict(list)
        for name, oid, kind, publication, worktree_id in observed_refs:
            refs[(ids[name], oids[oid], kind, publication)].append(worktree_id)
        collisions = defaultdict(list)
        for name in names:
            collisions[unicodedata.normalize("NFC", os.fsdecode(name)).casefold()].append(ids[name])
        return {
            "id": token(b"repository", locator) if self.identity_key else serial, "worktrees": rows,
            "refs": [{"id": k[0], "object": k[1], "kind": k[2], "publication": k[3], "views": v}
                     for k, v in sorted(refs.items())],
            "name_collision_groups": sorted(group for group in collisions.values() if len(group) > 1),
            "lfs_storage_marker": os.path.lexists(common / "lfs"),
            "reflog_storage_marker": os.path.lexists(common / "logs"),
            "gaps": sorted(gaps),
        }


def inspect(root, entries=200_000, size=64 << 20, seconds=120, identity_key=None):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise Gap("invalid_root")
    if identity_key is not None and len(identity_key) != 32:
        raise Gap("invalid_identity_key")
    if entries < 1 or size < 1 or seconds <= 0:
        raise Gap("invalid_limits")
    # Git's temporary indices and config belong outside the entire source root.
    base = next((p for p in [Path(tempfile.gettempdir()).resolve(), Path("/dev/shm").resolve()]
                 if p.is_dir() and not p.is_relative_to(root)), None)
    if base is None:
        raise Gap("no_scratch_outside_root")
    with tempfile.TemporaryDirectory(prefix="sobol-git-view-", dir=base) as scratch:
        scan = Scan(root, Path(scratch), entries, size, seconds, identity_key)
        repositories, attributes, symlinks = scan.discover()
        homes = {worktree for views in repositories.values() for worktree, gitdir in views if worktree}
        owners = set()
        for path in attributes:
            for candidate in (path, *path.parents):
                if candidate in homes:
                    owners.add(candidate)
                    break
        scan_incomplete = bool(scan.gaps)
        rows = [scan.repository(common, repositories[common], owners, i + 1, scan_incomplete)
                for i, common in enumerate(sorted(repositories, key=os.fsencode))]
        return {"schema": "sobol.e1.local-git-discovery/v1", "scope": "local_snapshot",
                "identity": "keyed_source_tokens" if identity_key else "snapshot_ordinals",
                "coverage": "partial" if scan.gaps or any(r["gaps"] for r in rows) else "observed_within_scope",
                "live_remote_state": "not_observed", "source_objects_imported": 0,
                "symlinks_skipped": symlinks, "gaps": dict(sorted(scan.gaps.items())), "repositories": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", help="one approved local discovery root")
    parser.add_argument("--max-entries", type=int, default=200_000)
    parser.add_argument("--max-bytes", type=int, default=64 << 20)
    parser.add_argument("--max-seconds", type=int, default=120)
    parser.add_argument("--identity-key-fd", type=int, help="optional descriptor with a 32-byte private comparison key")
    args = parser.parse_args()
    try:
        key = None
        if args.identity_key_fd is not None:
            with os.fdopen(os.dup(args.identity_key_fd), "rb") as source:
                key = source.read(33)
        result = inspect(args.root, args.max_entries, args.max_bytes, args.max_seconds, key)
    except (Gap, OSError, RecursionError, ValueError) as exc:
        result = {"schema": "sobol.e1.local-git-discovery/v1", "coverage": "partial",
                  "gaps": {str(exc) if isinstance(exc, Gap) else "source_unreadable": 1}}
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0 if result["coverage"] == "observed_within_scope" else 2


if __name__ == "__main__":
    sys.exit(main())
