"""Resolve release identity and stage the candidate's existing native receiver fixture."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def source_file(repo,source,relative):
    return subprocess.check_output(['git','-C',repo,'show',source+':'+relative])


def source_args(parser):
    parser.add_argument('--repo',required=True,type=Path)
    parser.add_argument('--freeze',required=True,type=Path)
    for name in ('source','subject','manifest'):
        parser.add_argument('--'+name,required=True)


def open_freeze(args):
    repo=args.repo.resolve()
    require(bool(re.fullmatch('[a-f0-9]{40}',args.source)) and
            subprocess.check_output(['git','-C',repo,'rev-parse','HEAD'],text=True).strip()==args.source,
            'Source checkout differs from producer head')
    root=repo/'platform/greenfield'
    sys.path[:0]=[str(root/'ops/release'),str(root/'qualification/handoff2/independent')]
    from assess import H2_PROFILE, object_record, read_pinned, validate_h2_delivery
    dossier=args.freeze.resolve()/'dossier'
    subject=object_record(dossier/'subject.json',args.subject)
    manifest=object_record(dossier/'manifest.json',args.manifest)
    require(manifest['subject']==args.subject and subject['profile']==H2_PROFILE,'Subject or profile differs')
    inputs=subject['inputs'];objects=dossier/'objects'
    scope=object_record(objects/inputs['migrationScope'],inputs['migrationScope'])
    product=subprocess.check_output(['git','-C',repo,'rev-parse','HEAD:product'],text=True).strip()
    require(scope['source']==args.source and scope['productTree']==product,'Different delivered source or product')
    tar,worker=validate_h2_delivery(dossier,inputs)
    closure=json.loads(read_pinned(objects/inputs['runtimeClosure'],inputs['runtimeClosure'],32<<20))['closure']
    elf=inputs['openCodeExecutable']
    require(closure['files']['bin/node'][1] is True and closure['links']['bin/opencode'].startswith('../') and
            closure['files'][closure['links']['bin/opencode'][3:]]==[elf,True],'Unexpected installed executable')
    return {'source':args.source,'productTree':product,'subject':args.subject,'manifest':args.manifest,
            'runtime':tar['tarSha256'],'worker':worker['archiveSha256'],'generation':tar['generation'],
            'elf':elf,'node':closure['files']['bin/node'][0]}


def stage(repo, source, directory):
    base='platform/greenfield/qualification/handoff2/'
    paths=subprocess.check_output(['git','-C',repo,'ls-tree','--name-only',source+':'+base[:-1]],text=True).splitlines()
    files=[f for f in paths if f.endswith(('.mjs','.py'))]+['fixtures/organization.fixture.v1.json']
    directory.mkdir(mode=0o700,parents=True,exist_ok=False)
    for name in files:
        (directory/Path(name).name).write_bytes(source_file(repo,source,base+name))
