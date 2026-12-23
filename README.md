# NWP 모델 표출·검증 파이프라인 (ECMWF Open Data + GFS NOMADS)

ECMWF IFS 0.25° 오픈데이터와 GFS 0.25°(NOMADS)를 원본 GRIB으로 직접 받아
한반도 운량·기온을 매일 정량 표출하고, ASOS 실황과 대조하는 오답노트를 쌓는다.

> 개인 연구 프로젝트이며 공공기관 공식 서비스가 아니다. 전부 공개 데이터
> (ECMWF Open Data CC-BY 4.0 — 0.25° 재격자 자료, NOAA GFS, KMA API허브 공공누리)로 구성한다.

## 실측 확정 기록 (2026-08-14, 실 GRIB·실 API 대조)

브리프 2-1절의 미확정 항목을 실환경에서 확인한 결과. **추측이 아니라 실측이다.**

| # | 항목 | 실측 결과 |
|---|---|---|
| 1 | GFS 층별 운량 | 변수명은 TCDC가 아니라 **LCDC/MCDC/HCDC** (grib filter `var_` 파라미터 기준). GRIB 내부는 shortName `lcc/mcc/hcc`, typeOfLevel `lowCloudLayer/middleCloudLayer/highCloudLayer`. **instant와 avg(shortName `avg_lcc` 등) 두 계열 공존** → 판독 시 `stepType=instant` 필수 |
| 1b | GFS 전운량 | shortName `tcc`, typeOfLevel **`atmosphere`**, instant/avg 공존 → instant 사용 |
| 2 | ECMWF 00UTC `tcc` | **제공됨** (2026-08-13 00z data.ecmwf.int index 확인). `ssrd`(누적 일사)도 제공 — ⑤태양광 조인 시 활용 가능 |
| 3 | cartopy 해안선 | (첫 지도 생성 시 기록) |
| 4 | 한글 폰트 | Windows 기본 Malgun Gothic 사용. 기존 코드의 rc() 루프는 미설치 폰트에도 예외를 안 던져 무의미했음 → fontManager 조회로 수정 |
| 5 | GFS 일사 | shortName은 dswrf가 아니라 **`sdswrf`**, **avg만 존재**. 평균 구간은 6h마다 리셋(f003=0-3h, f006=0-6h, f009=6-9h …). GFS TCDC/층별 avg 계열도 동일 구간 체계 |
| + | ASOS 지점 | 서울 108·인천 112·수원 119·강릉 105·대전 133·대구 143·전주 146·광주 156·부산 159·제주 184 (stn_inf 실측). **나주는 ASOS 없음** → 실황 검증 제외 |
| + | Python | 3.14는 eccodes Windows 휠 미제공(cp313까지) → **3.13 venv** 사용 |
| + | SSL | 이 PC는 AVG 안티바이러스가 전 HTTPS를 가로챔 → certifi 실패. `sslfix.py`(truststore)로 OS 인증서 저장소 사용 |
| + | KMA API | 호스트는 `apihub-pub.kma.go.kr`(일반키 기준). 시간자료 31일 초과 요청은 조용한 절단 → 30일 청크+검증 (kma_asos.py) |
| + | GK2A (2026-08-23) | typ05 REST(`/api/typ05/api/GK2A/LE2/{산출물}/{영역}/data·dataList`)도 apihub-pub만 일반키 허용. CLA/KO: 2분 간격·지연 ~8분·0.8MB, 900×900 2km LCC(30/60, 원점 38N/126E, UL=(-899,+899)km). **CA(cloud amount)는 units 빈값이지만 raw×0.01=0~1 비율(×100 필요)** — KIM 운량과 같은 함정. CT(운형)는 야간 미산출. netCDF4 C 라이브러리는 한글 경로 불가 → h5netcdf 엔진 |
| + | KIM pres | sub=pres에 u/v 전층(850·700 포함) 존재하나 스텝당 302MB — 스티어링 바람은 GFS NOMADS 서브셋(fetch_gfs_wind.py, 스텝당 ~0.1MB) 사용 |
| + | KIM NC 격자 조회 (2026-09-16) | 기상청 공지(9/11): **2026-10-01 KIM GRIB 생산 중단**(typ06 nwp_file_down·경량화·GRIB 조회 중단, 지점 조회는 일시중단). 실측으로는 9/15 부터 완결 GRIB 런이 없었다. 대체 = typ01 `nph-kim_nc_xy_txt2`(NetCDF 기반 ASCII 격자, **기관키 필요·일반키 403**, typ06 `_std` 는 기관키도 403). 전구 NE57 1/12° 규칙 격자(x=lon·12+1, y=(lat+90)·12+1), 한반도 181×157 요청당 374KB·0.3~0.7s, hf 1~135 매시·138~288 3h, 최근 180일 런. 변수 t2m/psl/tcld·lcld·mcld·hcld(0~1)/dswrsfc(W/m², 매시)/prec_acc(런 누적 mm, hf0=0)/등압면 hgt·T·u·v·rh. 응답 행은 남→북. `fetch_kim_nc.py` → `data/kim_NE57_{run}.npz`(지상)·`upper_kim_{run}.npz`(상층+동아시아 지상장, 1/4° 추출), 판독은 plot_charts.load_kim_nc / plot_upper.read_fields_npz. 도시 추출의 운량 상자는 **지리적 면적 ~0.75° 고정** 규칙(`city_series._city`: half=int(0.375/dlat) → 0.25° 격자 3×3, 1/12° 격자 9×9)으로 바꿔 옛 계열과 거의 잇는다 — 9/14 00z 런 GRIB 대 NC 대조: 기온 MAE 0.49℃, 전운량 2.3%p(3×3 이면 5.6), 일사 비 1.005(매시값 3장 평균 = 3h 평균 규약 확인), 강수 corr 0.96. 그래도 city_forecast 에 `src=NE57_nc` 를 실어 계열을 구분한다. 로컬 상층 렌더 테스트는 이 PC 의 앱 제어 정책이 venv scipy DLL 을 막아 numpy 대체 모듈로 확인. |

## 산출물 (output/YYYYMMDD/)

| 산출물 | 내용 |
|---|---|
| `maps_ecmwf/`, `maps_gfs/` | 리드타임별 지도 PNG — 2m 기온(등온선 포함), 전운량, **하·중·상층 운량 합성**(GFS/KIM: 하층=주황갈색, 중층=자홍, 상층=청록; 겹침 밝기 유지) |
| `city_forecast.csv` | 11개 도시 × 전체 리드타임 시계열 (기온, 전운량, 층별 운량, 일사). `rep=1`이 대표 5지점(서울·대전·대구·광주·부산). KST 유효시각 병기 |
| `meteograms/` | 대표 5지점 ECMWF vs GFS 기온·전운량 비교 (태양광 피크 11~14 KST 음영) |

## 설치 (Windows, 확정 절차)

```powershell
py -3.13 -m venv .venv          # 3.14는 eccodes 휠 미제공 (실측 확정 기록 참조)
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m cfgrib selfcheck    # "Your system is ready." 확인 후 진행
```

- 한글 폰트: Windows는 Malgun Gothic 기본 탑재라 추가 조치 불요.
  GitHub Actions(Ubuntu) 이행 시 `apt install fonts-nanum` + matplotlib 캐시 삭제.
- `.env` 파일에 `KMA_AUTH_KEY=...` 저장 (커밋 금지, .gitignore 등록됨).
- cartopy 해안선(Natural Earth)은 첫 실행 시 자동 다운로드 확인됨(50m).

## 실행

```powershell
# 수동 실행 (최신 런 자동 탐지)
.venv\Scripts\python fetch_ecmwf.py
.venv\Scripts\python fetch_gfs.py
.venv\Scripts\python plot_charts.py

# 런 지정
.venv\Scripts\python fetch_ecmwf.py --time 12          # 12UTC 런
.venv\Scripts\python fetch_gfs.py --run 20260813 00    # 특정 런

# 오답노트 (예측 vs ASOS 실황)
.venv\Scripts\python verify.py archive                 # 당일 예측 적재
.venv\Scripts\python verify.py score                   # 어제(KST) 채점 + 사례 태깅
.venv\Scripts\python verify.py score --date 2026-08-13 # 특정일 채점
.venv\Scripts\python verify.py report                  # ME/MAE 집계 + MAE 곡선

# ASOS 단독 수신
.venv\Scripts\python kma_asos.py --from 2026-08-10 --to 2026-08-12

# 일일 요약 메일 (②) — 2026-08-28 발송 중단(daily.yml에서 주석 처리).
# 같은 내용을 웹 검증 탭에서 볼 수 있게 되어 껐다. 아래 명령은 수동 실행용으로 남아 있다.
.venv\Scripts\python send_summary.py --dry-run   # summary_mail.html 로 미리보기
.venv\Scripts\python send_summary.py             # 실발송 (배치 마지막 단계에 포함)
```

메일 인증: `.env`에 `GMAIL_ADDR`, `GMAIL_APP_PASSWORD`(앱 비밀번호 — 공백 포함 표시형식
그대로 붙여넣어도 됨), 선택 `MAIL_TO`. 미설정이면 발송만 조용히 건너뛴다.
SMTP 서버 인증서와 호스트 이름은 항상 검증한다. AVG Mail Shield를 사용하는 PC에서
인증서 검증이 실패하면 로컬 신뢰 저장소와 메일 검사 설정을 확인한다.

### Meteogram 탭 제거 및 백업 (2026-10-21)

Meteogram 메뉴·화면·전용 JavaScript/CSS를 제거했습니다. 기존 표출 방식과 설정은
[`backup/meteogram-20261021`](https://github.com/futurist38/nwp-verify/tree/backup/meteogram-20261021)
브랜치에 보존했습니다. [백업 범위·복구 절차](docs/meteogram-backup-20261021.md)를 참고하세요.
`meteo/*.json`과 `export_meteo()`는 ‘오늘’ 요약에서도 사용하는 공통 예측자료이므로 유지합니다.
모델 일사량 수집·도시별 CSV·검증도 유지합니다. 아래 표는 2026-09-06 당시 기능 기록입니다.

### 표출 확장 (2026-09-06)

| 탭 | 추가된 것 | 자료·스크립트 |
|---|---|---|
| NWP | **강수**(3h 누적) 지도 패널, 3모델. 컨트롤을 날짜/모델/변수/런 그룹으로 구분. (일사 지도는 사용자 결정으로 제외 — 일사는 Meteogram·검증에만) | `plot_charts.py` `_read_windows` — EC `ssrd`·`tp`, GFS `DSWRF`·`APCP`, KIM `avg_sdswrf`·`lswp+cwp+snol+snoc` |
| Meteogram | 일사·강수 변수 / **이전 런 띠·선**(최대 4런) / **하늘 띠**(그래프 배경을 y축 3단으로 — 상 EC·중 KIM·하 GFS) / 야간 음영·지금 선 | `build_site.py export_meteo` (아카이브 `verification/forecast`) |
| 예보-관측 | 그래프 배경 2단 — **위 예보 하늘**(SKY·PTY, 강수확률은 마우스) · **아래 실측 하늘**(전운량) · 예보−실측 **오차 면** · **중기예보 섹션**(D+3~10 최고·최저 vs 실측, 1~3일 전 발표 겹침, 예보 범위 막대) | `plot_kmafcst.py`(SKY·PTY·POP 캐시), `kma_midfcst.py` |
| 관측 | **전운량** 지도 · **일최고/일최저 평년편차** 지도 · **위성 일사 하루 적산** 지도 | `plot_obsmap.py VARS`, `tools/build_normals.py`(자체 평년), `gk2a_swrad_daily.py` |
| 검증 | 일별 검증표에 **일사** · 일사 MAE 곡선 | `verify.py`(`win_h` 창 규약), `export_verif_daily` |
| 공통 | 갱신 신선도 배지(머리말) · 자동 재생(▶) · 카드 레이아웃 · 고정 탭 · **'오늘 한눈에' 첫 탭**(도시 카드: 지금 기온·오늘/내일 최고 3모델+기상청·평년편차 색·하늘·모델 합의 신호등) | `site/` |
| NWP 고도별 (2026-09-07) | **지상(해면기압 등압선 4hPa + 2m 기온 + H/L) · 925/850(고도+기온+바람깃) · 700(고도+상대습도+바람깃) · 500(고도+절대와도+바람깃) · 300/200(고도+풍속+바람깃)** — 층별 관례. 기온 세 층은 같은 색축(−25~35℃). 동아시아(100~150E, 20~55N), 6h 간격 +120h. ECMWF·GFS 전 층, KIM 지상만. 지상장에 H/L 중심 표시. **원본 GRIB 은 그림 뒤 삭제**(사용자 결정), 보존 14일 | `fetch_upper.py`(EC pl gh·t + sfc msl·2t ≈ 200MB, GFS 필터 14MB), `plot_upper.py --delete-raw`, manifest `psteps`(패널별 스텝) |

하늘 띠 규칙(공통): 3h 강수 ≥ 0.5mm(6h 창은 1mm) → 강수(하늘색) · 전운량 ≥ 85% → 흐림(진회) ·
55~85% → 구름많음(연회) · 그 외 맑음(흰). 단기예보 SKY 1/3/4, ASOS 전운량 0~5/6~8/9~10 을 같은 네 색에 매핑.

### 브리핑 묶음 (2026-09-08) — `briefing/latest.md`·`latest.json`

그림 대신 **값**을 LLM 에게 주고 분석시키기 위한 파일. `export_briefing.py` 가 build_site 안에서 돌아 daily·hourly 마다
덮어쓴다(과거 불보존). 담는 것: 특보 현황(`wrn_now_data`, 육상만) · 전국 종합 개황 문단(`fct_afs_ds` stn=108, 기압계·
강수 시간대 서술) · 최근 7일 모델 MAE/ME · 층별 일기도 링크(당일 archive) · 도시 11곳 일별 7일(평년·EC/GFS/KIM 최고/최저·
**폭(>5℃ ⚠)**·기상청 단기(하늘·강수확률)·중기·낮운량·강수) · 대표 6지점 상세(24h 관측, **직전 발표 vs 최신 발표 Δ**,
3h 시계열 + 기상청 풍향·풍속, **상층 지점값** 850기온/700습도/500지위고도/300풍속 6h) · 해안 4곳(인천·강릉·부산·제주)
기상청 예보 바람. 원수치만 싣고 보정값은 두지 않는다(사용자 원칙). 약 40KB.
실측: 개황 API 응답은 키에 따옴표가 없는 유사 JSON → 정규식 파싱. 단기예보 캐시에 WSD·VEC 추가(같은 응답, 호출 증가 없음).

**지점 추출 규칙 (2026-09-08 확정 — A/B 채점 결과)** — 로컬 GRIB(EC 10런·GFS 11런·KIM 3런, 8/13~20·9/5~7)과 ASOS 10지점으로
최근접 1점·쌍선형·3×3 평균·3×3 육지가중을 채점. **기온은 최근접**이 최선(EC 1.83 / 쌍선형 1.89 / 3×3 1.81 / 육지가중 2.16 ℃;
육지가중은 강릉 1.39→3.80 — 주변 '육지' 격자가 태백산맥이라 오히려 동해 격자가 해안 도시를 대표), **운량은 3×3 평균**이
MAE −12%(EC 25.5→22.6, GFS 24.2→21.6 %p, ME 불변 = 잡음 감소). → 기온·일사·강수 최근접, 운량(전·층별) 3×3 평균으로 확정.
**2026-09-08 이후 운량 채점은 이전과 기준이 다르다.**

**수신 속도 (2026-09-07 실측, 이 PC)** — `ecmwf_parallel.py` 스텝 병렬 수신. ECMWF 서버는 연결당 ~0.34MB/s 라
순차(라이브러리 기본)로는 300MB 에 15분. 상층 21병렬 1.9MB/s(3분), 본 파일 16병렬 2.0MB/s(225MB 112초), 503 없음.
KIM(API허브)은 스텝 병렬 4 로 원본 2.3→5.9MB/s(25스텝 1.9GB ≈ 5.5분). KIM 의 구조적 한계는 변수·층 필터가 없어
스텝당 76MB 를 다 받아 13MB 만 남기는 것과 상층 pres 파일 302MB/스텝. 일 트래픽 한도는 API허브 마이페이지 확인 필요.

**실측 확정 기록 (2026-09-06)**
- ECMWF 오픈데이터 ENS 에 평균(em)·표준편차(es) 산출물은 **없다** — pf 50멤버만(`Client.latest` 는 통과하나 `retrieve` 가 인덱스 없음으로 실패). `fetch_ens.py` 는 06·15 KST 12스텝(≈400MB)만 받아 도시 통계를 내는 수집기로 **보류 상태**(사용자 결정, 표출·파이프라인 미연결). GFS 는 GEFS 가 평균·스프레드 파일을 따로 제공해 훨씬 싸다 — 재개 시 GEFS 먼저.
- **브라우저 렌더링 시제품 보류**(2026-09-08, 사용자 결정: 아직 이득보다 비용이 큼). `tools/proto/render.html`+`tools/export_grid.py` 는 존치 — 격자값(0.25°, 정수 JSON 14MB/모델·런)을 받아 d3-contour 로 등치선·채움·해안선을 그리고 두 모델을 스와이프로 비교·값 읽기까지 동작 확인(로컬 미리보기). 재개 시 순서: 정수 바이너리+gzip 압축(→2~3MB) → R2 저장 → 별도 페이지 → 라벨 배치·바람깃·KIM·층 확장.
- ECMWF HRES 에 `tp`·`ssrd` 추가 시 런 파일 80MB → **208MB**(수신 시간 2.5배).
- KIM k512 의 `tp` 는 전 스텝 최대 0.02mm 인 **빈 필드**. 강수는 `lswp`(=`ncpcp`)·`cwp`, 눈은 `snol`·`snoc` — 모두 3h 창 누적. `avg_sdswrf` 도 3h 창.
- GFS `APCP` 는 f009 에 (6-9)·(0-9) 창이 공존, f006 은 (0-6) 만 → cfgrib 하이퍼큐브 충돌. eccodes 로 직접 읽어 3h 창으로 재조합.
- 기상청 API허브에 **평년값 API 가 없다**(nrm_*, sts_nrm 등 404). 일자료 `kma_sfcdd3`(1년·전지점 한 호출 8.5MB)로 1991~2020 을 받아 자체 산출(유효 20년 이상 73지점, ±7일 평활).
- 중기예보 기온 `fct_afs_wc.php` 는 apihub-pub 에서 일반키 OK, `tmfc1~tmfc2` 범위 조회 가능(백필 도시당 1회). 10도시 예보구역 코드는 `kma_midfcst.py REGS`.
- GK2A SWRAD KO: `DSR`(uint16 ×0.1 W/m²) 900×900, CLA 와 같은 LCC 격자. netCDF4 는 **윈도우 한글 경로를 못 열어** 메모리 모드로 읽는다.

### 3D 기상장 α·β (2026-12-22, staging)

- **α** (`site/weather-3d.js`): 기존 것. 하·중·상층 운량 3장을 고정 높이의 판으로 그린다.
- **β** (`site/weather-3d-beta.js`): 기압면별 자료를 볼륨으로 그린다. 화면 셋: **KIM국지+GFS 위성보정**(기본) · KIM 국지(중·하층) · GFS 원본. 유선은 지상 부근과 925~300hPa.
- **위성보정** (`cloud_blend.py`, 2026-12-23): 0.25° 칸마다 국지·GFS 구름으로 GK2A 낮 구름 반사도를 예측하고(`models/cloud_blend.json`), 그 두께에 맞춰 기둥 전체에 같은 배율을 곱한다.
  높이와 층별 모양은 모델에서: 중·하층은 국지와 GFS 평균, 440hPa 위는 GFS. 둘 다 구름이 없는 곳에는 만들지 않는다. 국지가 끝나는 48h 뒤로는 GFS 만 보정, 120h 까지.
  교차검증 RMSE 0.144(GFS 만 0.154, 원본 GFS 0.213·국지 0.200). 밤은 낮 보정을 그대로 적용. 다시 학습: `verify_cloud_thickness.py`·`verify_day_night.py` 로 `vct/` 를 모은 뒤 `tools/train_cloud_blend.py`.
- KIM 전구는 2026-12-23 부터 받지 않는다(수신 코드는 `column_grid.py` 에 남아 있음).
  구름 색은 높이(층별: 하층 따뜻한 색·중층 옅은 색·상층 파란색, 경계 680·440hPa / 흰색: 층마다 두꺼울수록 진한 회색), 진하기는 두께. 고도 강조 슬라이더로 한 높이만 볼 수 있다.
- 자료는 `column_grid.py` → `column/{model}_{run}/` (스텝마다 uint8 gzip 하나, 면 순서는 그 폴더의 index.json). 모델마다 최근 2개 날짜의 최신 런만 보관.
- 지금은 `deploy-staging.yml` 에서만 받아 staging 저장소에 싣는다(운영 site-data 는 그대로). GitHub 예약 실행은 main 에서만 되므로
  **staging 자료는 push 나 수동 실행(Run workflow) 때만 갱신된다.** 이미 받은 런은 Actions 캐시에서 가져온다.
- 용량 실측(12-22 00z): GFS 51스텝 2.9MB(수신 27MB·165초), KIM 전구 51스텝 6.5MB(수신 약 763MB·2,040건·247초).
- 층별 구름 변수 실측(기관키, 850hPa): KIM 전구 KIMG/NE57 은 `cld` 만. **지역 KIMR/R030(3km)·국지 KIML/L010(1km)은 `QCLOUD`·`QICE`(kg/kg)·`CLDFRA` 모두 조회된다**
  (이름이 전구와 다르고 대문자, 높이는 `GPH`, 격자는 1km Lambert). 국지는 48h 까지이고 β 에서 쓴다(남한 주변만, 약 2km 로 평균). 구름은 `QCLOUD`+`QICE`+**`QSNOW`**: 눈을 빼면 중층운이 사라진다(모델 중층 운량과 상관 0.05 → 0.72). 상층은 얼음이 매우 적다(운량 80% 이상인 곳도 광학두께 중앙값 0.06). 그래서 450hPa 위는 층별 운량 `CLDFRA` 로 옅게 그린다(층별 최대값이 모델 하·중·상층 운량과 상관 0.98/0.99/0.98). 단일면 `OLR`(대기상단 장파)도 있다: 상층운만 있는 곳은 맑은 곳보다 6.5 W/m² 낮을 뿐이라 모델 복사에서도 얇다(2026-12-22 06UTC 런, 4개 시각). 지역은 아직 쓰지 않는다.
- 상층운 GK2A 검증(2026-12-22, `tools/verify_high_cloud.py`): 겨울 15일·여름 8일 00UTC 런의 +6·12·18·24h 92개 시각, 124.5~130.5E·33~39N, 0.25° 칸. 425hPa 위 구름 면적(겨울/여름) 위성 20/25%, 국지 20/18%, KIM 전구 31/44%, GFS 37/37%.
  칸의 절반 이상을 기준으로 한 포착률은 국지 0.55/0.50, 전구 0.81/0.79, GFS 0.91/0.78, CSI 는 0.39/0.41, 0.45/0.39, 0.47/0.46. 국지 `CLDFRA` 는 얼음+눈 광학두께 0.1 기준(CSI 0.35/0.34)보다 낫다.
  국지 `OLR` 은 GK2A 보다 겨울 +20, 여름 +13 W/m² 높다(위성이 맑은 칸에서는 -1, -9). 위성·국지 모두 상층운이 80% 이상인 칸에서도 +38, +41 → 국지 상층운은 실제보다 투명하다. 위성은 얇은 권운을 놓치므로 전구·GFS 의 과다는 일부만 실제 과다다.
- 낮 구름 두께 GK2A(DCOEW/COT) 검증(2026-12-22, `tools/verify_cloud_thickness.py`): 겨울 15·여름 8·가을 7런, 12KST(여름은 15KST 도) 76개 시각, 0.25° 칸, 구름 반사도 0.15τ/(2+0.15τ) 비교. 평균 위성 0.234, 국지 0.160, KIM 전구 0.189, GFS 0.213.
  공간·시간 상관은 0.72/0.70/0.73 으로 비슷(차이의 95% 구간이 0 을 포함). 확실한 구름(CLD=0) 포착률 0.71/0.82/0.86, 허위 0.20/0.38/0.29. 확실한 하층운 위의 두께: 위성 17, 국지 6, 전구 5, GFS 11 → 세 모델 모두 하층운이 얇다. 봄은 기상청 예보 조회가 최근 180일뿐이라 없다.
- 세 모델 합성 어림(2026-12-23, `tools/verify_blend.py`, 위 76개 시각, 이어진 날짜끼리 묶은 10겹 교차검증, 구름 반사도 RMSE): 원본 GFS 0.213, 셋 단순평균 0.166, GFS 만 보정 0.153, 국지만 보정 0.151, 국지+GFS 0.144, 셋 모두 0.143.
  셋 합성은 GFS 만 보정한 것보다 6.9%(95% 2.5~10.7%) 낫다. 가을은 차이가 없다. 하층운은 여전히 얇다(0.36, 위성 0.47). 30일치라 어림값이다.
- 보정 방법 낮밤 비교(2026-12-23, `tools/verify_day_night.py`, 같은 30런의 낮 76·밤 120 시각, 10겹 교차검증, 0.25° 칸 RMSE). 낮밤 공통 정답은 GK2A 유효 구름량(구름 × 11um 방출률):
  국지+GFS 보정 0.241(낮 0.229/밤 0.248), GFS 만 보정 0.255(0.248/0.260), 국지만 보정 0.271(0.248/0.285), 세 모델 단순평균 0.296(0.301/0.293), GFS 원본 0.352.
  국지를 더한 이득(GFS 만 보정 대비, 95% 구간): 전체 -5.6%(-7.9~-3.3), 육지 낮 -9.4%(-13.7~-4.9), 육지 밤 -2.1%(-5.1~+1.3), 여름 밤·가을 낮 두께는 이득 없음. 육지 낮 두께는 국지만 보정(0.132)과 국지+GFS(0.134)가 같다.
  48시간 이후 GFS 두께(겨울 14시각씩): +51h 원본 0.263 → 보정 0.185, +75h 0.260 → 0.195. 밤 두께는 위성 정답이 없어 확인하지 못했고, 밤의 위성 구름 탐지는 하층운에 약하다.
- 3D β 의 국지는 이 결과에 따라 중·하층(약 6.5km 아래)만 그린다.
- **국지 7~8월 파일은 `QCLOUD` 의 0 이 0.0065536 으로 읽힌다**(1e-7 단위 2바이트 넘침). `column_grid.fix_packed` 가 되돌린다. 10월 이후 확인한 런은 정상.
- 3D β 의 시점·거리·높이 과장은 모델이 아니라 '범위'(남한/한반도 전체)와 '높이'(보통/크게/더 크게, 남한 약 11·28·44배, 기본 크게) 단추로만 정해진다.

### 그림 저장소 Cloudflare R2 (2026-09-08 이관)

Pages 1GB 상한 때문에 지도·상층 그림(`archive/`)은 **R2(무료 10GB)** 에 두고 site-data 에는 JSON·나우캐스트만 남긴다.
`tools/publish_site.sh` 가 `R2_BUCKET` 이 있을 때만 다음을 한다: R2 보존 정리(날짜 폴더명 기준 — `MAX_DAYS` 지나면 폴더째,
`UPPER_MAX_DAYS` 지나면 상층 p925~p200 만. `build_site.py` 로컬 정리와 같은 규칙) → `rclone lsf` 목록 →
`build_site.py` 가 목록+이번 산출로 manifest 생성(`img_base` 기록) → 새 그림 `rclone copy --size-only` → `site_build/archive` 삭제.
비밀값이 없으면 예전처럼 site-data 에 그림을 넣는다. 뷰어는 `manifest.img_base` 접두어로 그림을 찾는다(img 태그뿐이라 CORS 불필요).
**회사망이 r2.dev 를 막는다(2026-09-09 실측: 회사 PC 는 차단 화면, 휴대폰은 정상)** → 최근 창은 site-data(github.io)에도 둔다:
`build_site.LOCAL_DAYS_MAPS`(지도·위성·지상장 sfc, 7일)·`LOCAL_DAYS_UPPER`(925~200 상층, 3일) ≈ 700MB(하루 최대 170MB 실측)로 Pages 1GB 안.
publish_site.sh 는 업로드 뒤 창 밖 파일을 site_build 에서 지우고 창 안에 빠진 것을 R2 에서 채운다(첫 전환·복구 때만 실제 내려받음).
manifest 에 `local_cut {maps, upper}` 를 적고, 뷰어 `IMG(ymd, panel)` 은 그 날짜·패널이 창 안이면 사이트 자체 경로, 아니면 R2 를 쓰며
실패하면(`onerror` → `imgFallback`) 반대쪽을 한 번 더 시도한다. 일반 모델 지도는 Pages·R2 모두 최근 7일이며, 최근 5일은 모든 발표자료, 6~7일째는 날짜별·모델별 최신 발표자료만 보존한다(2026-11-10). 상층 지도 창은 기존대로 유지한다.
버킷 한정 토큰은 버킷 목록 권한이 없어 `no_check_bucket=true` 로 rclone 의 버킷 확인을 끈다.
로컬 끝-끝 시험(2026-09-08·09 통과): `rclone serve s3 <폴더> --auth-key k,s --addr 127.0.0.1:9333` 을 띄우고
`R2_ENDPOINT=http://127.0.0.1:9333 R2_BUCKET=<폴더 안 버킷명> … DRY_RUN=1 SITE_DIR=… tools/publish_site.sh "t" --hourly`.

**설정 절차 (1회)**
0. Cloudflare 대시보드 → **R2 Object Storage** → 처음이면 결제수단(카드/PayPal) 등록을 요구한다 — 무료 한도(저장 10GB, A급 100만·B급 1,000만 요청/월, 송출 무료) 안이면 청구 없음. 여기는 월 1GB 미만·요청 수십만 건.
1. **Create bucket**: 이름 `nwp-verify-img`, Location hint **APAC**, 저장 등급 Standard
2. 버킷 → **Settings → Public Development URL(r2.dev)** → Enable → `https://pub-….r2.dev` 복사.
   r2.dev 는 요청 속도 제한이 있는 개발용 주소라 개인 열람엔 충분하고, Cloudflare 에 둔 도메인이 있으면 Custom Domain 이 낫다(캐시·제한 없음).
3. R2 개요 오른쪽 **Manage R2 API Tokens → Create API token**: 이름 `nwp-verify-actions`, Permissions **Object Read & Write**,
   Specify bucket(s) → 이 버킷만, TTL Forever → Create. 화면에 한 번만 보이는 **Access Key ID · Secret Access Key** 와
   엔드포인트 `https://<계정ID>.r2.cloudflarestorage.com` 의 **계정 ID**(R2 개요 오른쪽에도 있음)를 복사
4. GitHub 등록 — 저장소 폴더에서 gh CLI(값은 프롬프트에 붙여 넣는다. 대화·커밋에 남기지 말 것):
   ```
   gh secret set R2_ACCOUNT_ID
   gh secret set R2_ACCESS_KEY_ID
   gh secret set R2_SECRET_ACCESS_KEY
   gh variable set R2_BUCKET --body nwp-verify-img
   gh variable set R2_PUBLIC_URL --body https://pub-….r2.dev
   ```
5. 확인: `gh workflow run obs-hourly.yml -f force=true` → 로그에 `[publish] R2 목록 …` 과 `archive → R2 업로드 후 site-data 에서 제외` →
   사이트 그림 주소가 r2.dev 로 바뀌면 끝. **첫 실행은 기존 그림 ~650MB(1.3만 장)를 올리느라 5~10분 더 걸린다**(로컬 시험 1분).
   실패해도 `::warning::` 만 내고 그림을 site-data 에 남기니 사이트는 깨지지 않는다.
되돌리기: `R2_BUCKET` 변수를 지우면 다음 발행부터 예전 방식. 단 이미 R2 로 옮긴 그림은 site-data 에 없으므로
`rclone copy r2:<버킷>/archive site_build/archive` 로 내려받아 한 번 발행해야 과거 날짜가 보인다.
로컬 미리보기(DRY_RUN)는 R2 없이 그대로 동작.

### 사이트 발행 방식 (2026-09-06 개편)

두 워크플로(`daily-nwp`, `obs-hourly`)는 **서로 기다리지 않는다**. 예전에는 동시성 그룹을
나눠 써서 시간별 관측 갱신이 daily 전체(기상청 API가 막히는 날 80~100분)를 기다리다
다음 시간분에 밀려 취소됐고, 관측·예보-관측이 2~3시간씩 멈췼다(9/5 실측). 대신:

- `tools/publish_site.sh` — **낙관적 잠금 발행**. 최신 site-data 복원 → 이번 산출 얹기 →
  복원 시점 SHA 를 전제로 `--force-with-lease` push. 그 사이 남이 먼저 발행했으면 거부되고
  처음부터 다시(최대 6회). 로컬 시험은 `DRY_RUN=1 SITE_DIR=<임시폴더>` 로.
- `build_site.py` **무회귀 가드** — 관측·예보-관측 JSON은 배포본보다 *덜 찬* 것으로 덮어쓰지
  않는다(daily 는 시작 시각 관측을 종료 시각에 발행하므로 시간별 갱신을 되돌릴 수 있었다).
  `--hourly` 모드는 daily 소유물(모델 지도·미티오그램·검증·예보변화)에 손대지 않는다.
- daily 는 **2단계 발행** — NWP 지도가 나오는 즉시 1차, 검증·관측 뒤 2차. 단계마다 `timeout`
  과 `plot_fcstdiff.py --max-minutes` 로 한 API 지연이 전체를 잡아먹지 못하게 했다.
- 심장박동 cron 은 gate 가 걸러낸다 — 최근(obs 2h·daily 8h)에 성공한 실행이 있으면 건너뜀.
  GitHub 예약은 4~5시간 늦게 발동하는 일이 잦아 정상 실행과 겹쳤다.

일일 자동화는 Windows 작업 스케줄러에 등록되어 있다 (`run_daily.ps1` 상단 참조):
- `kpx-model-06` 06:10 KST — 대개 ECMWF 전일 12UTC + GFS 당일 18UTC(전일 기준) 런
- `kpx-model-10` 10:30 KST — 당일 00UTC 런 (ECMWF 00Z는 09~10 KST 배포)

## 오답노트 (verification/)

| 경로 | 내용 |
|---|---|
| `forecast/YYYY-MM.csv` | 예측 원수치 적재 (run_utc 월별) |
| `obs/YYYY-MM.csv` | ASOS 실황 (TA·CA_TOT·SS·SI 원값) |
| `scores/YYYY-MM.csv` | 행 단위 fcst·obs·err — 원수치 보존, ME/MAE는 report 시 재계산 |
| `cases/*.md` | 임계 초과일(기온 \|ME\|>3℃, 운량 >40%p) 자동 사례 파일. 원인 분석은 사람이 기입 |
| `scores_summary.csv`, `mae_curve_*.png` | 도시×모델×리드타임 버킷 ME/MAE 집계 |

원칙: 모델 간 발산은 평균·중재하지 않고 그대로 표시한다. 요약 옆에는 항상
원수치를 남긴다. 수집 실패는 추정으로 채우지 않고 누락으로 명시한다.

06:10 KST 실행 기준 ECMWF는 전일 12UTC 런, GFS는 당일 18UTC(전일 기준) 런이
잡히는 경우가 많다. 1차 브리핑에 당일 00UTC 런을 쓰려면 ECMWF 오픈데이터
배포 지연(실시간 대비 약 +2시간, 00UTC 런은 대략 09~10 KST 배포)을 감안해
오전 10시 이후 2차 수신을 걸어두는 것을 권장.

## 자료 특성·주의사항

- **ECMWF 오픈데이터**: 0.25°, 0~144h는 3시간·이후 6시간 간격. `tcc`(전운량)는
  2025-11-20부터 제공되나 런에 따라 없을 수 있음 → 코드가 자동으로 `2t`만으로
  재시도한다. 층별 운량(lcc/mcc/hcc)은 오픈데이터에 없다.
- **GFS/KIM**: 층별 운량(하·중·상)이 모두 있을 때 3층 합성을 그린다. KIM은 NC 격자 자료를 사용한다.
  `DSWRF`(일사)는 순간값이 아니라 **직전 출력시각 이후 평균값**이므로 시간 적분
  시 주의.
- **수치 검증·논문용 원자료로 쓸 때**: ECMWF 오픈데이터는 원해상도(9km)가 아닌
  0.25° 재격자 자료임을 명시할 것.
- NOMADS는 요청 빈도 제한이 있어 스텝 간 0.5초 대기를 넣어두었다. 제한에
  걸리면(HTTP 429/403) 대기 시간을 늘릴 것.
- 방화벽 허용 필요 도메인: `data.ecmwf.int`, `nomads.ncep.noaa.gov`
  (ECMWF 미러 사용 시 `ai4edataeuwest.blob.core.windows.net`(Azure) 또는
  `ecmwf-forecasts.s3...amazonaws.com`(AWS) — `fetch_ecmwf.py --source azure/aws`)

## 커스터마이징

`config.py`에서 영역·도시·리드타임·지도 스텝을 조정한다.
GFS 예측 연장(120h → 384h)은 `GFS_STEPS` 수정 (120h 이후는 3h 간격 유지되나
240h 이후는 12h 간격 파일만 존재하므로 스텝 목록에 반영 필요).

## 예보 비교 탭 (2026-10)

`?tab=compare`에서 저장된 두 기준 시점 A·B를 골라 **같은 대상일**의 기상청 예보를 비교한다.
최고는 빨강, 최저는 파랑이며 A는 점선, B는 실선이다. 오전·오후 개황 변경 구간은 B의 상태로 칠한다:
유지 흰색, 맑음 연한 크림색, 구름많음 옅은 회색, 흐림 중간 회색, 강수 연한 하늘색. 결측·시간 단위 불일치는 빗금.

단기 시간별 상세에서 대상일 또는 전체 단기 구간을 선택하면 TMP·SKY·PTY·POP 원자료를 시간 단위로 확인할 수 있다.
A/B 중 한쪽에만 시간별 자료가 있어도 표시하고, 없는 시각은 보간하지 않는다. 일별 상세 버튼과 대상일이 연결된다.
중기 최고·최저 각각의 하한/상한은 기존 예보-관측 탭과 같은 공식 범위 폭을 사용하며, 세로 막대와 옅은 띠로 표시한다.
중기 범위 표시를 켜고 끌 수 있고, 축에도 하한/상한을 포함한다. 범위가 없으면 0으로 대체하지 않는다.
중기 범위 필드: typ01 `MIN_L/MIN_H/MAX_L/MAX_H`, typ02 `taMin{n}Low/High`, `taMax{n}Low/High`.
원자료 설명: https://apihub.kma.go.kr/apiList.do?seqApi=10&seqApiSub=287

- `forecast_compare.py`: 단기 원캐시 및 중기 기온·개황을 발표별로 정규화. `forecast_compare/index.json`과
  `forecast_compare/issues/{발표}-{short|mid}.json`을 출력한다. 선택된 발표 파일만 브라우저에서 읽는다.
- `kma_midland.py`: 중기 06/18시 개황과, 기존 기온 캐시에 없는 발표의 일 기온을 수신한다.
  지역별 원응답은 `verification/midland/`에 즉시 저장한다. 수신되지 않은 과거 개황은 추정하지 않는다.
- 시간별 작업은 `forecast_compare.py --archive`로 작은 발표별 기록을 `verification/forecast_compare/`에 보관한다.
  일일·시간별 발행 모두 이미 발행된 자료와 합치므로 오래된 checkout이나 부분 수신이 기존 값을 지우지 않는다.
  같은 발표의 비결측 공식 값은 불변으로 다루고, TMP24에서 공식 TMN/TMX로 보강하거나 같은 중심값의 범위·시간별 자료를 추가할 수 있다.
- 단기 공식 TMN/TMX 우선. 없으면 00~23시 **24시간 전체**가 있을 때만 TMP 극값을 사용하고 출처를 표시한다.
  개황은 12시간 전체의 SKY 최빈값(동률이면 더 흐린 쪽)·PTY 종류 요약이다. 중기 일 단위 개황을 반일로 복제하지 않는다.
- 비교 기준 시각은 발표 시각이며 실제 사용자의 열람 기록/과거 수신 시각을 재현하는 기능은 아니다.
  중기 지역 개황과 단기 도시 격자 개황의 공간 범위 차이는 상세 도움말에 표시한다.

검증: `python -m unittest discover -s tests -p 'test_forecast_compare.py'` 및
`node --test tests/forecast_compare.test.cjs`. 시간별 작업에서도 두 검증을 먼저 실행한다.


### 관측 → 위성 (2026-10-02)

페이지 표시명은 **기상정보 분석 플랫폼**. 상단 부제는 두지 않고, 기존 지상관측과 위성을 관측 하위 탭으로 나눈다.
위성은 **RGB 구름강조 / RGB 주야간합성(AI) / 적외 10.5 μm**만 사용한다. 가시 0.64 μm는 보류한다.

- `satellite_catalog.py`: 기상청 날씨누리 영상 목록 JSON에서 시각과 원본 주소만 추출한다. 일일·시간별 발행 때 최대 6시간/181개씩 병합한다. 영상 파일이나 API 인증키를 저장하지 않는다. 목록 수신 실패 시 기존 확인 시각을 유지하며, 다른 산출물의 발행을 막지 않는다.
- `site/satellite.js`: 영상은 브라우저의 `<img>`로 `www.weather.go.kr`에서 직접 받는다. 교차 출처 제한이 있는 목록 API를 브라우저에서 호출하지 않는다. 목록이 오래되거나 없어도 확인된 URL 형식으로 최근 영상을 제한적으로 확인한다. 최신 모드에서는 탭이 보이는 동안 2분마다 재확인한다. 실제 영상을 받은 시각만 관측시각으로 표시한다.
- 최근 1·3·6시간, 2·10분 간격(기본 10분), 재생·이전·다음·최신 이동. 선택한 채널의 다음 2장만 미리 받고, 이미지 참조 캐시는 최대 6장이다. 재생은 로드 완료를 기다리며 끝에서 멈춘다. 결측은 이전 영상을 다른 시각으로 재표시하지 않고 결측으로 표시한다.
- 주야간합성은 원본 제공 파일(900×900 PNG, 확인 샘플 약 1.76MB)이므로 RGB 구름강조 썸네일보다 크다. R2·GitHub에는 영상이 쌓이지 않지만 브라우저 전송량은 발생한다. 원본 URL 규칙·자료 보유기간은 기상청 제공 상태에 의존한다.
- 직접 열기: `?tab=obs&view=satellite`. 위성 갱신은 머리말의 전체 사이트 발행 시각과 별개이며 영상 위에 실제 관측시각과 경과 분을 표시한다.
- 검증: `python -m unittest discover -s tests -p 'test_satellite_catalog.py'`, `node --test tests/satellite.test.cjs`.

### 3층운량 가독성·하단 범례 (2026-10-16)

- `cloud_layers.py`: 감법 합성의 검정 포화를 제거. 층별 운량으로 기준색을 가중 평균하고, 가장 많은 층의 운량으로 색 농도를 정한다. 세 층이 함께 기여하면 가장 적은 층/많은 층의 운량 비율에 따라 초록 강조색으로 부드럽게 전환해, 중층+상층의 보라색 및 하층+상층의 탁한 녹색과 구분한다. 미량의 제3층만으로 색이 급변하지 않는다. 이는 물리적 중첩률이나 전운량 계산식이 아닌 시각적 요약이다. 결측 격자는 회색이며 맑음(흰색)과 구분한다.
- 그림 아래에 하·중·상층 각각의 **0~100% 색상 바**와 **단층·2층·3층 겹침색 범례**를 넣는다. 겹침색 예시는 각 층이 100%인 경우이다. 하층=주황갈색·중층=자홍·상층=청록 계열로 채도를 높이고 흰색 혼합을 줄여 선명하게 표시한다.
- `python plot_charts.py --cloud3-only`는 운량 그림만 생성하고 도시별 예보 CSV·미티오그램을 갱신하지 않는다. 기존 일일 배치의 기본 실행에도 새 합성 방식과 범례가 적용된다.

### 200hPa 자료 운영 중단 (2026-10-16)

- 현재 수치모델 일기도는 **지상·925·850·700·500·300hPa**를 운영한다. 300hPa와 용도가 겹치는 200hPa는 `config.DISABLED_UPPER_LEVELS`로 수집·그림 생성에서 제외한다. ECMWF·GFS·KIM에 공통 적용한다.
- 기존 200hPa PNG/WebP는 다음 사이트 발행부터 site-data와 R2의 날짜별 아카이브에서 정리한다. 다른 고도 및 도시별 수치 JSON은 보존한다. 삭제 실패 시 화면 목록과 복원 대상에서 제외하고 다음 발행에서 다시 정리한다.
- `plot_upper.py`의 200hPa 등고선·풍속 색축·바람깃 및 뷰어 정의는 유지한다. 재개하려면 비활성 목록에서 200을 제거하면 된다. 과거 200hPa 그림은 재생성해야 한다.
- 배포·수집 작업 및 저장소 권한은 변경하지 않는다. 다음 기존 일일 배치에서 새로 생성하는 지도부터 적용되며, 과거 날짜의 이미지는 당시 범례를 유지한다.

### 원주 수신·표출 (2026-10-26)

- 관측은 **원주 ASOS 114**(`verification/obs/stations.csv`: 위도37.33749, 경도127.94659)를 사용한다. 전국 ASOS 수집에 이미 포함된 실제 관측 기록은 그대로 활용하며, 도시별 모델 추출·검증 및 관측/예보-관측/예보 비교 표출에도 원주를 추가한다. 강릉과 다른 도시의 기존 자료는 유지한다.
- 단기예보는 관측소와 비교 위치를 맞추기 위해 ASOS114 좌표를 기상청 공개 변환식으로 변환한 **격자77,122**를 수신한다. 이는 원주시청 대표 행정격자76,122와 구별된다. 행정격자는 [기상청2026-09-30 격자표](https://data.kma.go.kr/community/board/detailBoard.do?bbrdTypeNo=4&bbrdNo=70342)에서 확인했다. 원주 값 대신 인접 도시 값을 쓰지 않는다.
- 중기예보 기온은 **11D10401(원주)**, 개황은 **11D10000(강원영서)**이다. 강릉의 영동 개황11D20000을 대신 쓰지 않는다. 코드는 [기상청 API허브](https://apihub.kma.go.kr/apiList.do?seqApi=10)의 `20260324 동네예보통보문조회서비스_API활용가이드_지점목록.xlsx`로 확인했다.
- 기존 단기 캐시에서 원주가 빠진 발표는 기존 수집 창 안에서 원주 격자만 추가 수신한다. 중기 기온도 기존 `--days` 범위 내에서 API가 실제 반환한 새 도시만 기존 발표에 추가하며, 이미 저장된 다른 도시 값은 덮어쓰지 않는다. 원주만 미수신인 경우 기존10도시의 신규 발표 저장을 막지 않고 원주는 결측으로 남겨 다음 수집에서 보충한다(기존10도시 중 누락은 종전처럼 저장 대기). `kma_midland.py`는 동일한 원주 기온·개황 코드 목록을 사용해 기존 파일에 빠진 원주를 수신한다. 과거 예보를 추정하거나 수집 기간을 늘려 백필하지 않으며 미수신 값은 빈칸/null로 남긴다. 새 모델 예보는 다음 정규 모델 수집부터 원주 좌표에서 추출된다.
- 개요의 변화는 같은 유효시각에 대한 **직전 저장 발표**와 비교하고 발표시각/결측을 표시한다. 상세 예보 비교의 기본값(전일 같은 발표시각)은 유지한다.
- 회귀 검사: `python -m unittest discover -s tests -p 'test_wonju.py'` — 지점·격자, 캐시 추가 수신, 실패 시 결측 유지, 실제 관측/미수신 예보 구분, 중기 기존 자료 보존.


### 12도시 공통 자료·화면 (2026-10-29)

- 표출 순서는 **서울·인천·수원·원주·강릉·대전·청주·전주·광주·대구·부산·제주**이며 `config.DISPLAY_CITIES`를 단기/중기/모델 JSON·관측 메타데이터·manifest가 공유한다. 강릉은 참조 표시를 유지한다. 기존 모델 전용 나주 추출은 유지하되 12도시 화면에는 포함하지 않는다.
- 신규 단기 수신은 관측 비교 위치를 맞춘 **수원 ASOS119 → 격자60,120**, **청주 ASOS131 → 68,107**, **전주 ASOS146 → 63,89**이다. ASOS 좌표는 기존 `verification/obs/stations.csv`와 [기상청 관측지점 안내](https://minwon.kma.go.kr/main/obvStn.do)를 대조했다. 전주63,89는 시청 대표격자63,90과 다르며, 청주는 서청주181이 아닌131이다. 기존 다른 도시의 격자는 변경하지 않는다.
- 중기 청주 기온은 **11C10301**, 개황은 **11C10000(충청북도)**이다. 수원11B20601/11B00000, 전주11F10201/11F10000도 [기상청 API허브](https://apihub.kma.go.kr/apiList.do?seqApi=10)의 `20260324 동네예보통보문조회서비스_API활용가이드_지점목록.xlsx`에서 확인했다. 중기 수신의 기존10도시 완전성 기준은 그대로 두어 원주·청주 지연이 다른 도시의 저장을 막지 않는다.
- 전국 ASOS 수집에는 신규3도시의 실제 관측이 이미 포함되어 있다. 새 단기/중기 도시는 **기존 정상 수집 창 안에서 실제 수신된 같은 발표만** 추가한다. 수집 기간 확대·과거 일괄 백필·아카이브 삭제는 하지 않는다. 도시별 미수신 값은 null/빈 자료로 내보내고 다른 도시·시각·오래된 발표로 채우지 않는다. 모델 청주 추출은 다음 정규 모델 수집부터 반영된다.
- 오늘·예보 비교의 기본값은 **최신 단기 발표 ↔ 바로 직전 저장 단기 발표**이다(위 10월26일 기본값 기록을 대체). 선택 시각이 같을 때만 변화량을 내며, 관측은 모든 도시가 하나의 최신 시각을 사용한다. 예보−관측은 같은 유효시각의 값만 뺀다. 과거 날짜·A/B·어제/금요일 바로가기 및 모델 도구는 유지하고, 중기 1~3일 전 선은 선택한 경우에만 함께 표시한다.
- 지도는 뷰포트701px 이상에서 실제 지점 가까이에 충돌 없는 카드·짧은 연결선을 두고, 700px 이하에서는 6+6 양옆 배치로 가로 스크롤 없이 표시한다. 서울 카드는 북쪽, 인천 카드는 서쪽에 배치하며 창 크기 변경 시 같은 자료로 재배치한다.
- 회귀 검사: `python -m unittest discover -s tests -p 'test_wonju.py'`에 12도시 순서, 공식 매핑, 실제 격자 수신·재사용, 기존 중기 저장 기준, 결측 유지, 관측 지점 보존, manifest·비교 아카이브 검증을 포함한다.
