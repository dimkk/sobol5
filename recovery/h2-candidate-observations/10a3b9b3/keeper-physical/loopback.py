import os, fcntl, socket, struct, sys
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
    arg=struct.pack('16sh22x',b'lo',0)
    flags=struct.unpack('16sh22x',fcntl.ioctl(s.fileno(),0x8913,arg))[1]
    fcntl.ioctl(s.fileno(),0x8914,struct.pack('16sh22x',b'lo',flags|1))
os.execv(sys.executable,[sys.executable,'-B','/tmp/office-keeper-10a3/harness/probe.py'])
