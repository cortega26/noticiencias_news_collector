"""
Module role: Handles interactions with Git and GitHub to safely publish articles to remote repositories.

Inputs:
- GitHub authentication tokens.
- Repository URLs, target directories, branch names, and commit messages.

Outputs:
- Cloned Git repository objects.
- Branch name strings and GitHub Pull Request URLs.

Side effects:
- Creates and manages temporary askpass scripts on the filesystem for Git authentication.
- Modifies local filesystems by cloning repositories and cleaning up directories.
- Executes Git commands (clone, checkout, pull, commit, push) and HTTP POST requests to GitHub APIs.

Invariants:
- Attempts to prevent authentication tokens from being persisted in logs or permanently on disk.
- Branch names are deterministically generated when explicit names are provided.
- Repositories are cleanly initialized by removing the target directory prior to cloning.

Failure modes:
- Raises RuntimeError if a GitHub token is missing when required.
- Raises exceptions if GitHub Pull Request creation API calls fail with non-201 HTTP status.
- Logs warnings if there are no untracked or modified files to commit.
"""

import base64
import contextlib
import hashlib
import os
import shutil
import tempfile
import uuid
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import quote

import git
import requests

from news_collector.utils.logger import get_logger

logger = get_logger().create_module_logger("components.publishing.github_publisher")
DEFAULT_BASE_BRANCH = "main"
MAX_NON_FAST_FORWARD_RETRIES = 1

# Plan 246: a stalled network must fail a remote git operation, never hang
# the long-lived admin worker. The low-speed pair aborts an HTTP transfer
# that stays under 1 KB/s for 60 s (this is what bounds ``clone_from``,
# whose GitPython implementation ignores ``kill_after_timeout``);
# GIT_TERMINAL_PROMPT=0 turns a missing credential into an error instead of
# a prompt nobody answers. ``kill_after_timeout`` is the hard ceiling for
# fetch/pull/push.
GIT_REMOTE_TIMEOUT_SECONDS = 600
GIT_STALL_GUARD_ENV = {
    "GIT_HTTP_LOW_SPEED_LIMIT": "1000",
    "GIT_HTTP_LOW_SPEED_TIME": "60",
    "GIT_TERMINAL_PROMPT": "0",
}


def git_remote_env() -> dict[str, str]:
    """Process environment plus the stall guards, for any remote git call."""
    env = os.environ.copy()
    env.update(GIT_STALL_GUARD_ENV)
    return env


class GitHubPublisher:
    """
    Handles interactions with Git and GitHub for publishing articles.
    Formerly 'GitHandler' in the refinery app.
    """

    def __init__(  # nosec B107 - empty default; real token comes from GITHUB_TOKEN env
        self, github_token: str = "", base_branch: str = DEFAULT_BASE_BRANCH
    ):
        self.github_token = github_token or os.environ.get("GITHUB_TOKEN", "")
        self.base_branch = base_branch or DEFAULT_BASE_BRANCH
        self._askpass_path: Path | None = None
        self.headers = {
            "Authorization": f"token {self.github_token}",
            "Accept": "application/vnd.github.v3+json",
        }

    def _strip_credentials(self, repo_url: str) -> str:
        """Remove embedded credentials from URLs for safe logging."""
        if "://" in repo_url and "@" in repo_url.split("://", 1)[1]:
            scheme, rest = repo_url.split("://", 1)
            rest = rest.split("@", 1)[1]
            return f"{scheme}://{rest}"
        return repo_url

    def _safe_repo_url(self, repo_url: str) -> str:
        """Ensure the remote URL never embeds a token."""
        if not self.github_token:
            return repo_url
        if repo_url.startswith("git@github.com:"):
            repo_part = repo_url.split("git@github.com:", 1)[1]
            return f"https://x-access-token@github.com/{repo_part}"
        if "github.com" in repo_url:
            repo_part = repo_url.split("github.com/", 1)[1]
            return f"https://x-access-token@github.com/{repo_part}"
        return repo_url

    def _ensure_askpass_script(self) -> Path:
        """Create a temporary askpass script for Git operations."""
        if self._askpass_path and self._askpass_path.exists():
            return self._askpass_path
        if not self.github_token:
            raise RuntimeError(
                "GitHub token required for authenticated git operations."
            )

        suffix = ".cmd" if os.name == "nt" else ".sh"
        script_path = (
            Path(tempfile.gettempdir())
            / f"noticiencias_askpass_{uuid.uuid4().hex}{suffix}"
        )
        if os.name == "nt":
            content = "@echo off\n"
            content += "echo %NOTICIENCIAS_GIT_TOKEN%\n"
        else:
            content = "#!/bin/sh\n"
            content += "printf '%s' \"$NOTICIENCIAS_GIT_TOKEN\"\n"
        script_path.write_text(content, encoding="utf-8")
        if os.name != "nt":
            script_path.chmod(0o700)
        self._askpass_path = script_path
        return script_path

    def _auth_env(self) -> dict[str, str]:
        """Build a safe auth environment for Git without persisting tokens.

        Always carries the stall guards (plan 246); the askpass credentials
        are added only when a token is configured.
        """
        env = git_remote_env()
        if not self.github_token:
            return env
        askpass_path = self._ensure_askpass_script()
        env["NOTICIENCIAS_GIT_TOKEN"] = self.github_token
        env["GIT_ASKPASS"] = str(askpass_path)
        env["GIT_ASKPASS_REQUIRE"] = "force"
        return env

    def remote_env(self) -> dict[str, str]:
        """Environment for remote git calls made outside this class."""
        return self._auth_env()

    @staticmethod
    def _remote_branch_exists(repo: git.Repo, branch_name: str) -> bool:
        remote_ref = f"origin/{branch_name}"
        return any(ref.name == remote_ref for ref in repo.refs)

    @staticmethod
    def _is_non_fast_forward(error: git.GitCommandError) -> bool:
        stderr = (error.stderr or "").lower()
        stdout = (error.stdout or "").lower()
        combined = f"{stderr}\n{stdout}"
        if "non-fast-forward" in combined:
            return True
        if "tip of your current branch is behind" in combined:
            return True
        if (
            "updates were rejected" in combined
            and "failed to push some refs" in combined
        ):
            return True
        return "fetch first" in combined

    @staticmethod
    def _get_conflict_files(repo: git.Repo) -> list[str]:
        try:
            conflicted = repo.git.diff("--name-only", "--diff-filter=U")
        except git.GitCommandError:
            return []
        return [line.strip() for line in conflicted.splitlines() if line.strip()]

    @staticmethod
    def _get_git_state_markers(repo: git.Repo) -> list[str]:
        markers: list[str] = []
        try:
            git_dir = Path(str(repo.git_dir))
        except Exception:  # noqa: BLE001
            return markers

        marker_names = (
            "REBASE_HEAD",
            "rebase-apply",
            "rebase-merge",
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
        )
        for marker in marker_names:
            if (git_dir / marker).exists():
                markers.append(marker)
        return markers

    def _ensure_clean_exit_state(
        self,
        repo: git.Repo,
        branch_name: str,
        env: dict[str, str] | None,
    ) -> None:
        for abort_command in ("rebase", "merge", "cherry_pick", "revert"):
            with contextlib.suppress(git.GitCommandError):
                getattr(repo.git, abort_command)("--abort", env=env or None)

        active_branch = None
        try:
            active_branch = repo.active_branch.name
        except Exception:  # noqa: BLE001
            active_branch = None

        if active_branch != branch_name:
            try:
                repo.git.checkout(branch_name, env=env or None)
            except git.GitCommandError:
                # Deterministic recovery fallback when target branch is unavailable.
                repo.git.checkout(self.base_branch, env=env or None)

        markers = self._get_git_state_markers(repo)
        if markers:
            marker_list = ", ".join(markers)
            raise RuntimeError(
                f"Repository still has in-progress git state after cleanup: {marker_list}"
            )

        if repo.is_dirty(untracked_files=True):
            raise RuntimeError("Repository working tree is dirty after cleanup.")

    @contextlib.contextmanager
    def _cleanup_on_failure(
        self,
        *,
        repo: git.Repo,
        branch_name: str,
        env: dict[str, str] | None,
        operation: str,
    ):
        failure: Exception | None = None
        try:
            yield
        except Exception as exc:  # noqa: BLE001
            failure = exc
            raise
        finally:
            if failure is not None:
                try:
                    self._ensure_clean_exit_state(repo, branch_name, env)
                except Exception as cleanup_error:  # noqa: BLE001
                    raise RuntimeError(
                        f"{operation} failed for branch {branch_name}. "
                        f"Cleanup verification failed: {cleanup_error}"
                    ) from failure

    def _cleanup_dir(self, path: Path):
        """Removes a directory if it exists."""
        if path.exists():
            # Handle readonly files on Windows
            def on_rm_error(func, path, exc_info):
                os.chmod(path, 0o700)  # nosemgrep
                func(path)

            shutil.rmtree(path, onerror=on_rm_error)

    def clone_repo(self, repo_url: str, target_dir: Path) -> git.Repo:
        """Clones a repository to a target directory."""
        self._cleanup_dir(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)

        auth_url = self._safe_repo_url(repo_url)
        env = self._auth_env()

        logger.info(f"Cloning {self._strip_credentials(repo_url)} to {target_dir}...")
        return git.Repo.clone_from(auth_url, target_dir, env=env)

    def fetch_remote(self, repo: git.Repo) -> None:
        """Fetch ``origin`` (with prune) using the same auth env as the
        clone/branch operations.

        Used by the caller that reuses an existing checkout instead of
        re-cloning it (plan 133): the fetch must authenticate exactly like
        ``clone_repo`` / ``create_branch`` do. Local checkout commands that
        follow the fetch need no credentials.
        """
        env = self._auth_env()
        repo.git.fetch(
            "origin",
            "--prune",
            env=env,
            kill_after_timeout=GIT_REMOTE_TIMEOUT_SECONDS,
        )

    def create_branch(
        self,
        repo: git.Repo,
        branch_prefix: str = "news/article",
        explicit_name: str | None = None,
        base_branch: str | None = None,
    ) -> str:
        """
        Creates a new branch.

        Args:
            repo: The git repository object.
            branch_prefix: Prefix for the branch name (e.g. 'news/article').
            explicit_name: Optional explicit suffix (e.g. article slug) for deterministic naming.
                          If None, a random UUID is used.
        """
        if explicit_name:
            # Sanitize explicit name just in case
            safe_suffix = "".join(
                c if c.isalnum() or c in "-_" else "-" for c in explicit_name
            ).strip("-")
            branch_name = f"{branch_prefix}-{safe_suffix}"
        else:
            branch_name = f"{branch_prefix}-{uuid.uuid4().hex[:8]}"

        env = self._auth_env()
        with self._cleanup_on_failure(
            repo=repo,
            branch_name=branch_name,
            env=env,
            operation="Branch setup",
        ):
            repo.git.fetch(
                "origin",
                "--prune",
                env=env,
                kill_after_timeout=GIT_REMOTE_TIMEOUT_SECONDS,
            )

            remote_ref = f"origin/{branch_name}"
            if self._remote_branch_exists(repo, branch_name):
                logger.info(
                    f"Remote branch {remote_ref} exists. Checking out local branch from remote tip."
                )
                repo.git.checkout("-B", branch_name, remote_ref, env=env or None)
                repo.git.rebase(remote_ref, env=env or None)
            else:
                selected_base = (
                    base_branch or self.base_branch
                ).strip() or self.base_branch
                deterministic_base_ref = f"origin/{selected_base}"
                if not any(ref.name == deterministic_base_ref for ref in repo.refs):
                    raise RuntimeError(
                        f"Deterministic base ref {deterministic_base_ref} not found. "
                        "Refusing to reuse potential stale local branch state."
                    )
                logger.info(
                    f"Remote branch {remote_ref} does not exist. Resetting {branch_name} "
                    f"to deterministic base {deterministic_base_ref}."
                )
                # Deterministic invariant: when origin/<branch> is absent, we always
                # reset/create the local branch from the deterministic base ref.
                repo.git.checkout(
                    "-B", branch_name, deterministic_base_ref, env=env or None
                )

        logger.info(f"Checked out branch: {branch_name}")
        return branch_name

    @staticmethod
    def _stage_and_commit(
        repo: git.Repo, message: str, staging_paths: Sequence[str]
    ) -> bool:
        if not staging_paths:
            raise ValueError("Explicit commit path allowlist is empty.")
        # Start from HEAD so a stale index from a previous attempt cannot add
        # files outside this publication's allowlist.
        repo.git.reset("HEAD")
        repo.git.add("-A", "--", *staging_paths)
        if not repo.index.diff("HEAD"):
            logger.warning("No selected changes to commit.")
            return False

        repo.index.commit(message)
        logger.info(f"Committed changes: {message}")
        return True

    def _rebase_after_non_fast_forward(
        self, repo: git.Repo, branch_name: str, remote_ref: str, env: dict[str, str]
    ) -> None:
        try:
            repo.git.fetch(
                "origin",
                "--prune",
                env=env,
                kill_after_timeout=GIT_REMOTE_TIMEOUT_SECONDS,
            )
            # Remote history is never rewritten: only rebase local commits onto
            # origin/<branch> before the one allowed retry.
            repo.git.rebase(remote_ref, env=env or None)
        except git.GitCommandError as rebase_error:
            conflict_files = self._get_conflict_files(repo)
            conflict_list = ", ".join(conflict_files) if conflict_files else "(unknown)"
            raise RuntimeError(
                f"Push failed for branch {branch_name}: remote branch advanced "
                f"and automatic rebase conflicted. Conflicting files: {conflict_list}. "
                "No force push was attempted."
            ) from rebase_error

    def _push_with_rebase_retry(
        self,
        repo: git.Repo,
        branch_name: str,
        remote_ref: str,
        env: dict[str, str],
    ) -> None:
        retry_attempts = 0
        while True:
            try:
                repo.git.push(
                    "origin",
                    branch_name,
                    env=env,
                    kill_after_timeout=GIT_REMOTE_TIMEOUT_SECONDS,
                )
                message = (
                    f"Pushed branch {branch_name} to origin."
                    if retry_attempts == 0
                    else f"Pushed branch {branch_name} to origin after rebase retry."
                )
                logger.info(message)
                return
            except git.GitCommandError as push_error:
                if not self._is_non_fast_forward(push_error):
                    raise RuntimeError(
                        f"Push failed for branch {branch_name}. "
                        "No force push was attempted."
                    ) from push_error
                if retry_attempts >= MAX_NON_FAST_FORWARD_RETRIES:
                    raise RuntimeError(
                        f"Push failed for branch {branch_name}: remote advanced again "
                        "during retry. No force push was attempted."
                    ) from push_error

                retry_attempts += 1
                logger.warning(
                    f"Push rejected for {branch_name} (non-fast-forward). "
                    "Retrying once with fetch + rebase; no force push will be used."
                )
                self._rebase_after_non_fast_forward(repo, branch_name, remote_ref, env)

    @staticmethod
    def _restore_generated_paths(repo: git.Repo, restore_paths: Sequence[str]) -> None:
        if not restore_paths:
            return
        tracked_paths = set(repo.git.ls_files().splitlines())
        paths_to_restore = [path for path in restore_paths if path in tracked_paths]
        paths_to_remove = [path for path in restore_paths if path not in tracked_paths]
        if paths_to_restore:
            repo.git.restore("--worktree", "--", *paths_to_restore)
        if paths_to_remove:
            # A sidecar can be newly created by validation when the base
            # frontend revision does not track it (for example the refinery
            # lookup manifest). Remove only the explicit generated paths.
            repo.git.clean("-f", "--", *paths_to_remove)
        if repo.is_dirty(untracked_files=True):
            status = repo.git.status("--porcelain", "--untracked-files=normal").strip()
            raise RuntimeError(
                "Publication checkout is dirty after restoring generated "
                f"sidecars: {status}"
            )

    def commit_and_push(
        self,
        repo: git.Repo,
        message: str,
        branch_name: str,
        *,
        staging_paths: Sequence[str],
        restore_paths: Sequence[str] = (),
    ) -> None:
        """Commit only explicitly selected paths, restore sidecars, and push."""
        env = self._auth_env()
        remote_ref = f"origin/{branch_name}"
        with self._cleanup_on_failure(
            repo=repo,
            branch_name=branch_name,
            env=env,
            operation="Commit/push",
        ):
            try:
                if self._stage_and_commit(repo, message, staging_paths):
                    self._push_with_rebase_retry(repo, branch_name, remote_ref, env)
            finally:
                self._restore_generated_paths(repo, restore_paths)

    def get_pull_request_state(self, pr_url: str) -> dict[str, object] | None:
        """Read a pull request's merge state from its html URL (plan 198).

        Returns ``{"state", "merged", "merged_at", "closed_at",
        "merge_commit_sha"}`` or ``None`` when the URL is not a GitHub pull
        request URL or the API call fails, so callers treat "unknown" as
        "no evidence" and never guess a transition.
        """
        parts = pr_url.strip().rstrip("/").split("/")
        if (
            len(parts) < 7
            or parts[2] != "github.com"
            or parts[-2] != "pull"
            or not parts[-1].isdigit()
        ):
            return None
        owner, repo_name, number = parts[3], parts[4], parts[-1]
        # Without a token, an empty "Authorization: token " header is a 401;
        # an anonymous read of a public repository succeeds.
        headers = (
            self.headers if self.github_token else {"Accept": self.headers["Accept"]}
        )
        try:
            response = requests.get(
                f"https://api.github.com/repos/{owner}/{repo_name}/pulls/{number}",
                headers=headers,
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning(
                "Could not read pull request state for {}: {}",
                pr_url,
                type(exc).__name__,
            )
            return None
        if not isinstance(payload, dict):
            return None
        return {
            "state": payload.get("state"),
            "merged": payload.get("merged_at") is not None,
            "merged_at": payload.get("merged_at"),
            "closed_at": payload.get("closed_at"),
            "merge_commit_sha": payload.get("merge_commit_sha"),
        }

    def ensure_pull_request_draft(self, repo_url: str, branch_name: str) -> None:
        """Read current remote review state before pushing changed article content."""
        owner, repo_name = repo_url.removesuffix(".git").rstrip("/").split("/")[-2:]
        response = requests.get(
            f"https://api.github.com/repos/{owner}/{repo_name}/pulls",
            params={"head": f"{owner}:{branch_name}", "state": "open"},
            headers=self.headers,
            timeout=15,
        )
        response.raise_for_status()
        for pull in response.json():
            if pull.get("draft") is not True:
                raise ValueError(
                    "Existing article PR is ready for review; return it to draft "
                    "before changing its content and request renewed human review."
                )

    def get_or_create_recovery_pr(
        self,
        *,
        repo_url: str,
        branch_name: str,
        title: str,
        body: str,
        output_filename: str,
        content_sha256: str,
    ) -> str:
        owner, repo = repo_url.rstrip("/").removesuffix(".git").split("/")[-2:]
        full_name = f"{owner}/{repo}"
        api = f"https://api.github.com/repos/{full_name}"
        base = self.base_branch
        matches = self._lookup_recovery_prs(api, owner, branch_name)
        if matches:
            pull = matches[0]
        else:
            # Prove the branch currently carries the saved artifact before opening
            # a draft. Verify again against the immutable head returned by GitHub.
            self._verify_recovery_artifact(
                api, branch_name, output_filename, content_sha256
            )
            created = requests.post(
                f"{api}/pulls",
                json={
                    "head": branch_name,
                    "base": base,
                    "title": title,
                    "body": body,
                    "draft": True,
                },
                headers=self.headers,
                timeout=15,
            )
            created.raise_for_status()
            pull = created.json()
        return self._verify_recovery_pr(
            pull, api, full_name, branch_name, base, output_filename, content_sha256
        )

    def _lookup_recovery_prs(
        self, api: str, owner: str, branch_name: str
    ) -> list[dict]:
        pulls = requests.get(
            f"{api}/pulls",
            params={
                "head": f"{owner}:{branch_name}",
                "state": "all",
                "per_page": "100",
            },
            headers=self.headers,
            timeout=15,
        )
        pulls.raise_for_status()
        matches = pulls.json()
        if not isinstance(matches, list) or len(matches) > 1:
            raise ValueError("Ambiguous recovery PR lookup")
        return list(matches)

    def _verify_recovery_pr(
        self,
        pull: dict,
        api: str,
        full_name: str,
        branch: str,
        base: str,
        filename: str,
        digest: str,
    ) -> str:
        head, target = pull["head"], pull["base"]
        url = pull["html_url"]
        expected_url = f"https://github.com/{full_name}/pull/{pull['number']}"
        if (
            head["ref"] != branch
            or target["ref"] != base
            or head["repo"]["full_name"].lower() != full_name.lower()
            or target["repo"]["full_name"].lower() != full_name.lower()
            or not isinstance(url, str)
            or url.lower() != expected_url.lower()
        ):
            raise ValueError(
                "Recovery PR does not match the expected repository and branch"
            )
        self._verify_recovery_artifact(api, head["sha"], filename, digest)
        return url

    def _verify_recovery_artifact(
        self, api: str, ref: str, filename: str, digest: str
    ) -> None:
        response = requests.get(
            f"{api}/contents/src/content/posts/{quote(filename, safe='')}",
            params={"ref": ref},
            headers=self.headers,
            timeout=15,
        )
        response.raise_for_status()
        artifact = response.json()
        if artifact.get("encoding") != "base64":
            raise ValueError("Recovery artifact is unavailable")
        content = base64.b64decode("".join(artifact["content"].split()), validate=True)
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError("Recovery artifact does not match the stored fingerprint")

    def create_pull_request(
        self,
        repo_url: str,
        branch_name: str,
        title: str,
        body: str,
        base_branch: str | None = None,
        draft: bool = False,
    ) -> str:
        """Creates a Pull Request via GitHub API."""
        # Extract owner and repo from URL
        clean_url = repo_url.rstrip(".git")
        parts = clean_url.split("/")
        owner = parts[-2]
        repo_name = parts[-1]

        api_url = f"https://api.github.com/repos/{owner}/{repo_name}/pulls"

        payload = {
            "title": title,
            "body": body,
            "head": branch_name,
            "base": (base_branch or self.base_branch).strip() or self.base_branch,
            "draft": draft,
        }

        response = requests.post(
            api_url, json=payload, headers=self.headers, timeout=15
        )

        if response.status_code == 201:
            pr_url = str(response.json().get("html_url", ""))
            logger.info(f"Pull Request created successfully: {pr_url}")
            return pr_url
        elif response.status_code == 422:
            # A-04 / F-0016: PR might already exist for this branch — try to recover
            logger.warning(
                f"PR creation returned 422 for branch {branch_name}. "
                "Checking for existing PR..."
            )
            search_url = f"https://api.github.com/repos/{owner}/{repo_name}/pulls"
            search_params = {"head": f"{owner}:{branch_name}", "state": "open"}
            search_response = requests.get(
                search_url, params=search_params, headers=self.headers, timeout=15
            )
            if search_response.status_code == 200:
                prs = search_response.json()
                if prs:
                    existing = prs[0]
                    if draft:
                        if existing.get("draft") is not True:
                            raise ValueError(
                                "Existing article PR is ready for review; renewed human review "
                                "is required. Return it to draft before retrying publication."
                            )
                        number = existing.get("number")
                        if not isinstance(number, int) or isinstance(number, bool):
                            raise ValueError("Existing draft PR has no valid number")
                        refreshed = requests.patch(
                            f"{api_url}/{number}",
                            json={"title": title, "body": body},
                            headers=self.headers,
                            timeout=15,
                        )
                        refreshed.raise_for_status()
                    existing_url = str(existing.get("html_url", ""))
                    logger.info(
                        f"Recovered existing PR for branch {branch_name}: {existing_url}"
                    )
                    return existing_url
            # No existing PR found — raise original error
            logger.error(
                f"Failed to create PR (422, no existing PR found): {response.text}"
            )
            raise Exception(f"PR Creation failed: {response.text}")
        else:
            logger.error(
                f"Failed to create PR: {response.status_code} - {response.text}"
            )
            raise Exception(f"PR Creation failed: {response.text}")
