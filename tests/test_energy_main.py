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
