import hashlib, json, os, sys, time
from pathlib import Path
source=Path('/tmp/life10a3-source/platform/greenfield')
kit=Path(sys.argv[1]).resolve(strict=True)
sys.path[:0]=[str(source/'qualification/handoff2/independent'),str(kit/'platform/greenfield/ops/recovery')]
import installed_lifecycle as probe
from runtime_generation import check
from recovery import canonical, digest
anchor='9eb3ce1cdbed4725cbde268484427e62b0e320f823360169cb0d08aa4eda95b5'
generation=kit/'generation'
work=Path('/tmp/life10a3-run/durable-state')
work.mkdir(mode=0o700)
record={'format':'sobol.h2-supplemental-installed-lifecycle.v1',
        'scope':'installed Node generation transitions on a previously received complete kit; LIFE-02 migration is separate',
        'source':'10a3b9b3f0e401ea8000680b245389da206618ef','subject':'40fdb9d4dcdaf1305f21febebad3fec9226ee6e3b301e9088d59ad9c0d531156',
        'runtimeSha256':'59f7729ca8b8d253837a217fcc601dbba001f1181939d9d6ee886310740c8015','generation':anchor,
        'probeSource':'9de8a2ca9ce31955b0540d63e2fc048cd2737628','probeSha256':digest(Path(probe.__file__)),
        'driverSha256':digest(Path(__file__)),'results':{}}
net=Path('/proc/net/route').read_text().splitlines(); assert len(net)==1
record['runtimeClosureChecked']=check(generation,anchor)
record['inputTarReadback']=digest(Path(sys.argv[2]).resolve(strict=True));assert record['inputTarReadback']==record['runtimeSha256']
for name,task in [('transitions',lambda:probe.transitions(kit,generation,anchor,work)),
                  ('upgrade',lambda:probe.upgrade_retention(generation,anchor,work)),
                  ('rollback',lambda:probe.rollback(generation,anchor,work))]:
    started=time.monotonic()
    try: value={'status':'observed','observation':task()}
    except Exception as exc: value={'status':'incomplete','diagnostic':type(exc).__name__}
    record['results'][name]=value
    (work.parent/'supplemental-10a3.json').write_bytes(canonical(record))
    print(name,value['status'],round(time.monotonic()-started,1),flush=True)
