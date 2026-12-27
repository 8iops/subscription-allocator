import unittest,tempfile,pathlib,concurrent.futures
from unittest.mock import patch
import allocator as a

class Tests(unittest.TestCase):
    def test_offline(self):
        usage={'updatedAt':123,'extraRateWindows':[{'title':'Offline · 42 conversations','id':'antigravity-offline-conversations','window':{'usedPercent':0}}]}
        self.assertEqual(a.agy_offline({'usage':usage})['conversationCount'],42)
        with self.assertRaises(ValueError):
            a.normalize(usage,123)

    def test_windows(self):
        s=a.normalize({'secondary':dict(usedPercent=90,resetsAt=11000)},1000)
        def read(t):
            return a.status(s,0,t,0.1)
        self.assertEqual(read(1000)['intervalSeconds'],100)
        self.assertEqual(read(1090)['status'],'stale')
        s['windows']['primary']=dict(remainingPercent=0,resetsAt=1050)
        self.assertEqual(read(1000)['status'],'insufficient')
        self.assertEqual(read(1050)['status'],'stale')
        self.assertEqual(a.status(None,0,1000,1)['status'],'unknown')
    def test_parallel(self):
        s=a.normalize({'primary':dict(usedPercent=10,resetsAt=11000)},1000)
        with tempfile.TemporaryDirectory() as d, patch.object(a,'state',pathlib.Path(d)/'state'),patch.object(a,'last',{}),patch.object(a,'samples',{'codex':s}):
            def take(i):
                with a.lock:
                    return a.claim(['codex'],1000)['pool']
            with concurrent.futures.ThreadPoolExecutor(8) as ex:
                self.assertEqual(list(ex.map(take,range(20))).count('codex'),1)
            self.assertEqual(a.claim(['claude'],1040)['pool'],None)
            self.assertEqual(a.claim(['codex'],1040)['pool'],'codex')
