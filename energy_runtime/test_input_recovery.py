import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import energy_data as e


class Recovery(unittest.TestCase):
    def test_resume_failed_suwon_and_reuse_complete(self):
        day = dt.date(2026, 12, 7)
        def rows(a, b):
            return '# TM STN TA\n' + '\n'.join(
                f'20261207{i//60:02d}{i%60:02d} 119 {-4 if i==310 else 2}'
                for i in range(a,b))
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, ENERGY_MINUTE_CACHE=root), patch('energy_data.time.sleep'):
            with patch.object(e,'request',return_value=rows(300,421)):
                with self.assertRaisesRegex(ValueError,'121/421'):
                    e.minute_minimum('수원',day)
            with patch.object(e,'request',side_effect=['',rows(180,300),rows(0,180)]) as req:
                self.assertEqual(e.minute_minimum('수원',day)[1],-4)
                self.assertEqual([c.args[1]['tm1'][-4:] for c in req.call_args_list],['0000','0300','0000'])
                self.assertEqual(e.minute_minimum('수원',day)[2]['retrievals'],0)

    def test_exact_issue_and_incomplete_fallback(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, ENERGY_FORECAST_ARCHIVE=root):
            folder=Path(root)/'midfcst'
            folder.mkdir()
            path=folder/'2026120618.json'
            days={f'202612{n}':dict(min=-1,max=5) for n in range(11,17)}
            path.write_text(json.dumps({'서울':days}))
            args=('getMidTa','11B10101','2026120618')
            self.assertEqual(e.mid_item(*args)['taMin5'],-1)
            self.assertIsNone(e.archived_mid(*args[:2],'2026120518'))
            path.write_text('{}')
            item={'regId':args[1]}
            raw=json.dumps(dict(response=dict(header=dict(resultCode='00'),body=dict(items=dict(item=[item])))))
            with patch.object(e,'request',return_value=raw):
                self.assertEqual(e.mid_item(*args),item)
