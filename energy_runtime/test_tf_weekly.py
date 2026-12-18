import datetime as dt
import unittest
import tempfile
import json
from pathlib import Path
from PIL import Image
from tf_weekly import target_dates, summary, CITIES, render, ASSETS, ROOT, grid_periods

class WeeklyTest(unittest.TestCase):
    def test_friday_and_monday_same_week(self):
        friday=dt.date(2026,12,18);monday=dt.date(2026,12,21)
        self.assertEqual(target_dates(friday),target_dates(monday))
        self.assertEqual(target_dates(friday)[-1],dt.date(2026,12,25))
    def test_grid_uses_daily_extrema_and_aggregate_weather(self):
        data={'TMN':{'2026122106':-3},'TMX':{'2026122115':4},'SKY':{'2026122109':3,'2026122112':4,'2026122115':4},'PTY':{'2026122109':0,'2026122112':1,'2026122115':3}}
        p=grid_periods(data)['2026-12-21']
        self.assertEqual(p['am'],{'temperature':-3,'weather':'구름많음'})
        self.assertEqual(p['pm'],{'temperature':4,'weather':'흐림 눈비'})
    def test_summary_precip_and_temperature(self):
        rows=[{'date':'2026-12-21','min':-2.3,'max':4.5,'cities':{c:{'weather':['맑음','맑음']} for c in CITIES}}]
        rows[0]['cities']['대구']['weather']=['구름많음','비']
        result=summary(rows)
        self.assertIn('영남',result['weather'])
        self.assertIn('-2.3',result['temperature'])
    @unittest.skipUnless(ASSETS.exists() or (ROOT/'energy_assets.zip').exists(),'assets not available')
    def test_render_five_days(self):
        dates=target_dates(dt.date(2026,12,18))
        rows=[{'date':d.isoformat(),'min':-2.3+i,'max':4.5+i,'cities':{c:{'weather':['맑음','구름많음']} for c in CITIES}} for i,d in enumerate(dates)]
        rows[0]['cities']['대구']['weather']=['눈비','구름많음']
        rows[1]['cities']['대구']['weather']=['맑음','비']
        n={'min':{'lower':-3,'upper':0},'max':{'lower':4,'upper':8}}
        with tempfile.TemporaryDirectory() as td:
            dest=Path(td); render({'forecast':rows,'normals':[n]*5},dest)
            with Image.open(dest/'02.webp') as image:self.assertEqual(image.size,(1920,620))
            ed=json.loads((dest/'editor2.json').read_text())
            self.assertEqual(len(ed['groups']),5)
            self.assertEqual(ed['revision'],4)
            for i,t in enumerate(ed['texts']):
                g=ed['groups'][i]
                self.assertGreaterEqual(t['y'],g['y']+g['h'])
                self.assertGreater(t['y']+t['h'],182)
                self.assertEqual(t['h'],42)
                center=t['x']+t['w']/2
                self.assertTrue(center<g['x']+g['w']/2 if i==0 else center>g['x']+g['w']/2)
if __name__=='__main__':unittest.main()



