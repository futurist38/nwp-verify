import datetime as dt
import unittest
import tempfile
from unittest.mock import patch
import json
from pathlib import Path
from PIL import Image
from tf_weekly import target_dates, summary, CITIES, render, ASSETS, ROOT, grid_periods, recover_daily_05, WEIGHTS, collect, REGIONS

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
    def test_recover_daily_05_marks_observed_minimum(self):
        dates=target_dates(dt.date(2026,12,21));slot='2026122105'
        rows=[{'date':d.isoformat(),'cities':{c:{'min':-3,'max':4,'weather':['맑음','구름많음'],'source':'short' if i<4 else 'mid','weather_resolution':'half_day'} for c in CITIES}} for i,d in enumerate(dates)]
        n={'min':{'lower':-3,'upper':0},'max':{'lower':4,'upper':8}}
        daily={'date':'2026-12-21','short_issue_kst':slot,'mid_issue_kst':'2026122018','automatic_generation':True,'weights':WEIGHTS,'forecast_table':rows,'normals':[n]*5,'morning_observation_coverage':{c:{'quality':'complete','count':421,'expected':421} for c in CITIES}}
        data=recover_daily_05(slot,daily)
        self.assertEqual(data['forecast'][0]['cities']['서울']['min_source'],'observation')
        self.assertEqual(data['forecast'][1]['cities']['서울']['issue_am'],slot)
        self.assertEqual(data['forecast'][4]['cities']['서울']['issue_pm'],'2026122018')
        self.assertEqual(data['forecast'][0]['min'],-3)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'energy_normals.json').write_text(json.dumps({d.strftime('%m-%d'):n for d in dates}))
            with patch('tf_weekly.ROOT',root),patch('tf_weekly.short_data',side_effect=AssertionError('05 archive must be reused')),patch('tf_weekly.grid_city',side_effect=lambda c,issue:(c,{'2026-12-21':{'pm':{'temperature':6,'weather':'맑음'}}})),patch('tf_weekly.mid_temperatures',return_value={c:{'2026-12-25':{'min':-2,'max':5}} for c in CITIES}),patch('tf_weekly.mid_weather',side_effect=lambda r,i:(r,{'wf5Am':'맑음','wf5Pm':'맑음'})):
                latest=collect('2026122108',daily)
                self.assertEqual(latest['forecast'][0]['cities']['서울']['issue_pm'],'2026122108')
                self.assertEqual(latest['forecast'][0]['cities']['서울']['min_source'],'observation')
                self.assertEqual(latest['forecast'][0]['cities']['서울']['max'],6)
                self.assertEqual(latest['short_issues_kst'],[slot,'2026122108'])
        daily['short_issue_kst']='2026122102' 
        with self.assertRaises(ValueError):recover_daily_05(slot,daily)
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





