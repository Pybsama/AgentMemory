# Why did we remove Redis?

[Watch the 21-second demo](assets/git-intelligence.mp4) · [Animated walkthrough](assets/git-intelligence.gif) · [Git Intelligence guide](git-history-intelligence.md)

Recreate three commits in a disposable repository. The program uses the installed 0.3.1 CLI, a temporary SQLite file outside the worktree and a synthetic author. You need Python 3.12+, Git and [uv](https://docs.astral.sh/uv/). No Redis server, model or agent account is needed.

```sh
uv tool install agentmemory-local==0.3.1
```

Save this as `redis_demo.py` outside your project. Run `python redis_demo.py` for a terminal-only check or `python redis_demo.py --dashboard` for the interactive version. Everything created inside the temporary directory is removed when the program exits.

```python
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

with TemporaryDirectory() as folder:
    base = Path(folder).resolve()
    project = base / "atlas-api"
    project.mkdir()
    db = base / "demo.sqlite3"
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GIT_", "AGENTMEMORY_"))}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               HOME=str(base), LOCALAPPDATA=str(base), XDG_DATA_HOME=str(base))

    def run(*args):
        subprocess.run(args, cwd=project, env=env, check=True)

    def git(*args):
        run("git", "-c", "user.name=Example", "-c", "user.email=demo@example.org",
            "-c", "commit.gpgsign=false", *args)

    def memory(*args):
        run("agentmemory", *args, "--db", str(db))

    git("init", "-q", "-b", "main")
    (project / "cache.py").write_text("import sqlite3\n")
    (project / "test_cache.py").write_text("import cache\n")
    manifest = project / "pyproject.toml"
    manifest.write_text('[project]\nname="atlas-api"\nversion="0.1.0"\ndependencies=[]\n')
    git("add", ".")
    git("commit", "-qm", "feat: add request cache")
    manifest.write_text(manifest.read_text().replace("[]", '["redis"]'))
    git("commit", "-qam", "feat: add Redis to the cache package")
    git("revert", "--no-edit", "HEAD")

    memory("git", "scan", "--limit", "200")
    for kind in ("dependency", "revert"):
        memory("git", "findings", "--kind", kind)
    if "--dashboard" in sys.argv:
        try:
            memory("dashboard")
        except KeyboardInterrupt:
            pass
```

## Read the evidence

1. In **Git Intelligence → Timeline**, choose **dependency**. Expect `Added redis` and `Removed redis` on `pyproject.toml`. The removal and the revert share a commit. The final manifest has no Redis dependency.
2. Switch to **revert**. Git identifies the reversed change. The message gives no rationale. Neither a cost problem nor a performance regression can be inferred from this evidence.
3. Return to **dependency**, open **Removed redis** and inspect the commit. Select **Save a decision**. Enter “Keep the request cache on SQLite” and “Use SQLite for the demo. Ask the team before adding Redis again.” Click **Confirm review**.
4. Filter **Timeline** by **accepted**. The reviewer made a new choice for this demo. The reason for the historical revert is still unknown. A different team might dismiss the finding instead.
5. Stop the dashboard with **Ctrl+C**. Keep its private URL out of bug reports.

![RC2 timeline with the Redis addition and removal selected by dependency type](assets/redis-timeline.png)

![A reviewer writes a new SQLite decision in RC2](assets/redis-review.png)

Verified with PowerShell 7.7.0, Git 2.56.0 for Windows and Python 3.12.15. The sample produced two dependency changes and one revert. Commit IDs vary with time. The recording starts before the scan and uses the dashboard scan button. The script runs the equivalent CLI scan first.
