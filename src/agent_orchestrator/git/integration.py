"""Git integration."""
from __future__ import annotations

import os
from typing import Optional

from git import Repo, InvalidGitRepositoryError
from ..logging.setup import get_logger

logger = get_logger("git")


class GitManager:
    def __init__(self, config):
        self.config = config

    def _get_repo(self, path: str) -> Optional[Repo]:
        if not self.config.git_enabled:
            return None
        try:
            return Repo(path)
        except InvalidGitRepositoryError:
            try:
                r = Repo.init(path)
                return r
            except Exception as e:
                logger.warning("git init failed: %s", e)
                return None
        except Exception as e:
            logger.warning("git repo error: %s", e)
            return None

    def commit(self, repo_path: str, message: str, author: str = "orchestrator") -> Optional[str]:
        repo = self._get_repo(repo_path)
        if repo is None:
            return None
        try:
            repo.git.add(A=True)
            if not repo.index.diff("HEAD") and not repo.untracked_files:
                # nothing to commit; still create empty? skip
                pass
            actor = f"{author} <{author}@orchestrator.local>"
            commit = repo.index.commit(message, author=actor, committer=actor)
            return commit.hexsha
        except Exception as e:
            logger.warning("commit failed: %s", e)
            # try commit allowing empty
            try:
                repo.git.commit("--allow-empty", "-m", message)
                return repo.head.commit.hexsha
            except Exception as e2:
                logger.warning("empty commit failed: %s", e2)
                return None

    def status(self, repo_path: str) -> dict:
        repo = self._get_repo(repo_path)
        if repo is None:
            return {}
        return {"branch": repo.active_branch.name if not repo.head.is_detached else "detached", "dirty": repo.is_dirty(), "untracked": repo.untracked_files}
