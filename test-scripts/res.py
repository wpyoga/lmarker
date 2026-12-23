from loguru import logger; logger.remove()
import sys
from androguard.core.apk import APK
a=APK(sys.argv[1])
r=a.get_android_resources()
for rid in sys.argv[2:]:
    n=int(rid)
    try:
        print(rid, r.get_resolved_strings()  and None)
    except Exception as e: pass
    for pkg in r.get_packages_names():
        for loc in ("\x00\x00","zh","en"):
            try:
                pass
            except: pass
import re
strs=r.get_resolved_strings()
pkg=list(strs.keys())[0]
loc=strs[pkg]
for L,d in loc.items():
    for rid in sys.argv[2:]:
        key=hex(int(rid))
        for k,v in d.items():
            pass
# fallback: look up by id
for rid in sys.argv[2:]:
    h="0x%08x"%int(rid)
    for L in loc:
        for k,v in loc[L].items():
            if k==h or k==int(rid): print(L,h,v)
