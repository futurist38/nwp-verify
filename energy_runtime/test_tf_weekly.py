import datetime as dt
import unittest
import tempfile
from unittest.mock import patch
import json
from pathlib import Path
from PIL import Image
from tf_calendar import next_week_issue_day
from tf_weekly import target_dates, summary, CITIES, render, ASSETS, ROOT, recover_daily_05, WEIGHTS, collect, REGIONS

class WeeklyTest(unittest.TestCase):
    def test_friday_and_monday_same_week(self):
        friday=dt.date(2026,12,18);monday=dt.date(2026,12,21)
        self.assertEqual(target_dates(friday),target_dates(monday))
        self.assertEqual(target_dates(friday)[-1],dt.date(2026,12,25))
    def test_next_week_report_moves_before_friday_holiday(self):
        for today,expected in [('2026-12-15','2026-12-18'),('2026-12-22','2026-12-24'),('2026-12-25','2026-12-24'),('2026-12-28','2026-12-31'),
                               ('2027-01-04','2027-01-08'),('2026-09-21','2026-09-23'),('2027-02-01','2027-02-05'),('2099-12-21','2099-12-25')]:
            self.assertEqual(next_week_issue_day(dt.date.fromisoformat(today)).isoformat(),expected)
    def test_pre_holiday_issue_uses_mid_forecast_for_next_week(self):
        dates=target_dates(dt.date(2026,12,24))
        self.assertEqual([d.isoformat() for d in dates],['2026-12-28','2026-12-29','2026-12-30','2026-12-31','2027-01-01'])
        n={'min':{'lower':-3,'upper':0},'max':{'lower':4,'upper':8}}
        wf={**{f'wf{i}{p}':'맑음' for i in (5,6,7) for p in ('Am','Pm')},'wf8':'구름많음','wf9':'흐림'}
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'energy_normals.json').write_text(json.dumps({d.strftime('%m-%d'):n for d in dates}))
            unused=AssertionError('short forecasts do not reach next week')
            with patch('tf_weekly.ROOT',root),patch('tf_weekly.short_data',side_effect=unused),patch('tf_weekly.mid_temperatures',return_value={c:{d.isoformat():{'min':-2,'max':5} for d in dates} for c in CITIES}),patch('tf_weekly.mid_weather',side_effect=lambda r,i:(r,wf)):
                data=collect('2026122414')
        self.assertEqual((data['mid_issue_kst'],data['short_issue_kst'],data['short_issues_kst']),('2026122318',None,[None]))
        self.assertEqual(data['forecast'][4]['cities']['서울']['weather'],['흐림','흐림'])
        with self.assertRaises(ValueError):collect('2026122514')
    def test_summary_precip_and_temperature(self):
        rows=[{'date':'2026-12-21','min':-2.3,'max':4.5,'cities':{c:{'weather':['맑음','맑음']} for c in CITIES}}]
        rows[0]['cities']['대구']['weather']=['구름많음','비']
        result=summary(rows)
        self.assertIn('영남',result['weather'])
        self.assertIn('-2.3',result['temperature'])
    def test_monday_five_am_provisional_and_eight_requires_observation(self):
        dates=target_dates(dt.date(2026,12,21));slot='2026122105'
        n={'min':{'lower':-3,'upper':0},'max':{'lower':4,'upper':8}}
        official={c:{d.isoformat():{'am':{'temperature':None if i==0 else -4,'weather':'맑음'},'pm':{'temperature':3,'weather':'흐림'}} for i,d in enumerate(dates[:4])} for c in CITIES}
        prev={c:{dates[0].isoformat():{'am':{'temperature':-6,'weather':'구름많음'}}} for c in CITIES}
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'energy_normals.json').write_text(json.dumps({d.strftime('%m-%d'):n for d in dates}))
            with patch('tf_weekly.ROOT',root),patch('tf_weekly.short_data',side_effect=lambda i:official if i==slot else prev),patch('tf_weekly.mid_temperatures',return_value={c:{dates[4].isoformat():{'min':-2,'max':5}} for c in CITIES}),patch('tf_weekly.mid_weather',side_effect=lambda r,i:(r,{'wf5Am':'맑음','wf5Pm':'맑음'})):
                data=collect(slot)
                self.assertEqual(data['forecast'][0]['min'],-6)
                self.assertEqual(data['forecast'][0]['cities']['서울']['min_issue'],'2026122017')
                self.assertEqual(data['forecast'][0]['cities']['서울']['weather'][0],'맑음')
                with self.assertRaises(ValueError):collect('2026122108')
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
            with patch('tf_weekly.ROOT',root),patch('tf_weekly.short_data',side_effect=AssertionError('05 archive must be reused')),patch('tf_weekly.mid_temperatures',return_value={c:{'2026-12-25':{'min':-2,'max':5}} for c in CITIES}),patch('tf_weekly.mid_weather',side_effect=lambda r,i:(r,{'wf5Am':'맑음','wf5Pm':'맑음'})):
                latest=collect('2026122108',daily)
                self.assertEqual(latest['forecast'][0]['cities']['서울']['issue_pm'],slot)
                self.assertEqual(latest['forecast'][0]['cities']['서울']['min_source'],'observation')
                self.assertEqual(latest['forecast'][0]['cities']['서울']['max'],4)
                self.assertEqual(latest['short_issues_kst'],[slot])
                self.assertEqual(latest['slot'],'2026122108')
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





