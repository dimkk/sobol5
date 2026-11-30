import fcntl, os, socket, struct, sys
with socket.socket() as s:
    def flags(value):
        return struct.pack("16sH22x",b"lo",value)
    previous=struct.unpack("16sH22x",fcntl.ioctl(s,0x8913,flags(0)))[1]
    fcntl.ioctl(s,0x8914,flags(previous|1))
os.execv(sys.executable,[sys.executable,"-B",*sys.argv[1:]])
