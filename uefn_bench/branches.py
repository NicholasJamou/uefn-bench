"""Merges agents' branches in memory: no checkout, no change to any branch or working folder.

Only the Verse the project syncs from the repo is used. "sync" in bench.json maps repo folders to folders in Content:
  [{"from": "verse", "to": "game"}, {"from": "verse/shared", "to": "shared"}]     (*.verse, not subfolders; "" is the top)
"""
import os, re, subprocess

WHO = {f'GIT_{r}_{k}': v for r in ('AUTHOR', 'COMMITTER') for k, v in (('NAME', 'uefn-bench'), ('EMAIL', 'uefn-bench@localhost'))}
plain = lambda data: data.replace(b'\r\n', b'\n')


class BranchError(Exception):
    """Something the branch's owner has to fix."""


class Branches:
    def __init__(self, repo, base, sync):
        self.repo, self.base_name, self.sync = repo, base, sync

    def _git(self, *a, ok=(0,), data=None):
        r = subprocess.run(['git', *a], cwd=self.repo, input=data, capture_output=True, env={**os.environ, **WHO, 'GIT_OPTIONAL_LOCKS': '0'})
        if r.returncode not in ok: raise BranchError(f"git {a[0]}: {r.stderr.decode('utf-8', 'replace').strip()[:300]}")
        return r.returncode, r.stdout

    def commit(self, name):
        """The commit a branch is at now."""
        if not isinstance(name, str) or not re.fullmatch(r'[\w][\w./-]*', name): raise BranchError(f'{name!r} is not a branch name')
        try: return self._git('rev-parse', '--verify', '--quiet', '--end-of-options', name + '^{commit}')[1].decode().strip()
        except BranchError: raise BranchError(f'no branch or commit called {name}') from None

    def _to(self, path):
        """Where a repo path goes in Content, or None if the bench doesn't use it."""
        folder, _, name = path.rpartition('/')
        return next((f"{s['to']}/{name}".lstrip('/') for s in self.sync if s['from'] == folder and name.endswith('.verse')), None)

    def merge(self, ours, theirs):
        """A commit with both, or BranchError naming the Verse files that conflict."""
        code, out = self._git('merge-tree', '--write-tree', '--name-only', '--no-messages', '-z', ours, theirs, ok=(0, 1))
        tree, *rest = out.decode('utf-8', 'replace').split('\0')
        bad = sorted({p for p in rest if p and self._to(p)})        # a conflict in a document doesn't stop a Verse test
        if bad: raise BranchError('merge conflict in ' + ', '.join(bad))
        return self._git('commit-tree', tree, '-p', ours, '-p', theirs, '-m', 'uefn-bench: trial merge')[1].decode().strip()

    def verse(self, commit):
        """{path in Content: bytes, with plain newlines} for all the synced Verse at a commit."""
        paths = [p for p in self._git('ls-tree', '-r', '-z', '--name-only', commit)[1].decode('utf-8').split('\0') if p and self._to(p)]
        out, i = self._git('cat-file', '--batch', data=''.join(f'{commit}:{p}\n' for p in paths).encode())[1], 0
        files = {}
        for p in paths:
            end = out.index(b'\n', i); size = int(out[i:end].split()[2])
            files[self._to(p)] = plain(out[end + 1:end + 1 + size]); i = end + size + 2
        return files

    def changes(self, base, commit):
        """What a commit changes in the project's Verse: {path: bytes, or None when the file is gone}."""
        was, now = self.verse(base), self.verse(commit)
        return {p: now.get(p) for p in was.keys() | now.keys() if was.get(p) != now.get(p)}

    def left_out(self, base, commit):
        """What else the branch changes, which the bench doesn't apply; '' when there is nothing."""
        paths = [p for p in self._git('diff', '--name-only', '-z', f'{base}...{commit}')[1].decode('utf-8', 'replace').split('\0') if p and not self._to(p)]
        tops = sorted({p.split('/')[0] for p in paths})
        return f"{len(paths)} files outside the project's Verse were not applied ({', '.join(tops[:6])})" if paths else ''
