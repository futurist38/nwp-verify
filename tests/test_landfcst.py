import datetime as dt
import json
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from energy_runtime.energy_data import LAND_REGS, WEIGHTS, land_complete, load_land_archive
from landfcst import collect
from energy_main import build_report_snapshot, MAP_CITIES

def fake_land(issue, value):
    day=dt.datetime.strptime(issue,'%Y%m%d%H').date()
    return {c:{(day+dt.timedelta(days=n)).isoformat():{
        'am':{'temperature':None if n==0 else value-5,'weather':'맑음' if n or issue.endswith('05') else None},
        'pm':{'temperature':None if n==0 and issue.endswith('17') else value,'weather':'구름많고 한때 눈' if issue.endswith('17') else '맑음'}}
        for n in range(5 if issue.endswith('17') else 4)} for c in LAND_REGS}

def mid(issue, first,last,high):
    base=dt.datetime.strptime(issue,'%Y%m%d%H').date()
    return {'cities':{c:{(base+dt.timedelta(days=i)).strftime('%Y%m%d'):{
        'tmin':{'value':high-5},'tmax':{'value':high},'wx_am':{'label':'맑음'},'wx_pm':{'label':'구름많음'}}
        for i in range(first,last+1)} for c in MAP_CITIES}}

class TestOfficialLand(TestCase):
    def test_archive_immutable_complete_and_reject_grid(self):
        issue='2026123117';data=fake_land(issue,-2)
        self.assertTrue(land_complete(data,issue))
        with tempfile.TemporaryDirectory() as td:
            with patch('landfcst.fetch_land',return_value=data) as fetch:
                self.assertTrue(collect(td,issue));self.assertFalse(collect(td,issue))
                self.assertEqual(fetch.call_count,1)
            self.assertEqual(load_land_archive(td,issue),data)
            path=Path(td)/'landfcst'/f'{issue}.json'
            doc=json.loads(path.read_text());doc['product']='grid';path.write_text(json.dumps(doc))
            self.assertIsNone(load_land_archive(td,issue))
        del data['제주']['2027-01-04']
        self.assertFalse(land_complete(data,issue))

    def test_evening_land_boundary_and_morning_preservation(self):
        date=dt.date(2026,12,31)
        shorts={k:fake_land(k,v) for k,v in [('2026123017',4),('2026123105',5),('2026123111',7),('2026123117',9)]}
        mids={'2026123018':mid('2026123018',5,10,10),'2026123118':mid('2026123118',5,10,12)}
        with tempfile.TemporaryDirectory() as td:
            site=Path(td);p=site/'energy'/'20261231';p.mkdir(parents=True)
            (p/'report.json').write_text(json.dumps({'short_issue_kst':'2026123105','mid_issue_kst':'2026123018',
              'forecast_table':[{'date':date.isoformat(),'cities':{c:{'min':-5,'max':5,'weather':['흐림','맑음'],'source':'short'} for c in WEIGHTS}}]}))
            def build(cutoff,today=True,available=shorts):
                return build_report_snapshot(date,is_today=today,now_ymdh=cutoff,site_dir=site,shorts=available,mids=mids,obs={})
            a=build('2026123111');b=build('2026123118')
            self.assertEqual(a['rows'][4]['issue'],'2026123018')
            self.assertEqual(b['rows'][4]['issue'],'2026123117')
            self.assertEqual(b['rows'][5]['issue'],'2026123118')
            self.assertEqual(b['rows'][0]['min'],-5)
            self.assertEqual(b['rows'][0]['max'],7)
            self.assertEqual(b['rows'][0]['cities']['서울']['wx'],['흐림','구름많고 한때 눈'])
            self.assertEqual(b['rows'][0]['cities']['서울']['max_issue'],'2026123111')
            self.assertEqual(build('2026123118',available={k:v for k,v in shorts.items() if k!='2026123117'})['rows'][4]['issue'],'2026123018')
            self.assertEqual(build('2026123118',today=False)['rows'][1]['issue'],'2026123105')
