"""Mirror the canonical site-data orphan snapshot to an external GitHub Pages repo."""
from __future__ import annotations

import base64
import os
from pathlib import Path
import random
import shlex
import subprocess
import sys
import tempfile
import time

DEFAULT_SOURCE_REMOTE = "origin"
DEFAULT_SOURCE_BRANCH = "site-data"
DEFAULT_TARGET_REPO = "kpx-energy-met/kpx-energy-met.github.io"
DEFAULT_TARGET_BRANCH = "main"
REQUIRED_ROOT_FILES = ("index.html", "app.js", "manifest.json", ".nojekyll")
RETRYABLE_MARKERS = (
    "stale info",
    "cannot lock ref",
    "non-fast-forward",
    "fetch first",
)

# Official GitHub SSH host keys (https://api.github.com/meta).
GITHUB_KNOWN_HOSTS = "\n".join(
    [
        "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl",
        "github.com ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBEmKSENjQEezOmxkZMy7opKgwFB9nkt5YRrYMjNuG5N87uRgg6CLrbo5wAdT/y6v0mKV0U2w0WZ2YB/++Tpockg=",
        "github.com ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQCj7ndNxQowgcQnjshcLrqPEiiphnt+VTTvDP6mHBL9j1aNUkY4Ue1gvwnGLVlOhGeYrnZaMgRK6+PKCUXaDbC7qtbW8gIkhL7aGCsOr/C56SJMy/BCZfxd1nWzAOxSDPgVsmerOBYfNqltV9/hWCqBywINIR+5dIg6JTJ72pcEpEjcYgXkE2YEFXV1JHnsKgbLWNlhScqb2UmyRkQyytRLtL+38TGxkxCflmO+5Z8CSSNY7GidjMIZ7Q4zMjA2n1nGrlTDkzwDCsw+wqFPGQA179cnfGWOWRVruj16z6XyvxvjJwbz0wQZ75XK5tKSb7FNyeIEs4TT4jk+S4dhPeAUC5y+bDYirYgM4GC7uEnztnZyaVWQ7B381AK4Qdrwt51ZqExKbQpTUNn+EjqoTwvqNj4kqx5QUCI0ThS/YkOxJCXmPUWZbhjpCg56i+2aB6CmK2JGhn57K5mj0MNdBXA4/WnwH6XoPWJzK5Nyu2zB3nAZp+S5hpQs+p1vN1/wsjk=",
    ]
) + "\n"


def redact(text: str, secrets: list[str] | tuple[str, ...]) -> str:
    out = text or ""
    for secret in secrets:
        if secret:
            out = out.replace(secret, "***")
    return out


def write_ssh_key(private_key: str, directory: Path) -> Path:
    key_path = Path(directory) / "deploy_key"
    normalized = private_key.replace("\r\n", "\n").strip() + "\n"
    key_path.write_text(normalized, encoding="utf-8")
    os.chmod(key_path, 0o600)
    return key_path


def _run_git(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    secrets: list[str] | tuple[str, ...] = (),
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 and secrets:
        proc = subprocess.CompletedProcess(
            proc.args,
            proc.returncode,
            stdout=redact(proc.stdout, secrets),
            stderr=redact(proc.stderr, secrets),
        )
    return proc


def _fetch_source_sha(
    src_remote: str,
    src_branch: str,
    *,
    cwd: Path | None = None,
    secrets: list[str] | tuple[str, ...] = (),
) -> str:
    # Fetch without --depth=1: site-data is an orphan snapshot and --depth=1 marks it shallow.
    fetch = _run_git(["fetch", "-q", src_remote, src_branch], cwd=cwd, secrets=secrets)
    if fetch.returncode != 0:
        detail = (fetch.stderr or fetch.stdout).strip()
        raise RuntimeError(f"원본 {src_remote}/{src_branch} 조회 실패: {detail}")
    rev = _run_git(["rev-parse", "FETCH_HEAD"], cwd=cwd, secrets=secrets)
    if rev.returncode != 0 or not rev.stdout.strip():
        detail = (rev.stderr or rev.stdout).strip()
        raise RuntimeError(f"FETCH_HEAD 판독 실패: {detail}")
    return rev.stdout.strip()


def _verify_snapshot_complete(
    src_sha: str,
    *,
    cwd: Path | None = None,
    secrets: list[str] | tuple[str, ...] = (),
) -> None:
    ls_res = _run_git(["ls-tree", "--name-only", src_sha], cwd=cwd, secrets=secrets)
    if ls_res.returncode != 0:
        detail = (ls_res.stderr or ls_res.stdout).strip()
        raise RuntimeError(f"[pages-mirror] 스냅샷 트리 조회 실패 ({src_sha[:7]}): {detail}")
    entries = set(ls_res.stdout.splitlines())
    missing = [name for name in REQUIRED_ROOT_FILES if name not in entries]
    if missing:
        raise RuntimeError(
            f"[pages-mirror] 안전 차단: 필수 사이트 루트 파일 누락 ({', '.join(missing)}) "
            "— 불완전 스냅샷 발행을 중단합니다"
        )


def _verify_source_remote_for_external_push(
    src_remote: str,
    *,
    cwd: Path | None = None,
    secrets: list[str] | tuple[str, ...] = (),
) -> None:
    res = _run_git(["remote", "get-url", src_remote], cwd=cwd, secrets=secrets)
    if res.returncode != 0:
        detail = (res.stderr or res.stdout).strip()
        raise RuntimeError(f"[pages-mirror] 원본 원격({src_remote}) 확인 실패: {detail}")
    url = res.stdout.strip()
    if not (url.startswith("https://github.com/") or url.startswith("git@github.com:")):
        raise RuntimeError(
            "[pages-mirror] 안전 차단: 로컬 테스트 저장소에서는 외부 GitHub Pages로 푸시할 수 없습니다"
        )


def _remote_branch_sha(
    target_url: str,
    dst_branch: str,
    *,
    extra_git_args: list[str] | None = None,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    secrets: list[str] | tuple[str, ...] = (),
) -> str:
    ref = f"refs/heads/{dst_branch}"
    cmd = [*(extra_git_args or []), "ls-remote", target_url, ref]
    ls_res = _run_git(cmd, cwd=cwd, env=env, secrets=secrets)
    if ls_res.returncode != 0:
        detail = (ls_res.stderr or ls_res.stdout).strip()
        raise RuntimeError(f"대상 저장소 {ref} 조회 실패: {detail}")
    for line in ls_res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == ref:
            return parts[0]
    return ""


def _mirror_loop(
    *,
    src_remote: str,
    src_branch: str,
    target_url: str,
    dst_branch: str,
    extra_git_args: list[str] | None = None,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    secrets: list[str] | tuple[str, ...] = (),
    attempts: int = 5,
    sleep_fn=time.sleep,
) -> int:
    ref = f"refs/heads/{dst_branch}"
    for attempt in range(1, attempts + 1):
        src_sha = _fetch_source_sha(src_remote, src_branch, cwd=cwd, secrets=secrets)
        _verify_snapshot_complete(src_sha, cwd=cwd, secrets=secrets)
        dst_sha = _remote_branch_sha(
            target_url,
            dst_branch,
            extra_git_args=extra_git_args,
            cwd=cwd,
            env=env,
            secrets=secrets,
        )
        if dst_sha == src_sha:
            print(f"[pages-mirror] 이미 최신 상태 ({dst_branch} {src_sha[:7]})")
            return 0

        push_cmd = [
            *(extra_git_args or []),
            "push",
            "-q",
            f"--force-with-lease={ref}:{dst_sha}",
            target_url,
            f"{src_sha}:{ref}",
        ]
        push_res = _run_git(push_cmd, cwd=cwd, env=env, secrets=secrets)
        if push_res.returncode == 0:
            latest_src = _fetch_source_sha(src_remote, src_branch, cwd=cwd, secrets=secrets)
            if latest_src == src_sha:
                print(
                    f"[pages-mirror] 미러링 완료 ({src_sha[:7]} -> {dst_branch}, 시도 {attempt})"
                )
                return 0
            print(
                f"::warning::[pages-mirror] 푸시 중 {src_branch} 갱신 감지 "
                f"({src_sha[:7]} -> {latest_src[:7]}) — 재시도 {attempt}/{attempts}"
            )
        else:
            detail = (push_res.stderr or push_res.stdout).strip()
            lowered = detail.lower()
            if not any(marker in lowered for marker in RETRYABLE_MARKERS):
                raise RuntimeError(f"[pages-mirror] 푸시 실패: {detail}")
            print(
                f"::warning::[pages-mirror] 대상 브랜치 경합 — 재시도 {attempt}/{attempts}: {detail}"
            )

        if attempt < attempts:
            sleep_fn(random.uniform(2.0, 6.0))

    raise RuntimeError(f"[pages-mirror] 외부 Pages 미러링 실패 ({attempts}회 충돌)")


def mirror_from_env(cwd: Path | str | None = None, *, sleep_fn=time.sleep) -> int:
    work_dir = Path(cwd) if cwd is not None else None
    if os.environ.get("DRY_RUN") == "1":
        print("[pages-mirror] DRY_RUN — 미러링 생략")
        return 0

    src_remote = os.environ.get("PAGES_SOURCE_REMOTE", DEFAULT_SOURCE_REMOTE)
    src_branch = os.environ.get("PAGES_SOURCE_BRANCH", DEFAULT_SOURCE_BRANCH)
    target_repo = os.environ.get("PAGES_TARGET_REPO", DEFAULT_TARGET_REPO)
    dst_branch = os.environ.get("PAGES_TARGET_BRANCH", DEFAULT_TARGET_BRANCH)

    target_url = os.environ.get("PAGES_TARGET_URL", "").strip()
    deploy_key = os.environ.get("PAGES_DEPLOY_KEY", "").strip()
    deploy_token = os.environ.get("PAGES_DEPLOY_TOKEN", "").strip()

    if target_url:
        return _mirror_loop(
            src_remote=src_remote,
            src_branch=src_branch,
            target_url=target_url,
            dst_branch=dst_branch,
            cwd=work_dir,
            sleep_fn=sleep_fn,
        )

    if deploy_key:
        _verify_source_remote_for_external_push(src_remote, cwd=work_dir, secrets=(deploy_key,))
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            key_path = write_ssh_key(deploy_key, tmp_dir)
            known_hosts = tmp_dir / "known_hosts"
            known_hosts.write_text(GITHUB_KNOWN_HOSTS, encoding="utf-8")
            ssh_cmd = " ".join(
                [
                    "ssh",
                    "-i",
                    shlex.quote(str(key_path)),
                    "-o",
                    "IdentitiesOnly=yes",
                    "-o",
                    "StrictHostKeyChecking=yes",
                    "-o",
                    f"UserKnownHostsFile={shlex.quote(str(known_hosts))}",
                    "-o",
                    "BatchMode=yes",
                ]
            )
            env = dict(os.environ, GIT_SSH_COMMAND=ssh_cmd)
            return _mirror_loop(
                src_remote=src_remote,
                src_branch=src_branch,
                target_url=f"git@github.com:{target_repo}.git",
                dst_branch=dst_branch,
                cwd=work_dir,
                env=env,
                secrets=(deploy_key,),
                sleep_fn=sleep_fn,
            )

    if deploy_token:
        basic = base64.b64encode(f"x-access-token:{deploy_token}".encode("utf-8")).decode("ascii")
        _verify_source_remote_for_external_push(
            src_remote, cwd=work_dir, secrets=(deploy_token, basic)
        )
        extra = [
            "-c",
            "http.https://github.com/.extraheader=",
            "-c",
            f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}",
        ]
        return _mirror_loop(
            src_remote=src_remote,
            src_branch=src_branch,
            target_url=f"https://github.com/{target_repo}.git",
            dst_branch=dst_branch,
            extra_git_args=extra,
            cwd=work_dir,
            secrets=(deploy_token, basic),
            sleep_fn=sleep_fn,
        )

    print("::notice::[pages-mirror] PAGES_DEPLOY_KEY / PAGES_DEPLOY_TOKEN 미설정 — 외부 Pages 미러링 건너뜀")
    return 0


if __name__ == "__main__":
    raise SystemExit(mirror_from_env())
