from loguru import logger; logger.remove()
import sys
from androguard.misc import AnalyzeAPK
from androguard.decompiler.decompiler import DecompilerDAD
a,d,dx=AnalyzeAPK(sys.argv[1])
import os
os.makedirs(sys.argv[2],exist_ok=True)
outdir=sys.argv[2]
pats=sys.argv[3:]
for c in dx.get_classes():
    if c.is_external(): continue
    n=c.name
    if not any(p in n for p in pats): continue
    try:
        src=c.get_vm_class().get_source()
    except Exception as e:
        src="ERR %s"%e
    open(outdir+"/"+n.strip("L;").replace("/",".")+".java","w").write(src or "")
    print(n,len(src or ""))
