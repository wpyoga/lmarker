from loguru import logger; logger.remove()
import sys
from androguard.misc import AnalyzeAPK
a,d,dx=AnalyzeAPK(sys.argv[1])
print(a.get_package(), a.get_app_name())
print("PERMS", a.get_permissions())
print("ACT", a.get_activities()[:40])
cls=[c.name for c in dx.get_classes() if not c.is_external()]
print(len(cls),"classes")
import re
pk={}
for c in cls:
    p=c.rsplit('/',1)[0]; pk[p]=pk.get(p,0)+1
for p,n in sorted(pk.items(), key=lambda x:-x[1])[:40]: print(n,p)
