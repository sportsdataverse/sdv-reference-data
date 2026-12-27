"""run_pipeline.sh: one league's stage-10 failure still builds and publishes the rest, then fails the run.

The 2026-11-09 weekly run fetched every league but cfb (CFBD 429), so stage 10 exited 1 and nothing was built,
committed or published: mbb/wbb player_aliases missed that week's 2026-27 NCAA crosswalk.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/run_pipeline.sh"


def _run(
    tmp_path: Path, rcs: dict[str, int], out: list[str] | None = None
) -> tuple[int, list[str]]:
    root = tmp_path / "repo"
    (root / "scripts/pipeline").mkdir(parents=True)
    shutil.copy(SCRIPT, root / "scripts/run_pipeline.sh")
    log = tmp_path / "ran"
    for stage in (
        "10_fetch_sources",
        "20_build_tables",
        "25_commit_raw",
        "30_publish_releases",
    ):
        body = f'#!/usr/bin/env bash\necho {stage} >> "{log.as_posix()}"\nexit {rcs.get(stage, 0)}\n'
        (root / f"scripts/pipeline/{stage}.sh").write_text(body, newline="\n")
    proc = subprocess.run(
        [shutil.which("bash"), (root / "scripts/run_pipeline.sh").as_posix()],
        capture_output=True,
        text=True,
    )
    if out is not None:
        out.append(proc.stdout)
    return proc.returncode, log.read_text().split()


@pytest.mark.parametrize(
    ("rcs", "rc", "ran"),
    [
        (
            {},
            0,
            [
                "10_fetch_sources",
                "20_build_tables",
                "25_commit_raw",
                "30_publish_releases",
            ],
        ),
        # a league's fetch failed: the rest still build and publish, and the run fails
        (
            {"10_fetch_sources": 1},
            1,
            [
                "10_fetch_sources",
                "20_build_tables",
                "25_commit_raw",
                "30_publish_releases",
            ],
        ),
        # ... and when nothing else changed, it stops before publishing, still failing
        (
            {"10_fetch_sources": 1, "25_commit_raw": 3},
            1,
            ["10_fetch_sources", "20_build_tables", "25_commit_raw"],
        ),
        (
            {"25_commit_raw": 3},
            0,
            ["10_fetch_sources", "20_build_tables", "25_commit_raw"],
        ),
        # a build or test failure still stops the run
        ({"20_build_tables": 2}, 2, ["10_fetch_sources", "20_build_tables"]),
    ],
)
def test_stage_flow(
    tmp_path: Path, rcs: dict[str, int], rc: int, ran: list[str]
) -> None:
    assert _run(tmp_path, rcs) == (rc, ran)


def test_nothing_to_publish_says_why_it_passed_or_failed(tmp_path: Path) -> None:
    """sdv-reference-data#8: "nothing to publish" then EXIT=1 read as a false alarm; the failing stage was 10."""
    out: list[str] = []
    assert _run(tmp_path / "ok", {"25_commit_raw": 3}, out)[0] == 0
    assert "nothing to publish: raw/ unchanged upstream, run succeeded" in out[0]
    assert (
        _run(tmp_path / "bad", {"10_fetch_sources": 1, "25_commit_raw": 3}, out)[0] == 1
    )
    assert (
        "nothing to publish, but stage 10 (fetch) failed: run fails with EXIT=1"
        in out[1]
    )


FETCH = Path(__file__).resolve().parents[1] / "scripts/pipeline/10_fetch_sources.sh"

# fake uv: `uv run python -c "...fetch('<league>')"` rewrites the league's snapshots, then cfb fails half way
FAKE_UV = """#!/usr/bin/env bash
l=$(echo "$*" | sed -n "s/.*fetch('\\([a-z_]*\\)').*/\\1/p")
mkdir -p "raw/$l" "raw/player_aliases/$l"
echo new > "raw/$l/groups.csv"
[ "$l" = cfb ] && exit 1
echo new > "raw/player_aliases/$l/ncaa_2027.csv"
"""


def test_failed_league_raw_reverted(tmp_path: Path) -> None:
    """A league whose fetch failed part way keeps its committed raw/; the others keep their refresh."""
    root = tmp_path / "repo"
    (root / "scripts/pipeline").mkdir(parents=True)
    shutil.copy(FETCH, root / "scripts/pipeline/10_fetch_sources.sh")
    for lg in ("cfb", "mbb"):
        (root / f"raw/{lg}").mkdir(parents=True)
        (root / f"raw/{lg}/groups.csv").write_text("old\n")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "init"], check=True)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "uv").write_text(FAKE_UV, newline="\n")
    (bin_ / "uv").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
    }
    proc = subprocess.run(
        [
            shutil.which("bash"),
            (root / "scripts/pipeline/10_fetch_sources.sh").as_posix(),
            "cfb",
            "mbb",
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "fetch failed: cfb" in proc.stdout
    assert (root / "raw/cfb/groups.csv").read_text() == "old\n"
    assert not (root / "raw/player_aliases/cfb").exists()
    assert (root / "raw/mbb/groups.csv").read_text() == "new\n"
    assert (root / "raw/player_aliases/mbb/ncaa_2027.csv").read_text() == "new\n"


COMMIT = Path(__file__).resolve().parents[1] / "scripts/pipeline/25_commit_raw.sh"


def _failing_gate_repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, list[str]]:
    """A repo holding stage 25 and ``files`` committed, plus a `uv` on PATH whose every `uv run pytest` fails."""
    root = tmp_path / "repo"
    (root / "scripts/pipeline").mkdir(parents=True)
    shutil.copy(COMMIT, root / "scripts/pipeline/25_commit_raw.sh")
    for name, text in {**files, ".gitignore": "build/\n"}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "init"], check=True)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "uv").write_text("#!/usr/bin/env bash\nexit 1\n", newline="\n")
    (bin_ / "uv").chmod(0o755)
    return root, git


def _run_commit(tmp_path: Path, root: Path) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
    }
    return subprocess.run(
        [shutil.which("bash"), (root / "scripts/pipeline/25_commit_raw.sh").as_posix()],
        env=env,
        capture_output=True,
        text=True,
    )


def test_failed_test_gate_restores_raw_and_keeps_the_fetch(tmp_path: Path) -> None:
    """Stage 25's pytest gate fails: raw/ goes back to HEAD (so git_pull_cron keeps pulling) and the fetch is kept."""
    root, git = _failing_gate_repo(tmp_path, {"raw/mbb/groups.csv": "old\n"})
    (root / "raw/mbb/groups.csv").write_text("new\n")
    (root / "raw/mbb/extra.csv").write_text("added\n")
    proc = _run_commit(tmp_path, root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert (root / "raw/mbb/groups.csv").read_text() == "old\n"
    assert not (root / "raw/mbb/extra.csv").exists()
    status = subprocess.run(
        [*git, "status", "--porcelain"], capture_output=True, text=True, check=True
    ).stdout
    assert status == "", status
    (kept,) = (root / "build/failed-raw").iterdir()
    assert (kept / "raw/mbb/groups.csv").read_text() == "new\n"
    assert (kept / "raw/mbb/extra.csv").read_text() == "added\n"
    assert (
        subprocess.run(
            [*git, "log", "--oneline"], capture_output=True, text=True
        ).stdout.count("\n")
        == 1
    )


def test_failed_test_gate_restores_raw_when_the_fetch_deleted_a_file(tmp_path: Path) -> None:
    """A deleted tracked file listed last must not end the keep loop non-zero and skip the restore."""
    root, git = _failing_gate_repo(tmp_path, {"raw/mbb/groups.csv": "old\n", "raw/mbb/zz_gone.csv": "gone\n"})
    (root / "raw/mbb/groups.csv").write_text("new\n")
    (root / "raw/mbb/zz_gone.csv").unlink()
    proc = _run_commit(tmp_path, root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "raw/ restored to HEAD" in proc.stderr, proc.stderr
    assert (root / "raw/mbb/zz_gone.csv").read_text() == "gone\n"
    assert subprocess.run([*git, "status", "--porcelain"], capture_output=True, text=True, check=True).stdout == ""


def test_uncommitted_park_outlines_stop_stage_25_before_anything_is_committed(tmp_path: Path) -> None:
    """raw/mlb_park_outlines/ is no league: committed by stage 25 it would stop stage 30 at a missing build/ directory."""
    root, git = _failing_gate_repo(tmp_path, {"raw/mbb/groups.csv": "old\n", "raw/mlb_park_outlines/surveys.csv": "a\n"})
    (root / "raw/mbb/groups.csv").write_text("new\n")
    (root / "raw/mlb_park_outlines/surveys.csv").write_text("b\n")
    proc = _run_commit(tmp_path, root)
    assert proc.returncode == 1 and "land them with a PR" in proc.stderr, proc.stdout + proc.stderr
    assert (root / "raw/mbb/groups.csv").read_text() == "new\n"  # nothing restored, nothing committed
    log = subprocess.run([*git, "log", "--oneline"], capture_output=True, text=True, check=True).stdout
    assert log.count("\n") == 1


def test_a_new_park_outlines_file_is_seen_when_git_hides_untracked_files(tmp_path: Path) -> None:
    root, git = _failing_gate_repo(tmp_path, {"raw/mbb/groups.csv": "old\n"})
    subprocess.run([*git, "config", "status.showUntrackedFiles", "no"], check=True)
    (root / "raw/mlb_park_outlines").mkdir()
    (root / "raw/mlb_park_outlines/surveys.csv").write_text("a\n")
    proc = _run_commit(tmp_path, root)
    assert proc.returncode == 1 and "land them with a PR" in proc.stderr, proc.stdout + proc.stderr
