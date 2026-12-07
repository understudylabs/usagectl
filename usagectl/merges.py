"""When each pull request merged, from the local git clones (offline).

`prs --stats` counts a PR in the week or month it merged. Merge times are not
in the agents' logs, so they come from the clones the calls ran in: on the
default branch, a merge commit "Merge pull request #N from ..." or a squash
commit whose subject ends in "(#N)", at its committer date. Only `git log` on
this machine runs; nothing is fetched. Of each subject only the PR number is
kept. A PR with no such commit (still open, rebase-merged, no clone here)
falls back to its last call; the caller counts those.
"""
import os
import re
import subprocess

from .traces import tilde

MERGE = re.compile(r"^Merge pull request #(\d+) from ")
SQUASH = re.compile(r"\(#(\d+)\)\s*$")
DEFAULT_REFS = ("refs/remotes/origin/main", "refs/remotes/origin/master", "refs/heads/main", "refs/heads/master")
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "LC_ALL": "C"}
# The clones come from paths recorded in the logs, so their .git/config is not
# trusted. These overrides (the command line wins over every config file) turn
# off each setting that could make a read-only `git log` run a program:
# signature checks (gpg.program), the fsmonitor hook and the pager.
GIT_SAFE_CONFIG = ("log.showSignature=false", "core.fsmonitor=false", "core.pager=cat",
                   "gpg.program=false", "gpg.ssh.program=false", "gpg.x509.program=false")


def _git_dir(path):
    """The common git directory of a work tree at `path` (worktrees included), or None."""
    dot = os.path.join(path, ".git")
    if os.path.isdir(dot):
        return dot
    if not os.path.isfile(dot):
        return None
    try:
        with open(dot, encoding="utf-8") as fh:
            line = fh.readline().strip()
    except (OSError, UnicodeDecodeError):
        return None
    if not line.startswith("gitdir:"):
        return None
    gd = line[len("gitdir:"):].strip()
    gd = gd if os.path.isabs(gd) else os.path.normpath(os.path.join(path, gd))
    try:
        with open(os.path.join(gd, "commondir"), encoding="utf-8") as fh:
            common = fh.readline().strip()
        gd = common if os.path.isabs(common) else os.path.normpath(os.path.join(gd, common))
    except (OSError, UnicodeDecodeError):
        pass
    return gd if os.path.isdir(gd) else None


def repo_name(git_dir, work_tree):
    """Repository name: the last part of the origin URL, else the folder name."""
    url = None
    try:
        with open(os.path.join(git_dir, "config"), encoding="utf-8") as fh:
            section = None
            for raw in fh:
                line = raw.strip()
                if line.startswith("["):
                    section = line
                elif section == '[remote "origin"]' and line.startswith("url") and "=" in line:
                    url = line.split("=", 1)[1].strip()
                    break
    except (OSError, UnicodeDecodeError):
        pass
    name = re.split(r"[/:]", url.rstrip("/"))[-1] if url else os.path.basename(work_tree.rstrip("/"))
    return (name[:-4] if name.endswith(".git") else name).lower()


def find_clones(cwds, home):
    """{repository name: set of git dirs} for the clones holding any of `cwds`
    (recorded paths; a recorded home maps to `home`, as for --dir snapshots)."""
    out, seen = {}, {}
    home = os.path.abspath(home)
    for cwd in sorted(set(c for c in cwds if c)):
        p = tilde(cwd, home)
        p = os.path.join(home, p[2:]) if p.startswith("~/") else (home if p == "~" else p)
        if not os.path.isabs(p):
            continue
        path = os.path.normpath(p)
        while True:
            if path in seen:
                break
            seen[path] = True
            gd = _git_dir(path) if os.path.isdir(path) else None
            if gd:
                out.setdefault(repo_name(gd, path), set()).add(gd)
                break
            parent = os.path.dirname(path)
            if parent == path or path == home:
                break
            path = parent
    return out


def _git(git_dir, args, timeout=20):
    """Run `git` read-only on `git_dir`: no global or system config, no GIT_*
    variables from the environment, and the repo's own config cannot run code."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_ENV)
    cmd = ["git", "--no-pager"]
    for kv in GIT_SAFE_CONFIG:
        cmd += ["-c", kv]
    try:
        r = subprocess.run(cmd + ["--git-dir", git_dir] + args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, env=env, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def default_ref(git_dir):
    head = _git(git_dir, ["symbolic-ref", "-q", "refs/remotes/origin/HEAD"])
    refs = ([head.strip()] if head and head.strip() else []) + list(DEFAULT_REFS)
    for ref in refs:
        if _git(git_dir, ["rev-parse", "-q", "--verify", ref + "^{commit}"]) is not None:
            return ref
    return None


def merge_times(git_dir, since=None):
    """{PR number: committer time} of the merge and squash commits on the
    default branch's first-parent history, from `since` (epoch) on."""
    ref = default_ref(git_dir)
    if ref is None:
        return {}
    args = ["log", "--no-show-signature", "--first-parent", "--format=%ct%x09%s"]
    if since is not None:
        args.append("--since=@%d" % int(since))
    text = _git(git_dir, args + [ref, "--"])
    out = {}
    for line in (text or "").splitlines():
        ts, _, subject = line.partition("\t")
        m = MERGE.match(subject) or SQUASH.search(subject)
        if m and ts.isdigit():
            n = int(m.group(1))
            out[n] = min(out.get(n, float("inf")), float(ts))   # the first time it landed
    return out


def lookup(keys, cwds, home, since, until):
    """{(repo, number): merge time} for the PR keys whose merge commit is in a
    local clone and falls in [since, until). Other keys are left out."""
    wanted = {}
    for k in keys:
        if isinstance(k, tuple) and len(k) == 2:
            wanted.setdefault(str(k[0]).lower(), set()).add(k)
    if not wanted:
        return {}
    clones = find_clones(cwds, home)
    out = {}
    for name, ks in wanted.items():
        times = {}
        for gd in sorted(clones.get(name, ())):
            for n, ts in merge_times(gd, since - 86400).items():
                times[n] = min(times.get(n, ts), ts)
        for k in ks:
            ts = times.get(k[1])
            if ts is not None and since <= ts < until:
                out[k] = ts
    return out
