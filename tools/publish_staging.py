"""Overlay staging assets on the latest site-data snapshot and publish a root commit."""
from __future__ import annotations

import argparse
import base64
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile

if __package__:
    from .mirror_pages import (
        DEFAULT_TARGET_REPO as PRODUCTION_REPO, GITHUB_KNOWN_HOSTS,
        _remote_branch_sha, _run_git, _verify_snapshot_complete, write_ssh_key,
    )
else:
    from mirror_pages import (
        DEFAULT_TARGET_REPO as PRODUCTION_REPO, GITHUB_KNOWN_HOSTS,
        _remote_branch_sha, _run_git, _verify_snapshot_complete, write_ssh_key,
    )

DEFAULT_STAGING_REPO = "futurist38/nwp-verify-staging"
FORBIDDEN_REPOS = frozenset({PRODUCTION_REPO.lower(), "futurist38/nwp-verify"})
FORBIDDEN_BRANCHES = frozenset({"site-data"})
STATIC_EXTENSIONS = {".html", ".js", ".css", ".json", ".png", ".svg", ".txt"}
ROBOTS_TAG = '<meta name="robots" content="noindex, nofollow">'
ROBOTS_META = re.compile(r"""<meta\b(?=[^>]*\sname\s*=\s*(?:"robots"|'robots'|robots(?=\s|/?>)))[^>]*>""", re.I)
STAGING_PILL = (
    '<span class="staging-pill" style="display:inline-block;margin-left:8px;padding:2px 8px;'
    'border-radius:999px;font-size:11px;font-weight:800;background:#fef3c7;color:#92400e;'
    'border:1px solid #f59e0b;vertical-align:middle">TEST · 스테이징</span>'
)


def _parse_repo_slug(url: str) -> str | None:
    m = re.search(r"[:/]([a-zA-Z0-9][a-zA-Z0-9-]*/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*?)(?:\.git)?/?$", url.strip())
    return m.group(1).lower() if m else None


def validate_target_repo(
    target: str,
    *,
    cwd: Path | None = None,
    target_branch: str | None = None,
) -> str:
    normalized = target.lower()
    blocked = set(FORBIDDEN_REPOS)
    gh_repo = os.environ.get("GITHUB_REPOSITORY", "").strip().lower()
    if gh_repo:
        blocked.add(gh_repo)
    if cwd is not None and cwd.exists():
        res = _run_git(["remote", "get-url", "origin"], cwd=cwd)
        if res.returncode == 0:
            slug = _parse_repo_slug(res.stdout)
            if slug:
                blocked.add(slug)
    if "kpx-energy-met" in normalized or normalized in blocked:
        raise RuntimeError("[staging] 운영·원본 레포 배포 차단")
    if target_branch and target_branch.strip().lower() in FORBIDDEN_BRANCHES:
        raise RuntimeError("[staging] site-data 브랜치로의 스테이징 배포 차단")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]*/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", target):
        raise RuntimeError("[staging] STAGING_TARGET_REPO는 owner/repo 형식이어야 합니다")
    return target


def _git(args, cwd, *, env=None, secrets=()) -> str:
    result = _run_git(args, cwd=cwd, env=env, secrets=secrets)
    if result.returncode:
        raise RuntimeError(f"[staging] Git 명령 실패: {(result.stderr or result.stdout).strip()}")
    return result.stdout.strip()


def _archive_member(member, destination):
    if not (member.isfile() or member.isdir()) or any(
        part.lower() == ".git" for part in Path(member.name).parts
    ):
        raise RuntimeError("[staging] 스냅샷에 일반 파일·디렉터리 이외 항목이 포함되어 있습니다")
    return tarfile.data_filter(member, destination)


def _mark_staging(path: Path) -> None:
    html = path.read_text(encoding="utf-8")
    html, robots_count = ROBOTS_META.subn(ROBOTS_TAG, html)
    if not robots_count:
        html, head_count = re.subn(r"</head\s*>", lambda m: f"{ROBOTS_TAG}\n{m[0]}", html, count=1, flags=re.I)
        if not head_count:
            raise RuntimeError("[staging] index.html에 head가 없습니다")
    if STAGING_PILL not in html:
        html, title_count = re.subn(
            r"(<h1\b[^>]*>\s*에너지기상정보 플랫폼\s*)(</h1\s*>)",
            lambda m: m[1] + STAGING_PILL + m[2], html, count=1, flags=re.I,
        )
        if not title_count:
            html, pill_count = re.subn(
                r"""<[\w-]+\b[^>]*\bid\s*=\s*["']freshPill["'][^>]*>""",
                lambda m: STAGING_PILL + m[0], html, count=1,
            )
            if not pill_count:
                raise RuntimeError("[staging] index.html에 배지 삽입 위치가 없습니다")
    path.write_text(html, encoding="utf-8")


def build_snapshot(repo: Path, destination: Path, *, secrets=()) -> str:
    """Extract a fresh origin/site-data snapshot and overlay the flat site asset directory."""
    ref = "refs/remotes/origin/site-data"
    _git(["fetch", "-q", "origin", f"+refs/heads/site-data:{ref}"], repo, secrets=secrets)
    source = _git(["rev-parse", "--verify", ref], repo, secrets=secrets)
    _verify_snapshot_complete(source, cwd=repo, secrets=secrets)
    destination.mkdir()
    with tempfile.TemporaryDirectory(prefix="staging-archive-") as tmp:
        archive = Path(tmp) / "site-data.tar"
        _git(["archive", "--format=tar", "-o", str(archive), source], repo, secrets=secrets)
        with tarfile.open(archive) as snapshot:
            snapshot.extractall(destination, filter=_archive_member)

    for asset in (repo / "site").iterdir():
        if asset.name.lower() == "manifest.json" or asset.suffix.lower() not in STATIC_EXTENSIONS:
            continue
        if asset.is_file() and not asset.is_symlink():
            target = destination / asset.name
            if target.is_dir():
                raise RuntimeError(f"[staging] 정적 자산과 스냅샷 디렉터리 이름 충돌: {asset.name}")
            shutil.copy2(asset, target)
    _mark_staging(destination / "index.html")
    return source


def add_columns(column_dir: Path, snapshot: Path) -> bool:
    """3D 기상장 β 층별 격자(column_grid.py 산출)를 스냅샷에 넣는다. 자료가 없으면 탭이 안내문을 보여준다."""
    index = column_dir / "index.json"
    if not index.is_file():
        print("::warning::[staging] 층별 격자 없음 — 3D 기상장 β 는 자료 없이 배포")
        return False
    target = snapshot / "column"
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(column_dir, target, ignore=shutil.ignore_patterns(".*"))
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
    print(f"[staging] 층별 격자 {size / 1e6:.1f} MB 포함")
    return True


def _push_snapshot(snapshot, temp, repo, branch, source, key, token, basic):
    # Keep the publishing repository isolated from the source checkout and Git URL rewrites.
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env.pop("STAGING_DEPLOY_KEY", None)
    env.pop("STAGING_DEPLOY_TOKEN", None)
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
        GIT_AUTHOR_NAME="nwp-staging-bot", GIT_AUTHOR_EMAIL="actions@users.noreply.github.com",
        GIT_COMMITTER_NAME="nwp-staging-bot", GIT_COMMITTER_EMAIL="actions@users.noreply.github.com",
    )
    if key:
        key_path = write_ssh_key(key, temp)
        known_hosts = temp / "known_hosts"
        known_hosts.write_text(GITHUB_KNOWN_HOSTS, encoding="utf-8")
        env["GIT_SSH_COMMAND"] = shlex.join([
            "ssh", "-F", os.devnull, "-i", str(key_path), "-o", "IdentitiesOnly=yes",
            "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={known_hosts}",
            "-o", "BatchMode=yes",
        ])
        target = f"git@github.com:{repo}.git"
    else:
        env.update(
            GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
            GIT_CONFIG_VALUE_0=f"AUTHORIZATION: basic {basic}",
        )
        target = f"https://github.com/{repo}.git"
    secrets = (key, token, basic)
    ref = f"refs/heads/{branch}"
    _git(["check-ref-format", ref], snapshot, env=env, secrets=secrets)
    _git(["init", "-q", "--template="], snapshot, env=env, secrets=secrets)
    _git(["add", "-f", "--", "."], snapshot, env=env, secrets=secrets)
    tree = _git(["write-tree"], snapshot, env=env, secrets=secrets)
    commit = _git(["commit-tree", tree, "-m", f"Staging site-data {source}"], snapshot, env=env, secrets=secrets)
    previous = _remote_branch_sha(target, branch, cwd=snapshot, env=env, secrets=secrets)
    _git(["push", "-q", f"--force-with-lease={ref}:{previous}", target, f"{commit}:{ref}"],
         snapshot, env=env, secrets=secrets)
    print(f"[staging] 배포 완료 ({commit[:7]})")


def _write_staging_pv_forecast(repo: Path, snapshot: Path) -> bool:
    """스테이징 전용 태양광 발전량 예측·백테스트 JSON을 스냅샷에 싣는다."""
    model_path = repo / "models" / "pv_forecast.json"
    if not model_path.is_file():
        return False
    try:
        import json
        if str(repo) not in sys.path:
            sys.path.insert(0, str(repo))
        import energy_main
        if energy_main.copy_krsi_history(snapshot, repo / "verification"):
            print("[staging] K-RSI 이력 포함")
        today = energy_main.now_kst().date()
        payload = None
        # staging 브랜치의 verification/* 가 오래됐을 수 있으므로 origin/main 최신 검증 자료를 우선 사용
        with tempfile.TemporaryDirectory(prefix="pv-fcst-") as tmp_fc:
            res = _run_git(["fetch", "-q", "origin", "main"], cwd=repo)
            if res.returncode == 0:
                want = [
                    "verification/forecast",
                    "verification/kim_solar_1h",
                    "verification/kmafcst",
                    "verification/ppabtm",
                    "verification/sukub",
                    "verification/obs",
                    "verification/ens",
                ]
                ls = _run_git(["ls-tree", "-d", "--name-only", "FETCH_HEAD", *want], cwd=repo)
                existing_dirs = [p for p in ls.stdout.splitlines() if p.strip()] if ls.returncode == 0 else []
                if "verification/forecast" in existing_dirs:
                    tar_p = Path(tmp_fc) / "fc.tar"
                    arc = _run_git(["archive", "--format=tar", "-o", str(tar_p), "FETCH_HEAD", *existing_dirs], cwd=repo)
                    if arc.returncode == 0 and tar_p.is_file():
                        with tarfile.open(tar_p) as tf:
                            tf.extractall(Path(tmp_fc), filter=_archive_member)
                        fresh = energy_main.build_pv_forecast(Path(tmp_fc) / "verification", today, model_path=model_path)
                        if fresh and fresh.get("hourly"):
                            payload = fresh
        if not payload or not payload.get("hourly"):
            payload = energy_main.build_pv_forecast(repo / "verification", today, model_path=model_path)
        if not payload:
            return False
        dest = snapshot / "energy_main" / "pv_forecast.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        latest_p = snapshot / "energy_main" / "latest.json"
        if latest_p.is_file():
            try:
                latest_doc = json.loads(latest_p.read_text(encoding="utf-8"))
                if isinstance(latest_doc, dict):
                    latest_doc["pv_forecast"] = payload
                    latest_p.write_text(json.dumps(latest_doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            except (OSError, ValueError):
                pass
        print(f"[staging] 태양광 발전량 예측·백테스트 포함 (시간 {len(payload.get('hourly') or [])}h)")
        return True
    except Exception as exc:
        print(f"::warning::[staging] 태양광 예측 JSON 생성 생략: {exc}")
        return False


def publish_from_env(repo: Path, *, out_dir: Path | None = None, verif_dir: Path | None = None,
                     column_dir: Path | None = None) -> int:
    branch = os.environ.get("STAGING_TARGET_BRANCH", "").strip() or "main"
    target = validate_target_repo(
        os.environ.get("STAGING_TARGET_REPO", "").strip() or DEFAULT_STAGING_REPO,
        cwd=repo,
        target_branch=branch,
    )
    key = os.environ.get("STAGING_DEPLOY_KEY", "").strip()
    token = os.environ.get("STAGING_DEPLOY_TOKEN", "").strip()
    if out_dir is None and not (key or token):
        print("::notice::[staging] STAGING_DEPLOY_KEY / STAGING_DEPLOY_TOKEN 미설정 — 배포 생략")
        return 0
    if out_dir is not None:
        out_dir = out_dir.resolve()
        if out_dir.exists() and (not out_dir.is_dir() or any(out_dir.iterdir())):
            raise RuntimeError("[staging] --out-dir는 비어 있거나 존재하지 않는 디렉터리여야 합니다")

    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode() if token else ""
    with tempfile.TemporaryDirectory(prefix="publish-staging-") as tmp:
        temp = Path(tmp)
        snapshot = temp / "snapshot"
        source = build_snapshot(repo, snapshot, secrets=(key, token, basic))
        if verif_dir is not None:
            subprocess.run([
                sys.executable, str(repo / "energy_main.py"), "--export",
                "--site-dir", str(snapshot), "--verif-dir", str(verif_dir.resolve()),
            ], cwd=repo, check=True)
        else:
            _write_staging_pv_forecast(repo, snapshot)
        if column_dir is not None:
            add_columns(column_dir.resolve(), snapshot)
        if out_dir is not None:
            shutil.copytree(snapshot, out_dir, dirs_exist_ok=True)
        else:
            _push_snapshot(snapshot, temp, target, branch, source, key, token, basic)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, help="배포 없이 로컬 스냅샷 생성")
    parser.add_argument("--backend-verif-dir", type=Path, help="선택적 에너지 번들 재생성용 검증 자료")
    parser.add_argument("--column-dir", type=Path, help="3D 기상장 β 층별 격자 폴더 (column_grid.py --out)")
    args = parser.parse_args()
    return publish_from_env(Path(__file__).resolve().parents[1], out_dir=args.out_dir, verif_dir=args.backend_verif_dir,
                            column_dir=args.column_dir)


if __name__ == "__main__":
    raise SystemExit(main())
