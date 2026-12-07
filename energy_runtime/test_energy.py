import unittest,datetime as dt
from unittest.mock import patch
from energy_data import number,weighted,parse_short,minute_minimum,WEIGHTS
from energy_publication import publication_label
from build_energy import state_from,weather_groups
from energy_layout import state,tokens

class EnergyTests(unittest.TestCase):
    def test_negative_winter_temperature_and_rounding(self):
        self.assertEqual(number('-9.0'),-9)
        self.assertEqual(weighted(dict.fromkeys(WEIGHTS,1.25)),1.3)
        self.assertEqual(weighted(dict.fromkeys(WEIGHTS,-1.25)),-1.3)
        with self.assertRaises(ValueError):number('-99')
        with self.assertRaises(ValueError):weighted({'서울':3})
    def test_ten_day_table_preserves_nine_day_report_and_missing_values(self):
        from energy_data import collect,REGIONS
        day=dt.date(2026,11,16)
        dates=[(day+dt.timedelta(days=n)).isoformat() for n in range(10)]
        short={c:{d:{'am':{'temperature':1,'weather':'맑음'},'pm':{'temperature':10,'weather':'흐림'}} for d in dates[:4]} for c in WEIGHTS}
        mid={c:{d:{'min':2,'max':12} for d in dates[4:]} for c in WEIGHTS}
        weather={f'wf{n}{p}':'맑음' for n in range(4,8) for p in ('Am','Pm')}
        weather.update(wf8='흐림',wf9='비')
        with patch('energy_data.request',return_value=''), patch('energy_data.parse_short',return_value=short), patch('energy_data.mid_temperatures',return_value=mid), patch('energy_data.mid_weather',side_effect=lambda r,d:(r,weather)), patch('energy_data.minute_minimum',side_effect=lambda c,d:(c,-1,{})), patch('energy_data.daily_extrema',return_value=dict.fromkeys(WEIGHTS,5)):
            data=collect(day)
            self.assertEqual(len(data['forecast']),9)
            self.assertEqual(len(data['forecast_table']),10)
            self.assertEqual(data['forecast_table'][9]['max'],12)
            self.assertEqual(data['forecast_table'][9]['cities']['서울']['weather'],['비','비'])
            self.assertEqual(data['forecast_table'][9]['cities']['서울']['weather_resolution'],'day')
            self.assertEqual(data['forecast'][0]['min'],-1)
            short['대구'][dates[0]]['pm']['temperature'] = -3
            short['대구'][dates[1]]['am']['temperature'] = 12
            data = collect(day)
            for n, expected in enumerate([(-1, -3), (12, 10)]):
                row = data['forecast'][n]
                city = row['cities']['대구']
                self.assertEqual((city['min'], city['max']), expected)
                for key in ('min', 'max'):
                    self.assertEqual(row[key], weighted({c: v[key] for c, v in row['cities'].items()}))
            del mid['서울'][dates[9]]
            data=collect(day)
            self.assertIsNone(data['forecast_table'][9]['max'])
            self.assertEqual(data['forecast_table'][9]['cities']['부산']['max'],12)

    def test_first_evening_report_uses_issue_relative_leads_for_all_ten_days(self):
        from energy_data import collect
        day = dt.date(2026, 11, 27)
        dates = [(day + dt.timedelta(days=i)).isoformat() for i in range(10)]
        short = {c: {d: {'am': {'temperature': 2, 'weather': '맑음'},
                         'pm': {'temperature': 10, 'weather': '흐림'}}
                     for d in dates[:4]} for c in WEIGHTS}

        def item(product, region, issue):
            self.assertEqual(issue, '2026112618')
            if product == 'getMidTa':
                return {f'{field}{n}': value for n in range(5, 11)
                        for field, value in [('taMin', -n), ('taMax', n)]}
            return {**{f'wf{n}{p}': p for n in range(5, 8) for p in ('Am','Pm')},
                    **{f'wf{n}': str(n) for n in range(8, 11)}}

        with patch('energy_data.request', return_value=''), patch('energy_data.parse_short', return_value=short), \
             patch('energy_data.mid_item', side_effect=item), \
             patch('energy_data.minute_minimum', side_effect=lambda c,d:(c,-1,{})), \
             patch('energy_data.daily_extrema', return_value=dict.fromkeys(WEIGHTS,5)):
            report = collect(day)
        self.assertEqual(report['mid_issue_kst'], '2026112618')
        self.assertEqual([r['date'] for r in report['forecast_table']], dates)
        for i, row in enumerate(report['forecast_table'][4:], 5):
            self.assertEqual((row['min'], row['max']), (-i, i))
            for city in WEIGHTS:
                rec = row['cities'][city]
                self.assertEqual(rec['weather_resolution'], 'half_day' if i < 8 else 'day')
                self.assertEqual(rec['weather'], ['Am','Pm'] if i < 8 else [str(i)] * 2)

    def test_city_short_exact_issue(self):
        raw='11B10101,202610290500,202610291200,A02,1,109,0,0,0,0,0,0,13,60,DB04,1,흐리고 가끔 비\n11B10101,202610290800,202610291200,A02,1,109,0,0,0,0,0,0,15,60,DB04,1,비'
        result=parse_short(raw,'2026102905')
        self.assertEqual(result['서울']['2026-10-29']['pm']['temperature'],13)

    def test_retry_recovers_temporarily_incomplete_minutes(self):
        start=dt.datetime(2026,11,19)
        header='# YYMMDDHHMI STN TA'
        def rows(a,b):
            return '\n'.join([header]+[f'{start+dt.timedelta(minutes=i):%Y%m%d%H%M} 133 {3 if i!=210 else -2}' for i in range(a,b)])
        from energy_data import minute_minimum
        with patch('energy_data.time.sleep'),patch('energy_data.request',side_effect=[rows(0,300),rows(300,421)]) as req:
            city,value,meta=minute_minimum('대전',start.date())
        self.assertEqual((city,value,meta['count'],meta['missing']),('대전',-2,421,0))
        self.assertEqual(req.call_count,2)

    def test_recover_missing_window_without_fabricating_temperatures(self):
        start=dt.datetime(2026,11,19); header='# YYMMDDHHMI STN TA'
        def rows(a,b):
            return '\n'.join([header]+[f'{start+dt.timedelta(minutes=i):%Y%m%d%H%M} 133 {6-i/100}' for i in range(a,b)])
        def source(path,params):
            return rows(0,360) if params['tm1'].endswith('0000') and params['tm2'].endswith('0700') else (rows(360,421) if params['tm1'].endswith('0600') else header)
        from energy_data import minute_minimum
        with patch('energy_data.time.sleep'),patch('energy_data.request',side_effect=source) as req:
            city,value,meta=minute_minimum('대전',start.date())
        self.assertEqual(meta['count'],421)
        self.assertAlmostEqual(value,1.8)
        self.assertEqual(meta['retrievals'],2)
        self.assertEqual(req.call_count,2)

    def test_persistent_observation_gaps_fail_with_diagnostics(self):
        raw='# YYMMDDHHMI STN TA\n202611190700 133 3'
        with patch('energy_data.time.sleep'),patch('energy_data.request',return_value=raw):
            with self.assertRaisesRegex(ValueError,r'대전 .*1/421.*max_missing_run='):
                minute_minimum('대전',dt.date(2026,11,19))

    def test_minimum_excludes_after_07(self):
        lines=['# YYMMDDHHMI STN TA']
        start=dt.datetime(2026,10,29)
        for n in range(422):
            tm=start+dt.timedelta(minutes=n);lines.append(f'{tm:%Y%m%d%H%M} 108 '+('-20' if n==421 else '5'))
        with patch('energy_data.request',return_value='\n'.join(lines)):
            c,v,meta=minute_minimum('서울',start.date())
        self.assertEqual(v,5);self.assertEqual(meta['last'],'202610290700')
    def test_missing_observations_fail(self):
        with patch('energy_data.time.sleep'),patch('energy_data.request',return_value='# YYMMDDHHMI STN TA\n202610290700 108 3'):
            with self.assertRaises(ValueError):minute_minimum('서울',dt.date(2026,10,29))
    def test_timestamp_and_weather(self):
        self.assertEqual(publication_label('2026-10-29T22:00:00+00:00'),'발표시점: 2026. 10. 30.(금) 07시 기준')
        self.assertIsNone(state_from('흐리고 비')['frequency'])
        self.assertEqual(state_from('흐리고 때때로 비')['frequency'],'가끔')

    def test_thursday_rain_deduplicates_visible_icons_only(self):
        record={'cities':{c:{'weather':['흐림','구름많음']} for c in WEIGHTS}}
        for c in ('대구','광주'):
            record['cities'][c]['weather']=['흐리고 한때 비','구름많고 한때 비']
        record['cities']['부산']['weather']=['흐리고 가끔 비','구름많고 가끔 비']
        groups,_=weather_groups(record)
        self.assertEqual(len(groups['south']),2)  # Keep the source sky change.
        self.assertEqual(tokens(groups['south']),[
            {'kind':'weather','icon':'rain','parentheses':False,'auxiliary':None}])
        self.assertEqual([t.get('icon',t['kind']) for t in tokens(groups['north'])],
                         ['cloudy','arrow','sun_cloud_b'])

    def test_same_visible_precipitation_has_no_arrow(self):
        for precip in ('rain','snow','snow_rain_a','shower'):
            with self.subTest(precip=precip):
                states=[state('cloudy',precip),state('sun_cloud_b',precip)]
                self.assertEqual(len(tokens(states)),1)
                self.assertEqual(tokens(states)[0]['icon'],precip)
                self.assertNotEqual(states[0],states[1])

    def test_regional_icons_merge_by_visible_sequence(self):
        north=[state('cloudy','rain'),state('sun_cloud_b','rain')]
        south=[state('cloudy','rain')]
        self.assertNotEqual(north,south)
        self.assertEqual(tokens(north),tokens(south))
        self.assertEqual(tokens([state('cloudy','rain','가끔')]),
                         tokens([state('cloudy','rain','때때로')]))
        self.assertNotEqual(tokens(north),tokens([state('cloudy','rain','가끔')]))
        self.assertNotEqual(tokens([state(),state('cloudy','rain')]),
                            tokens([state('cloudy','rain'),state()]))

    def test_only_adjacent_duplicates_are_collapsed(self):
        states=[state(),state(),state('cloudy','rain'),state('sun_cloud_b','rain'),state()]
        self.assertEqual([t.get('icon',t['kind']) for t in tokens(states)],
                         ['clear','arrow','rain','arrow','clear'])
        self.assertEqual(tokens([]),[])

    def test_parenthesized_weather_changes_remain_visible(self):
        for states in (
            [state('cloudy','rain','가끔'),state('sun_cloud_b','rain','가끔')],
            [state('cloudy','rain','가끔'),state('cloudy','snow','가끔')],
            [state('cloudy','rain'),state('cloudy','rain','가끔')],
        ):
            with self.subTest(states=states):
                self.assertEqual(len(tokens(states)),3)
                self.assertEqual(tokens(states)[1],{'kind':'arrow'})
        self.assertEqual(len(tokens([state('cloudy','rain','가끔'),
                                     state('cloudy','rain','때때로')])),1)

if __name__=='__main__':unittest.main()

