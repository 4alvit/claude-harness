import unittest
from tariff import contains_minute

class WindowTests(unittest.TestCase):
    def test_boundaries(self):
        cases = [(540,540,1020,True),(1019,540,1020,True),(1020,540,1020,False),
                 (539,540,1020,False),(1320,1320,360,True),(1439,1320,360,True),
                 (0,1320,360,True),(359,1320,360,True),(360,1320,360,False),
                 (1319,1320,360,False),(400,400,400,False),(0,400,400,False)]
        for minute,start,end,expected in cases:
            with self.subTest(minute=minute,start=start,end=end):
                self.assertEqual(contains_minute(minute,start,end), expected)

if __name__ == '__main__':
    unittest.main()
