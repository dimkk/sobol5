from pathlib import Path
import os,sys
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root/"independent"))
import native_inference
import installed
kit=Path("/dev/shm/current84")
sys.argv=["installed","--kit",str(kit/"kit"),"--archive",str(kit/"input/sobol-engineering-linux-x64.tar.gz"),
          "--runtime-sha256","b4be6186d03d2409c85b90a3d12bfd154ebcc37b6d69342121825a0fc512086e",
          "--generation","f0b470b21d915982f192b479fc9cec9f6d33eb85fcc91bb7b2b5ccbc91ac4a02",
          "--chromium","/tmp/sobol-pinned-browser/chrome-headless-shell-linux64/chrome-headless-shell",
          "--playwright-root","/tmp/s8node","--catalog",str(root/"independent/catalog.json"),"--fresh-repair",
          "--rendezvous",str(root/"exchange"),"--scenario-variant","api","--output",str(root/"home/receipt.json")]
installed.main()
