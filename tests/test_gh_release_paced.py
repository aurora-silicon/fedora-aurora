"""scripts/gh-release-paced: a release is uploaded as a draft in batches, a secondary
rate limit is retried, a rerun resumes a half-uploaded draft, and a published tag is refused."""
import os
import pathlib
import stat
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "gh-release-paced"

# a fake gh keeping one release in $S: exists, draft (true/false), assets/; the upload
# numbered $FAIL_UPLOAD fails once with GitHub's secondary rate limit after storing one file
FAKE = r"""#!/bin/bash
S=$FAKE_DIR; mkdir -p "$S/assets"
case "$1 $2" in
"release view") [ -e "$S/exists" ] || { echo "release not found" >&2; exit 1; }
  if [[ " $* " == *" isDraft "* ]]; then cat "$S/draft"; else ls "$S/assets"; fi ;;
"release create") touch "$S/exists"; echo true > "$S/draft" ;;
"release upload") n=$(cat "$S/uploads" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$S/uploads"
  for a in "$@"; do [ -f "$a" ] && { cp "$a" "$S/assets/"; [ "$n" = "${FAIL_UPLOAD:-0}" ] && [ ! -e "$S/failed" ] && {
    touch "$S/failed"; echo "HTTP 403: You have exceeded a secondary rate limit" >&2; exit 1; }; }; done; exit 0 ;;
"release edit") echo false > "$S/draft" ;;
*) echo "unexpected $*" >&2; exit 2 ;;
esac
"""


class GhReleasePaced(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(f"{self.d}/bin")
        gh = pathlib.Path(f"{self.d}/bin/gh")
        gh.write_text(FAKE)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.src = pathlib.Path(f"{self.d}/src")
        self.src.mkdir()
        for i in range(23):
            (self.src / f"f{i:02d}.rpm").write_text(str(i))
        self.state = pathlib.Path(f"{self.d}/state")

    def run_it(self, **extra):
        env = dict(os.environ, PATH=f"{self.d}/bin:" + os.environ["PATH"], FAKE_DIR=str(self.state),
                   GH_RETRY_DELAY="0", BATCH="5", PAUSE="0", GITHUB_REPOSITORY="x/y", GITHUB_SHA="abc", **extra)
        return subprocess.run([str(SCRIPT), "t1", str(self.src), "title", "notes"], env=env,
                              capture_output=True, text=True)

    def assets(self):
        return sorted(p.name for p in (self.state / "assets").iterdir())

    def test_uploads_in_batches_and_publishes(self):
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.assets(), sorted(p.name for p in self.src.iterdir()))
        self.assertEqual((self.state / "draft").read_text().strip(), "false")
        self.assertEqual((self.state / "uploads").read_text().strip(), "5")

    def test_a_secondary_rate_limit_is_retried(self):
        r = self.run_it(FAIL_UPLOAD="2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("secondary rate limit", r.stderr)
        self.assertEqual(len(self.assets()), 23)

    def test_a_rerun_resumes_a_half_uploaded_draft(self):
        (self.state / "assets").mkdir(parents=True)
        (self.state / "exists").touch()
        (self.state / "draft").write_text("true\n")
        for p in sorted(self.src.iterdir())[:12]:
            (self.state / "assets" / p.name).write_text(p.read_text())
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("resuming draft t1", r.stdout)
        self.assertEqual(len(self.assets()), 23)
        self.assertEqual((self.state / "uploads").read_text().strip(), "3")

    def test_a_published_release_is_refused(self):
        (self.state / "assets").mkdir(parents=True)
        (self.state / "exists").touch()
        (self.state / "draft").write_text("false\n")
        r = self.run_it()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already published", r.stderr)


if __name__ == "__main__":
    unittest.main()
