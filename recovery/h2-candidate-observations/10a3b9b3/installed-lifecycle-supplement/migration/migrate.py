import json,sys
from pathlib import Path
src=Path('/tmp/life10a3-source/platform/greenfield')
kit=Path('/dev/shm/current10a3/kit')
sys.path[:0]=[str(src/'qualification/handoff2/independent'),str(kit/'platform/greenfield/ops/recovery')]
import installed_lifecycle as proof
from recovery import canonical,digest
from runtime_generation import check
root=Path('/tmp/life10a3-prior')
assert len(Path('/proc/net/route').read_text().splitlines())==1
old=root/'old-kit'
proof.extract(root/'old.tar.gz',proof.OLD_TAR,old)
oldanchor='d6ec77392b8ee73dac5e2097610039dac73188ad17ee07f97f20274a1c2bd837'
anchor='9eb3ce1cdbed4725cbde268484427e62b0e320f823360169cb0d08aa4eda95b5'
runtime='59f7729ca8b8d253837a217fcc601dbba001f1181939d9d6ee886310740c8015'
assert digest(kit.parent/'input/sobol-engineering-linux-x64.tar.gz')==runtime
oldclosure=check(old/'generation',oldanchor)
candidate=check(kit/'generation',anchor)
home=root/'observed-home';home.mkdir(mode=0o700)
m=proof.migration(old/'generation',kit/'generation',home)
result={'format':'sobol.h2-supplemental-installed-migration.v1','source':'10a3b9b3f0e401ea8000680b245389da206618ef','subject':'40fdb9d4dcdaf1305f21febebad3fec9226ee6e3b301e9088d59ad9c0d531156',
        'runtimeSha256':runtime,'generation':anchor,'probeSource':'9de8a2ca9ce31955b0540d63e2fc048cd2737628','probeSha256':digest(Path(proof.__file__)),
        'driverSha256':digest(Path(__file__)),'previousBytesSha256':proof.OLD_TAR,'previousGeneration':oldanchor,'oldClosure':oldclosure,'currentClosure':candidate,
        'results':{'migration':{'status':'observed','observation':m}}}
(root/'migration-10a3.json').write_bytes(canonical(result))
print(len(m['oldLedger']),len(m['newLedger']),m['rejection']['exit'],m['beforeProjectionSha256']==m['afterProjectionSha256'])
