import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest

import energy_main


class EnergyMainTests(unittest.TestCase):
    def test_weighted_8city_requires_all_eight_cities_and_half_up(self):
        vals = {c: 10.0 for c in energy_main.CITY_ORDER}
        self.assertEqual(energy_main.weighted_8city_1(vals), 10.0)
        vals_missing = dict(vals)
        vals_missing["원주"] = None
        self.assertIsNone(energy_main.weighted_8city_1(vals_missing))

    def test_format_warnings_preliminary_uses_balpyo_and_filters_non_energy(self):
        # 비전력 특보(건조) 및 해제 명령만 있을 때는 배너 완전 숨김(active=False)
        calm = energy_main.format_warnings([
            {"구역": "서울", "종류": "건조", "수준": "주의", "명령": "발표"},
            {"구역": "강릉시산지", "종류": "대설", "수준": "주의", "명령": "해제"},
        ])
        self.assertFalse(calm["active"])
        self.assertEqual(calm["items"], [])

        # 현행 특보 + 예비특보 동시 존재 시 예비특보는 반드시 '발표'로 표기
        active = energy_main.format_warnings([
            {"구역": "고성군산지", "종류": "대설", "수준": "주의", "명령": "발표"},
            {"구역": "인제군산지", "종류": "대설", "수준": "주의", "명령": "변경"},
            {"구역": "강릉시산지", "종류": "대설", "수준": "주의", "명령": "변경"},
            {"구역": "평창군산지", "종류": "대설", "수준": "주의", "명령": "발표"},
            {"구역": "철원군", "종류": "한파", "수준": "경보", "명령": "발표"},
            {"구역": "영덕군", "종류": "강풍", "수준": "예비", "명령": "예비특보 발표"},
        ], "2026-12-15 08:36")
        self.assertTrue(active["active"])
        self.assertTrue(active["severe"])
        kinds = [it["kind"] for it in active["items"]]
        self.assertIn("한파경보 발효", kinds)
        self.assertIn("대설주의보 발효", kinds)
        self.assertIn("강풍예비특보 발표", kinds)
        self.assertTrue(all("예비특보 발효" not in k for k in kinds))
        snow_item = next(it for it in active["items"] if it["kind"] == "대설주의보 발효")
        self.assertIn("외 1곳", snow_item["area"])
        self.assertEqual(snow_item["count"], 4)

    def test_format_warnings_tailors_impact_by_region(self):
        import re
        forbidden = re.compile(r"거점|순부하|추워짐|온난화|온화화|풀림|난방압력|리스크|완화|다운량|상방|하방|예비특보 발효")

        # 1) 강원 산지 대설(상위구역 미기재 포함): 태양광 감소 대신 송배전·풍력 설비 유의
        gw_snow = energy_main.format_warnings([
            {"구역": "고성군산지", "상위구역": "", "종류": "대설", "수준": "주의", "명령": "변경"},
            {"구역": "인제군산지", "상위구역": "", "종류": "대설", "수준": "주의", "명령": "변경"},
            {"구역": "강릉시산지", "상위구역": "", "종류": "대설", "수준": "주의", "명령": "발표"},
        ])
        self.assertIn("강원 산지", gw_snow["impact"])
        self.assertIn("설비 유의", gw_snow["impact"])
        self.assertNotIn("태양광 감소", gw_snow["impact"])

        # 2) 충청·호남 대설: 태양광 감소 유의
        solar_snow = energy_main.format_warnings([
            {"구역": "해남군", "상위구역": "전라남도", "종류": "대설", "수준": "주의", "명령": "발표"},
            {"구역": "태안군", "상위구역": "충청남도", "종류": "대설", "수준": "주의", "명령": "발표"},
        ])
        self.assertIn("충청·호남", solar_snow["impact"])
        self.assertIn("태양광 감소", solar_snow["impact"])

        # 3) 강원 산지 + 호남 동시 대설: 태양광·산지 설비 모두 포함
        mix_snow = energy_main.format_warnings([
            {"구역": "인제군산지", "종류": "대설", "수준": "주의", "명령": "발표"},
            {"구역": "해남군", "상위구역": "전라남도", "종류": "대설", "수준": "주의", "명령": "발표"},
        ])
        self.assertIn("태양광 감소", mix_snow["impact"])
        self.assertIn("설비 유의", mix_snow["impact"])

        # 4) 한파 권역 분기 (강원 단독 vs 수도권·영남)
        gw_cold = energy_main.format_warnings([
            {"구역": "철원군", "종류": "한파", "수준": "경보", "명령": "발표"},
        ])
        self.assertIn("설비 동파", gw_cold["impact"])
        major_cold = energy_main.format_warnings([
            {"구역": "서울동북권", "상위구역": "서울특별시", "종류": "한파", "수준": "경보", "명령": "발표"},
            {"구역": "부산동부", "상위구역": "부산광역시", "종류": "한파", "수준": "주의", "명령": "발표"},
        ])
        self.assertEqual(major_cold["impact"], "조간·석간 난방 총수요 증가 유의")

        # 5) 호우 권역 분기 (강원 vs 호남)
        gw_rain = energy_main.format_warnings([
            {"구역": "속초시평지", "종류": "호우", "수준": "주의", "명령": "발표"},
        ])
        self.assertEqual(gw_rain["impact"], "강원 호우에 따른 송배전·발전설비 운영 유의")
        hn_rain = energy_main.format_warnings([
            {"구역": "나주시", "상위구역": "전라남도", "종류": "호우", "수준": "주의", "명령": "발표"},
        ])
        self.assertEqual(hn_rain["impact"], "호남 강수·운량에 따른 주간 태양광 감소 유의")

        # 6) 강풍 권역 분기 (경북·제주 풍력권 vs 수도권 내륙)
        wind_cluster = energy_main.format_warnings([
            {"구역": "영덕군", "종류": "강풍", "수준": "주의", "명령": "발표"},
            {"구역": "제주도산지", "상위구역": "제주도", "종류": "강풍", "수준": "주의", "명령": "발표"},
        ])
        self.assertEqual(wind_cluster["impact"], "경북·제주 풍력 변동 및 송배전 설비 유의")
        cap_wind = energy_main.format_warnings([
            {"구역": "강화", "상위구역": "인천광역시", "종류": "강풍", "수준": "주의", "명령": "발표"},
        ])
        self.assertEqual(cap_wind["impact"], "수도권 강풍에 따른 송배전·태양광 설비 유의")

        # 7) 경북·제주 산지/도서 단독 대설은 태양광 집중권으로 분류하지 않음
        mtn_snow = energy_main.format_warnings([
            {"구역": "울릉도.독도", "상위구역": "경상북도", "종류": "대설", "수준": "주의", "명령": "발표"},
        ])
        self.assertEqual(mtn_snow["impact"], "산지·도서 적설에 따른 송배전·발전설비 유의")

        for case in (gw_snow, solar_snow, mix_snow, gw_cold, major_cold, gw_rain, hn_rain, wind_cluster, cap_wind, mtn_snow):
            self.assertIsNone(forbidden.search(case["impact"]))

    def test_export_briefing_warnings_now_reads_reg_up_ko(self):
        from unittest import mock
        import export_briefing

        sample_json = json.dumps([
            {
                "REG_UP": "L1020000",
                "REG_UP_KO": "강원도",
                "REG_ID": "L1020310",
                "REG_KO": "고성군산지",
                "WRN": "대설",
                "LVL": "주의",
                "CMD": "변경",
                "TM_EF": "202612150500",
                "TM_FC": "202612150500",
            },
            {
                "REG_UP": "S1200000",
                "REG_UP_KO": "동해",
                "REG_ID": "S1211000",
                "REG_KO": "동해중부앞바다",
                "WRN": "풍랑",
                "LVL": "주의",
                "CMD": "발표",
                "TM_EF": "202612150500",
                "TM_FC": "202612150500",
            },
        ], ensure_ascii=False)
        with mock.patch.object(export_briefing, "_kma_get", return_value=sample_json):
            rows = export_briefing.warnings_now()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["상위구역"], "강원도")
        self.assertEqual(rows[0]["구역코드"], "L1020310")
        self.assertEqual(rows[0]["상위코드"], "L1020000")

    def test_compute_normals_from_samples_matches_tercile_band(self):
        samples = {
            "12-15": {
                "min": [float(x) for x in range(-10, 20)],
                "max": [float(x) for x in range(0, 30)],
            }
        }
        res = energy_main.compute_normals_from_samples(samples)
        self.assertIn("12-15", res)
        self.assertLess(res["12-15"]["min"]["p10"], res["12-15"]["min"]["lower"])
        self.assertLess(res["12-15"]["min"]["lower"], res["12-15"]["min"]["mean"])
        self.assertLess(res["12-15"]["min"]["mean"], res["12-15"]["min"]["upper"])
        self.assertLess(res["12-15"]["min"]["upper"], res["12-15"]["min"]["p90"])

    def test_export_builds_complete_bundle_preserving_morning_min_and_24h_grid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_dir = root / "site"
            verif_dir = root / "verif"
            (site_dir / "briefing").mkdir(parents=True)
            (verif_dir / "obs").mkdir(parents=True)
            (verif_dir / "kmafcst").mkdir(parents=True)
            (verif_dir / "forecast_compare").mkdir(parents=True)
            (verif_dir / "wind_clusters").mkdir(parents=True)

            (site_dir / "briefing" / "latest.json").write_text(
                json.dumps({"generated_kst": "2026-12-15 12:35", "warnings": []}, ensure_ascii=False),
                encoding="utf-8",
            )

            # 07시 공식 보고서(오늘 아침 최저 4.5℃ 포함) 시드
            rep_cities = {
                c: {"min": 4.5, "max": 8.0, "weather": ["흐리고 비", "흐림"], "source": "short", "weather_resolution": "half_day"}
                for c in energy_main.CITY_ORDER
            }
            (site_dir / "energy" / "20261215").mkdir(parents=True)
            (site_dir / "energy" / "20261215" / "report.json").write_text(
                json.dumps({
                    "date": "2026-12-15",
                    "short_issue_kst": "2026121505",
                    "mid_issue_kst": "2026121418",
                    "forecast_table": [
                        {"date": "2026-12-15", "min": 4.5, "max": 8.0, "cities": rep_cities},
                        {"date": "2026-12-16", "min": 2.0, "max": 7.0, "cities": rep_cities},
                    ],
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            # 당일 11시 신규 단기 발표: 오늘(12/15) tmin/wx_am 은 None 이고 tmax 만 9.0℃로 상향, 내일(12/16)은 -1.0/5.0℃로 하향
            cities_11 = {}
            for c in (*energy_main.CITY_ORDER, "제주"):
                cities_11[c] = {
                    "20261215": {
                        "tmin": None,
                        "tmax": {"value": 9.0, "basis": "TMX"},
                        "wx_am": None,
                        "wx_pm": {"label": "맑음", "code": "clear", "key": "clear|"},
                    },
                    "20261216": {
                        "tmin": {"value": -1.0, "basis": "TMN"},
                        "tmax": {"value": 5.0, "basis": "TMX"},
                        "wx_am": {"label": "맑음", "code": "clear", "key": "clear|"},
                        "wx_pm": {"label": "구름많음", "code": "partly", "key": "partly|"},
                    },
                }
            (verif_dir / "forecast_compare" / "2026121511-short.json").write_text(
                json.dumps({"schema": 1, "issue": "2026121511", "kind": "short", "cities": cities_11}, ensure_ascii=False),
                encoding="utf-8",
            )

            # A different land issue, not the village archive, is the authoritative product.
            from energy_runtime.energy_data import LAND_REGS
            (verif_dir / "landfcst").mkdir()
            for issue in ("2026121505","2026121511"):
                data={}
                for city in LAND_REGS:
                    data[city]={}
                    for n in range(4):
                        date=(dt.date(2026,12,15)+dt.timedelta(days=n)).isoformat()
                        data[city][date]={"am":{"temperature":None if n==0 else -1.0,"weather":"맑음"},
                                          "pm":{"temperature":9.0 if n==0 else 5.0,"weather":"맑음" if n==0 else "구름많음"}}
                (verif_dir/"landfcst"/(issue+".json")).write_text(json.dumps({"schema":1,"product":"land","issue":issue,"cities":data}))
            # Deliberately alter the village product; daily values must not follow it.
            for days in cities_11.values():days["20261216"]["tmax"]["value"]=33.0
            (verif_dir/"forecast_compare"/"2026121511-short.json").write_text(json.dumps({"schema":1,"issue":"2026121511","kind":"short","cities":cities_11}))

            # ASOS 관측: 12/15 01시, 24시(=12/16 00시) 및 풍력 대관령(100) 실황
            obs_lines = ["TM,STN,TA,WS,HM,CA_TOT,SS,SI"]
            for c, stn in energy_main.CITY_STN.items():
                obs_lines.append(f"2026-12-15 01:00:00,{stn},5.0,2.0,60,8,,")
                obs_lines.append(f"2026-12-16 00:00:00,{stn},3.0,2.5,65,2,,")
            obs_lines.append("2026-12-15 08:00:00,100,-2.0,9.4,70,5,,")
            (verif_dir / "obs" / "2026-12.csv").write_text("\n".join(obs_lines) + "\n", encoding="utf-8")

            # 단기예보 시간별 캐시 (전일 17시)
            kma_17 = {}
            for c in energy_main.CITY_ORDER:
                kma_17[c] = {"2026121501": 4.0, "2026121600": 2.0}
                kma_17[f"{c}#SKY"] = {"2026121501": 4, "2026121600": 1}
                kma_17[f"{c}#PTY"] = {"2026121501": 0, "2026121600": 0}
                kma_17[f"{c}#POP"] = {"2026121501": 30, "2026121600": 0}
            (verif_dir / "kmafcst" / "20261215.json").write_text(
                json.dumps({"2026121417": kma_17}, ensure_ascii=False),
                encoding="utf-8",
            )

            # 풍력 단지권 단기예보 캐시
            wsd_hours = {f"20261215{h:02d}": 7.0 + (h % 3) for h in range(6, 14)}
            vec_hours = {f"20261215{h:02d}": 315.0 for h in range(6, 14)}
            (verif_dir / "wind_clusters" / "20261215.json").write_text(
                json.dumps({"2026121505": {"평창·대관령": {"WSD": wsd_hours, "VEC": vec_hours}}}, ensure_ascii=False),
                encoding="utf-8",
            )

            out_path = energy_main.export(site_dir, verif_dir=verif_dir, now=dt.datetime(2026, 12, 15, 12, 40))
            bundle = json.loads(out_path.read_text(encoding="utf-8"))

            rep = bundle["reports"]["20261215"]
            self.assertEqual(rep["short_issue"], "2026121511")
            # 오늘(12/15) 아침 최저(4.5)와 오전 개황("흐리고 비")은 보존되고 최고(9.0)·오후 개황("맑음")만 갱신됨
            day0 = rep["rows"][0]
            self.assertEqual(day0["min"], 4.5)
            self.assertEqual(day0["max"], 9.0)
            self.assertEqual(day0["cities"]["서울"]["wx"], ["흐리고 비", "맑음"])
            # 내일(12/16)은 11시 단기 발표값(-1.0 / 5.0)으로 전면 갱신되고 제주 참조도 포함됨
            day1 = rep["rows"][1]
            self.assertEqual(day1["min"], -1.0)
            self.assertEqual(day1["max"], 5.0)
            self.assertIn("제주", day1["cities"])
            self.assertEqual((day1["source"],day1["issue"]),("land","2026121511"))

            # 01~24시 격자 양 끝점(01시 index 0, 24시=익일 00시 index 23) 정확성 확인
            hk = bundle["hourly_kmaf"]
            self.assertEqual(hk["obs"]["전국가중"][0], 5.0)
            self.assertEqual(hk["obs"]["전국가중"][23], 3.0)
            self.assertEqual(hk["fcst"]["2026121417"]["전국가중"][0], 4.0)
            self.assertEqual(hk["fcst"]["2026121417"]["전국가중"][23], 2.0)

            # 풍력 단지권 예보 + 당일 ASOS 실황(obsMax) 결합 확인
            w_day0 = bundle["wind"]["20261215"]["days"]["2026-12-15"]["평창·대관령"]
            self.assertEqual(w_day0["max"], 9.0)
            self.assertEqual(w_day0["dir"], "북서")
            self.assertEqual(w_day0["obsMax"], 9.4)


if __name__ == "__main__":
    unittest.main()
