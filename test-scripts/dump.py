from loguru import logger; logger.remove()
import sys
from androguard.misc import AnalyzeAPK
a,d,dx=AnalyzeAPK(sys.argv[1])
pat=sys.argv[2]
for c in dx.get_classes():
    if c.is_external() or pat not in c.name: continue
    print("=====",c.name)
    for m in c.get_methods():
        em=m.get_method()
        print("  ",em.get_name(),em.get_descriptor())
