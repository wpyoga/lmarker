"""Print resource strings by decimal id: strings.py APK ID [ID...]"""
from loguru import logger; logger.remove()
import sys
from androguard.core.apk import APK
r = APK(sys.argv[1]).get_android_resources()
strs = r.get_resolved_strings()
loc = strs[list(strs)[0]]
for rid in sys.argv[2:]:
    h = "0x%08x" % int(rid)
    for L in loc:
        if h in loc[L]:
            print(rid, L, loc[L][h])
