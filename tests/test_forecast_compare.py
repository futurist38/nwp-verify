import copy
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import importlib.util
import types

import forecast_compare as fc


class ForecastComparisonTests(unittest.TestCase):
    def setUp(self):
        self.day = "20261002"
        self.raw = {"서울": {f"{self.day}{h:02d}": 10+h/2 for h in range(24)}}
        for cat, value in (("SKY", 1), ("PTY", 0), ("POP", 0)):
            self.raw["서울#"+cat] = {f"{self.day}{h:02d}": value for h in range(24)}

    def record(self, raw=None):
        return fc.normalize_short("2026100105", raw or self.raw)["cities"]["서울"][self.day]

    def test_full_day_extrema_and_official_priority(self):
        self.assertEqual(self.record()["tmax"], {"value": 21.5, "basis": "TMP24"})
        self.raw["서울#TMX"] = {self.day+"15": 23}
        self.raw["서울#TMN"] = {self.day+"06": 8}
        self.assertEqual(self.record()["tmax"], {"value": 23, "basis": "TMX"})
        self.assertEqual(self.record()["tmin"], {"value": 8, "basis": "TMN"})

    def test_partial_or_invalid_hours_never_become_daily_extrema(self):
        for value in (None, -999, float("nan"), "bad"):
            raw=copy.deepcopy(self.raw)
            raw["서울"][self.day+"00"] = value
            self.assertIsNone(self.record(raw)["tmax"])
            self.assertIsNone(self.record(raw)["tmin"])

    def test_weather_requires_all_twelve_hours(self):
        self.raw["서울#PTY"].pop(self.day+"00")
        rec=self.record()
        self.assertIsNone(rec["wx_am"])
        self.assertEqual(rec["wx_pm"]["key"], "clear|")

    def sparse_raw(self):
        raw = {k: {t: v for t, v in values.items() if int(t[-2:]) % 3 == 0}
               for k, values in self.raw.items()}
        raw["서울#TMN"] = {self.day+"06": 0}
        raw["서울#TMX"] = {self.day+"15": 17}
        return raw

    def test_three_hour_weather_uses_all_four_samples_and_official_extrema(self):
        raw = self.sparse_raw()
        raw["서울#PTY"][self.day+"09"] = 1
        raw["서울#POP"][self.day+"09"] = 60
        rec = self.record(raw)
        self.assertEqual(rec["wx_am"]["key"], "clear|비")
        self.assertEqual(rec["wx_am"]["pop"], 60)
        self.assertEqual(rec["wx_pm"]["key"], "clear|")
        self.assertEqual(rec["wx_am"]["basis"], "3시간예보 12시간 요약")
        self.assertEqual(rec["tmin"]["value"], 0)
        self.assertEqual(rec["tmax"]["basis"], "TMX")
        raw.pop("서울#TMN"); raw.pop("서울#TMX")
        self.assertIsNone(self.record(raw)["tmin"])
        self.assertIsNone(self.record(raw)["tmax"])

    def test_three_hour_missing_weather_or_probability_is_not_fabricated(self):
        raw = self.sparse_raw()
        raw["서울#PTY"].pop(self.day+"03")
        raw["서울#POP"].pop(self.day+"15")
        rec = self.record(raw)
        self.assertIsNone(rec["wx_am"])
        self.assertIsNotNone(rec["wx_pm"])
        self.assertIsNone(rec["wx_pm"]["pop"])

    def test_incomplete_hourly_day_cannot_be_downgraded_to_three_hour(self):
        raw = copy.deepcopy(self.raw)
        raw["서울#SKY"].pop(self.day+"01")
        self.assertIsNone(self.record(raw)["wx_am"])
        sparse = self.sparse_raw()
        for values in sparse.values():
            values.pop(self.day+"03", None)
        self.assertIsNone(self.record(sparse)["wx_am"])

    def test_archived_and_published_only_weather_is_repaired_without_changing_values(self):
        doc = fc.normalize_short("2026100105", self.sparse_raw())
        rec = doc["cities"]["서울"][self.day]
        rec["wx_am"] = rec["wx_pm"] = None
        original = copy.deepcopy(doc)
        with tempfile.TemporaryDirectory() as tmp:
            verif, site = Path(tmp)/"verification", Path(tmp)/"site"
            archive = verif/"forecast_compare"/"2026100105-short.json"
            fc.write(archive, doc)
            entries = fc.export(site, verif, archive=True)
            path = site/"forecast_compare"/entries[0]["file"]
            repaired = fc.read(path)
            self.assertEqual(fc.read(archive), repaired)
            self.assertIsNotNone(repaired["cities"]["서울"][self.day]["wx_am"])
            for field in ("hourly", "tmin", "tmax"):
                self.assertEqual(repaired["cities"]["서울"][self.day][field], rec[field])
            archive.unlink()
            fc.write(path, original)
            second = fc.export(site, verif)
            self.assertEqual(fc.read(path), repaired)
            self.assertEqual(second, entries)
            before = path.read_bytes()
            fc.export(site, verif)
            self.assertEqual(path.read_bytes(), before)

    def test_hourly_values_survive_an_incomplete_day_without_daily_extrema(self):
        raw={"서울":{self.day+"15":22},"서울#SKY":{self.day+"15":4},
             "서울#PTY":{self.day+"15":1},"서울#POP":{self.day+"15":80}}
        rec=self.record(raw)
        self.assertIsNone(rec["tmax"])
        self.assertIsNone(rec["wx_pm"])
        self.assertEqual(set(rec["hourly"]),{self.day+"15"})
        self.assertEqual(rec["hourly"][self.day+"15"]["temp"],22)
        self.assertEqual(rec["hourly"][self.day+"15"]["wx"]["key"],"overcast|비")
        self.assertEqual(rec["hourly"][self.day+"15"]["pop"],80)

    def test_hourly_missing_sky_and_zero_temperature_are_distinct(self):
        self.raw["서울"][self.day+"00"]=0
        self.raw["서울#SKY"].pop(self.day+"00")
        hour=self.record()["hourly"][self.day+"00"]
        self.assertEqual(hour["temp"],0)
        self.assertIsNone(hour["wx"])
        self.assertEqual(hour["pop"],0)

    def test_sky_mode_tie_and_rain_match_medium_semantics(self):
        for h in range(6):
            self.raw["서울#SKY"][f"{self.day}{h:02d}"]=4
        self.raw["서울#PTY"][self.day+"03"]=1
        short=self.record()["wx_am"]
        mid=fc.mid_weather("흐리고 비",40)
        self.assertEqual(short["key"],mid["key"])
        self.assertEqual(short["code"],"rain")
        self.assertEqual(fc.mid_weather("구름많고 눈",30)["key"],"partly|눈")
        self.assertIsNone(fc.mid_weather("알 수 없음",0))

    def test_daily_medium_weather_is_not_split_into_half_days(self):
        d=fc.normalize_mid("2026100106",{}, {"11B00000":{"wf8":"맑음","rnSt8":10}})
        rec=d["cities"]["서울"]["20261009"]
        self.assertIsNone(rec["wx_am"])
        self.assertIsNone(rec["wx_pm"])
        self.assertEqual(rec["wx_day"]["code"],"clear")

    def test_partial_mid_temperature_keeps_weather(self):
        d=fc.normalize_mid("2026100106",{}, {"_temperatures":{"서울":{"20261005":{"min":12,"max":24}}},
                                              "11B00000":{"wf4Am":"맑음","wf4Pm":"흐림"}})
        rec=d["cities"]["서울"]["20261005"]
        self.assertEqual(rec["tmax"]["value"],24)
        self.assertIsNotNone(rec["wx_pm"])

    def test_mid_bounds_use_asymmetric_widths_and_never_assume_missing_zero(self):
        temps={"서울":{"20261005":{"min":-3,"max":20,"min_l":2,"min_h":1,"max_l":0,"max_h":3},
                        "20261006":{"min":12,"max":23,"min_l":-999,"min_h":2}}}
        d=fc.normalize_mid("2026100106",temps,{})["cities"]["서울"]
        self.assertEqual(d["20261005"]["tmin"],{"value":-3,"basis":"MID","lower":-5,"upper":-2})
        self.assertEqual(d["20261005"]["tmax"]["lower"],20)
        self.assertEqual(d["20261005"]["tmax"]["upper"],23)
        self.assertIsNone(d["20261006"]["tmin"]["lower"])
        self.assertIsNone(d["20261006"]["tmax"]["upper"])

    def test_additive_archive_upgrade_keeps_center_and_fills_ranges_and_hours(self):
        old={"tmax":{"value":20,"basis":"MID"},"hourly":None}
        new={"tmax":{"value":20,"basis":"MID","lower":18,"upper":23},"hourly":{"2026100200":{"temp":10}}}
        self.assertEqual(fc.merge(old,new),new)
        self.assertEqual(fc.merge(new,old),new)
        self.assertEqual(fc.merge(old,{"tmax":{"value":21,"basis":"MID","lower":19,"upper":24}})["tmax"],old["tmax"])

    def test_evening_bounds_replace_archived_width_interpretation(self):
        issue = "2026112618"
        raw = {"서울": {"20261206": {"min": 1, "max": 8, "min_l": -2, "min_h": 4, "max_l": 5, "max_h": 11}}}
        rec = fc.normalize_mid(issue, raw, {})["cities"]["서울"]["20261206"]
        self.assertEqual((rec["tmin"]["lower"], rec["tmin"]["upper"]), (-2, 4))
        self.assertEqual((rec["tmax"]["lower"], rec["tmax"]["upper"]), (5, 11))
        old = {"tmax": {"basis": "MID", "value": 8, "lower": 3, "upper": 19}}
        self.assertEqual(fc.merge(old, rec)["tmax"], rec["tmax"])

    def test_medium_api_parser_preserves_optional_range_widths(self):
        from kma_midland import temperature_days
        days = temperature_days({"taMin5":10,"taMax5":23,"taMin5Low":2,"taMin5High":1,
                                 "taMax5Low":0,"taMax5High":3,"taMin6":11,"taMax6":24},
                                dt.datetime(2026,10,1,18))
        self.assertEqual(days["20261006"],{"min":10,"max":23,"min_l":2,"min_h":1,"max_l":0,"max_h":3})
        self.assertIsNone(days["20261007"]["min_l"])
        self.assertEqual(set(days),{"20261006","20261007"})

    def test_post_nov26_d8_d10_getmidta_placeholder_zeros_are_dropped_and_wc_upgrades_archive(self):
        import build_site
        import io
        import contextlib
        import kma_midland as midland
        issue = "2026120718"
        # getMidTa emits 0 for taMin{8..10}Low / taMax{8..10}Low even when center is 13 C or -3 C.
        parsed = midland.temperature_days(
            {"taMin5": 2, "taMin5Low": 0, "taMin5High": 3, "taMax5": 9, "taMax5Low": 8, "taMax5High": 10,
             "taMin8": -3, "taMin8Low": 0, "taMin8High": 0, "taMax8": 6, "taMax8Low": 0, "taMax8High": 8,
             "taMin9": 9, "taMin9Low": 0, "taMin9High": 10, "taMax9": 13, "taMax9Low": 0, "taMax9High": 15},
            dt.datetime(2026, 12, 7, 18),
        )
        self.assertEqual((parsed["20261212"]["min_l"], parsed["20261212"]["max_l"]), (0.0, 8.0))
        self.assertIsNone(parsed["20261215"]["min_l"])
        self.assertIsNone(parsed["20261215"]["max_l"])
        self.assertIsNone(parsed["20261216"]["min_l"])
        self.assertIsNone(parsed["20261216"]["max_l"])

        with tempfile.TemporaryDirectory() as tmp:
            verif, site = Path(tmp) / "verification", Path(tmp) / "site"
            legacy_mid = {
                c: {f"202612{12+i:02d}": {"min": 2.0 if i == 4 else 9.0, "max": 13.0,
                                          "min_l": 0.0 if i >= 3 else 7.0, "min_h": 4.0 if i == 4 else 10.0,
                                          "max_l": 0.0 if i >= 3 else 11.0, "max_h": 15.0}
                    for i in range(6)}
                for c in midland.REGS
            }
            fc.write(verif / "midfcst" / f"{issue}.json", legacy_mid)
            # Simulate an already-published snapshot carrying bogus lower=0.0 on D+8..10.
            stale_pub = {
                "schema": 1, "issue": issue, "kind": "mid",
                "cities": {"제주": {"20261216": {
                    "tmin": {"basis": "MID", "value": 2.0, "lower": 0.0, "upper": 4.0, "range_basis": "absolute"},
                    "tmax": {"basis": "MID", "value": 13.0, "lower": 0.0, "upper": 15.0, "range_basis": "absolute"},
                    "wx_am": None, "wx_pm": None, "wx_day": None,
                }}},
            }
            fc.write(verif / "forecast_compare" / f"{issue}-mid.json", stale_pub)
            fc.write(site / "forecast_compare" / "issues" / f"{issue}-mid.json", stale_pub)

            def export_index():
                # Keep the fixed issue inside the 21-day window regardless of the CI date.
                with patch.object(build_site, "VERIF_DIR", str(verif)), patch.object(build_site, "dt", wraps=dt) as clock:
                    clock.date.today.return_value = dt.datetime.strptime(issue, "%Y%m%d%H").date()
                    build_site.export_midfcst(str(site))
                return fc.read(site / "midfcst" / "index.json")

            # Before wc backfill: bogus D+8..10 lower=0 must be stripped from both midfcst/index.json and forecast_compare.
            idx_before = export_index()
            self.assertEqual(idx_before["fcst"][issue]["제주"]["20261216"], [2.0, 13.0, None, 2.0, None, 2.0])
            fc.export(site, verif, archive=True)
            pub_before = fc.read(site / "forecast_compare" / "issues" / f"{issue}-mid.json")
            self.assertIsNone(pub_before["cities"]["제주"]["20261216"]["tmax"]["lower"])
            self.assertIsNone(pub_before["cities"]["제주"]["20261216"]["tmin"]["lower"])

            # --check-only detects missing 'mod' from fct_afs_wc and upgrades all 12 cities cleanly.
            buf = io.StringIO()
            with patch.object(midland, "VERIF_DIR", str(verif)), contextlib.redirect_stdout(buf):
                midland.evening_product("temperature", issue, check_only=True)
            self.assertEqual(buf.getvalue().strip(), "yes")

            def fake_wc(reg, tmfc1, tmfc2, key):
                return [[reg, f"{issue}00", f"202612{12+i:02d}00", "A01", "108", "0",
                         "2" if i == 4 else "9", "13", "0" if i == 4 else "8", "4" if i == 4 else "10", "11", "15"]
                        for i in range(6)]
            with patch.object(midland, "VERIF_DIR", str(verif)), patch.object(midland, "auth_key", return_value="k"), patch.object(midland, "fetch_city", side_effect=fake_wc):
                midland.evening_product("temperature", issue, check_only=False)
                buf2 = io.StringIO()
                with contextlib.redirect_stdout(buf2):
                    midland.evening_product("temperature", issue, check_only=True)
                self.assertEqual(buf2.getvalue().strip(), "no")

            fc.export(site, verif, archive=True)
            pub_after = fc.read(site / "forecast_compare" / "issues" / f"{issue}-mid.json")
            # Genuine 11.0 C lower bound on D+9 and genuine 0.0 C lower bound from fct_afs_wc (mod=A01) are both preserved!
            self.assertEqual(pub_after["cities"]["제주"]["20261216"]["tmax"]["lower"], 11.0)
            self.assertEqual(pub_after["cities"]["제주"]["20261216"]["tmin"]["lower"], 0.0)
            idx_after = export_index()
            self.assertEqual(idx_after["fcst"][issue]["제주"]["20261216"], [2.0, 13.0, 2.0, 2.0, 2.0, 2.0])

    def test_merge_cannot_regress_official_or_filled_weather(self):
        hourly={"tmax":{"value":20,"basis":"TMP24"},"wx_am":None}
        official={"tmax":{"value":22,"basis":"TMX"},"wx_am":{"key":"clear|"}}
        self.assertEqual(fc.merge(hourly,official),official)
        self.assertEqual(fc.merge(official,hourly),official)
        self.assertEqual(fc.merge(official,{"tmax":{"value":23,"basis":"TMX"}}),official)

    def test_export_preserves_old_published_issue_and_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            verif=Path(tmp)/"verification"; site=Path(tmp)/"site"
            fc.write(verif/"kmafcst"/"20261001.json",{"2026100105":self.raw})
            entries=fc.export(site,verif,archive=True)
            self.assertEqual(entries[0]["temperature_cities"],["서울"])
            docpath=site/"forecast_compare"/entries[0]["file"]
            original=docpath.read_bytes()
            (verif/"kmafcst"/"20261001.json").unlink()
            (verif/"forecast_compare"/"2026100105-short.json").unlink()
            second=fc.export(site,verif)
            self.assertEqual(docpath.read_bytes(),original)
            self.assertEqual(entries,second)

    def test_short_api_pagination_does_not_drop_later_forecast_dates(self):
        requests=types.ModuleType("requests")
        def response(hour, val):
            r=Mock()
            r.json.return_value={"response":{"header":{"resultCode":"00"},"body":{
                "totalCount":2,"items":{"item":[{"category":"TMP","fcstDate":"20261002","fcstTime":hour,"fcstValue":val}]}}}}
            return r
        requests.get=Mock(side_effect=[response("0000","10"),response("2300","20")])
        with patch.dict("sys.modules",{"requests":requests,"sslfix":types.ModuleType("sslfix")}):
            spec=importlib.util.spec_from_file_location("vilage_test",Path(__file__).parents[1]/"kma_vilage.py")
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            result=module.fetch(60,127,"2026100105","test-key",retries=1)
        self.assertEqual(result["TMP"],{"2026100200":10.0,"2026100223":20.0})
        self.assertEqual([call.kwargs["params"]["pageNo"] for call in requests.get.call_args_list],[1,2])

    def test_site_build_accepts_mixed_nowcast_timestamp_formats(self):
        import build_site
        now=dt.datetime.now(dt.timezone.utc).replace(minute=0,second=0,microsecond=0)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); out=root/"output"; verif=root/"verification"; site=root/"site"
            latest=out/"nowcast"/"latest"; latest.mkdir(parents=True)
            (latest/"issue.txt").write_text(now.isoformat())
            scores=verif/"nowcast"; scores.mkdir(parents=True)
            rows=["issue_utc,lead_min,method,mae"]
            for stamp in (now.strftime("%Y-%m-%d %H:%M:%S"),
                          (now-dt.timedelta(hours=1)).isoformat(),
                          (now-dt.timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")):
                rows.extend([f"{stamp},60,M0,10",f"{stamp},60,M4,5"])
            rows.extend(["<<<<<<< Updated upstream", "=======", ">>>>>>> Stashed changes", "invalid,60,M4,999",f"{now-dt.timedelta(days=8)},60,M4,999"])
            (scores/"mixed.csv").write_text("\n".join(rows)+"\n")
            with patch.object(build_site,"OUT_DIR",str(out)), patch.object(build_site,"VERIF_DIR",str(verif)):
                result=build_site.copy_nowcast(str(site))
            self.assertEqual(result["skill"],{"60":50.0})
            self.assertEqual(result["n_issues"],3)


if __name__ == "__main__":
    unittest.main()

