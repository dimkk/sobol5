# Deliberately use the separately retained fixture of the new receiving harness with the immutable old package.
import sys,runpy
from pathlib import Path
sys.path.insert(0,"/tmp/sobol-seventh-qualified/platform/greenfield/ops/recovery")
import native_inference
sys.path.insert(0,"/tmp/office-fresh-10a3/independent")
sys.argv=["installed.py","--kit","/dev/shm/current10a3/kit","--archive","/dev/shm/current10a3/input/sobol-engineering-linux-x64.tar.gz",
    "--generation","9eb3ce1cdbed4725cbde268484427e62b0e320f823360169cb0d08aa4eda95b5","--runtime-sha256","59f7729ca8b8d253837a217fcc601dbba001f1181939d9d6ee886310740c8015",
    "--chromium","/tmp/sobol-pinned-browser/chrome-headless-shell-linux64/chrome-headless-shell","--playwright-root","/tmp/sobol5-transfer/platform/greenfield/qualification/owner-ui",
    "--catalog","/tmp/office-fresh-10a3/independent/catalog.json","--output","/tmp/office-fresh-10a3-office/home/receipt.json",
    "--fresh-repair","--scenario-variant","office","--rendezvous","/tmp/office-fresh-10a3-office/exchange"]
runpy.run_path("/tmp/office-fresh-10a3/independent/installed.py",run_name="__main__")
