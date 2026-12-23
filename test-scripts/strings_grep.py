"""Search resource strings: strings_grep.py APK REGEX"""
from loguru import logger; logger.remove()
import sys, re
from androguard.core.apk import APK
strs = APK(sys.argv[1]).get_android_resources().get_resolved_strings()
loc = strs[list(strs)[0]]
for L in loc:
    for k, v in loc[L].items():
        if v and re.search(sys.argv[2], v, re.I):
            print(k if isinstance(k, int) else int(k, 16), L, v)
