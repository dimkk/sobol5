import base64,hashlib,json,zipfile
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.exceptions import InvalidSignature
w=Path('/tmp/h2-official65-late');src='57fb86561ec0bc004de26007e152accd57359711'; subject='e59ff0e5ee970802f1e4d10d93c40ca31f488be3d54efbc708cbee713a2ec78f'; sha=lambda x:hashlib.sha256(x).hexdigest();canon=lambda x:json.dumps(x,ensure_ascii=False,separators=(',',':'),sort_keys=True).encode()
with zipfile.ZipFile(w/'15411841689.zip') as z:
 r=json.loads(z.read('review.json'));assert r['source']==src and r['subject']==subject;assert r['trust']['sha256']==sha(z.read('trust.json'));trust=json.loads(z.read('trust.json'));authority=trust['reviewers'][r['reviewer']];key=serialization.load_pem_public_key(z.read('reviewer.pub'));assert z.read('reviewer.pub')==authority['publicKey'].encode() and sha(key.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo))==r['reviewer'];expected={f'MUT-{i:02}' for i in range(1,12)};assert set(authority['criteria'])==expected
 for c in sorted(expected):
  n=c+'.receipt.json';ind=c+'.index.json';assert sha(z.read(n))==r['receipts'][n] and sha(z.read(ind))==r['evidence'][ind];a=json.loads(z.read(n));body=a['body'];sig=base64.b64decode(a['signature'],validate=True);assert body['subject']==subject and body['signer']==r['reviewer'] and body['criterion']==c and body['evidence']==[sha(z.read(ind))] and body['outcome']=='pass';key.verify(sig,canon(body))
  try:key.verify(sig,canon({**body,'subject':'0'*64}));raise AssertionError('foreign subject was verified')
  except InvalidSignature:pass
 for n,ds in r['evidence'].items():assert sha(z.read(n))==ds
m={'verifiedSignatureCount':len(expected),'foreignSubjectRejections':len(expected),'originalZipSha256':sha((w/'15411841689.zip').read_bytes()),'trustSha256':r['trust']['sha256'],'source':src,'subject':subject,'scope':'Independent cryptographic verification and original attached index byte pins; full release assessment follows original assembler and assessor.'}
with zipfile.ZipFile(w/'15412425233.zip') as z:
 d=json.loads(z.read('office-pressure.json'));rc=json.loads(z.read('office-installed-receipt.json'));assert rc['reportSha256']==sha(z.read('office-pressure.json')); pressure={k:d[k] for k in ('thresholds','checks','medianWriterOverheadPct','durableReceipts','completedAtCommitSeq','receiptSequenceSha256')};pressure['baselines']=[{'name':i['name'],'p50':i['p50']} for i in d['baselines']];pressure['phases']=[{k:i[k] for k in ('name','scheduled','successful','maxAcksInTargetWindow')} for i in d['phases']];pressure['installedReceipt']={k:rc[k] for k in ('runtimeSha256','generation','qualified','modelAttemptDelta','physicalProviderRequests','reportSha256','elapsedSeconds')};pressure['originalZipSha256']=sha((w/'15412425233.zip').read_bytes())
with zipfile.ZipFile(w/'15408785026.zip') as z:
 v=json.loads(z.read('observed.json'));assert v['source']==src and v['subject']==subject;life={'observed':{k:i['status'] for k,i in v['results'].items()},'originalZipSha256':sha((w/'15408785026.zip').read_bytes()),'signedInThisZip':False}
(w/'independent-recheck.json').write_text(json.dumps({'mutation':m,'lifecycle':life,'officePressure':pressure},indent=2,sort_keys=True)+'\n');print(m)
