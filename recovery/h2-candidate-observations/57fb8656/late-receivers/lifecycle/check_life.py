import base64,hashlib,json,zipfile
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.exceptions import InvalidSignature
w=Path('/tmp/h2-official65-late');src='57fb86561ec0bc004de26007e152accd57359711'; subject='e59ff0e5ee970802f1e4d10d93c40ca31f488be3d54efbc708cbee713a2ec78f'; sha=lambda x:hashlib.sha256(x).hexdigest();canon=lambda x:json.dumps(x,ensure_ascii=False,separators=(',',':'),sort_keys=True).encode()
with zipfile.ZipFile(w/'lifecycle-signed.zip') as z, zipfile.ZipFile(w/'15408785026.zip') as observed:
 assert z.testzip() is None and observed.read('observed.json')==z.read('observed.json');r=json.loads(z.read('review.json'));assert r['source']==src and r['subject']==subject;assert r['trust']['sha256']==sha(z.read('trust.json'));trust=json.loads(z.read('trust.json'));authority=trust['reviewers'][r['reviewer']];key=serialization.load_pem_public_key(z.read('reviewer.pub'));assert z.read('reviewer.pub')==authority['publicKey'].encode() and sha(key.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo))==r['reviewer'];expected={'LIFE-02','LIFE-03','LIFE-04'};assert set(authority['criteria'])==expected
 for c in sorted(expected):
  n=c+'.receipt.json';ind=c+'.index.json';assert sha(z.read(n))==r['receipts'][n] and sha(z.read(ind))==r['evidence'][ind];a=json.loads(z.read(n));body=a['body'];sig=base64.b64decode(a['signature'],validate=True);assert body['subject']==subject and body['signer']==r['reviewer'] and body['criterion']==c and body['evidence']==[sha(z.read(ind))] and body['outcome']=='pass';key.verify(sig,canon(body))
  try:key.verify(sig,canon({**body,'subject':'0'*64}));raise AssertionError('foreign subject was verified')
  except InvalidSignature:pass
 for n,ds in r['evidence'].items():assert sha(z.read(n))==ds
 report={'originalRun':46460347486,'originalArtifact':15412072256,'originalZipSha256':sha((w/'lifecycle-signed.zip').read_bytes()),'source':src,'subject':subject,'unchangedObservedInput':sha(z.read('observed.json')),'observedRawArtifact':15408785026,'verifiedSignatures':sorted(expected),'foreignSubjectRejections':3,'reviewer':r['reviewer'],'trustSha256':sha(z.read('trust.json')),'reviewSha256':sha(z.read('review.json')),'scope':'Signed evidence verification for LIFE-02, LIFE-03 and LIFE-04 on the frozen standalone input. Full as-issued release assessment is separate.'};(w/'lifecycle-signed-check.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n');print(report['reviewer'],report['reviewSha256'])
