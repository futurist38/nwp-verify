import datetime as dt
import unittest
from tf_weekly import target_dates, summary, CITIES

class WeeklyTest(unittest.TestCase):
    def test_friday_and_monday_same_week(self):
        friday=dt.date(2026,12,18);monday=dt.date(2026,12,21)
        self.assertEqual(target_dates(friday),target_dates(monday))
        self.assertEqual(target_dates(friday)[-1],dt.date(2026,12,25))
    def test_summary_precip_and_temperature(self):
        rows=[{'date':'2026-12-21','min':-2.3,'max':4.5,'cities':{c:{'weather':['맑음','맑음']} for c in CITIES}}]
        rows[0]['cities']['대구']['weather']=['구름많음','비']
        result=summary(rows)
        self.assertIn('영남',result['weather'])
        self.assertIn('-2.3',result['temperature'])
if __name__=='__main__':unittest.main()
