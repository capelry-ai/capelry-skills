from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

SCRIPT = Path(__file__).resolve().parents[1] / "skills/capelry/scripts/capelry.py"
SPEC = importlib.util.spec_from_file_location("git_install", SCRIPT)
cli = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cli)
REPO = "https://github.com/example/tools"
SKILL = "---\nname: demo\ndescription: Demonstrate safe installation.\n---\n# Example\n"


def bundle(files: dict[str, str]) -> bytes:
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        for name, text in files.items():
            member = zipfile.ZipInfo("snapshot/" + name)
            if name.endswith(".link"):
                member.external_attr = 0o120777 << 16
            zf.writestr(member, text)
    return archive.getvalue()


def install(data: bytes, *arguments: str) -> dict:
    output = io.StringIO()
    with mock.patch.object(cli, "git_archive", return_value=data), contextlib.redirect_stdout(output):
        cli.main(["install", *arguments, "--json"])
    return json.loads(output.getvalue())


class GitInstallTests(unittest.TestCase):
    def test_all_harness_destinations_and_repeated_install(self):
        data = bundle({"SKILL.md": SKILL, "scripts/unused.py": "raise RuntimeError()"})
        original = Path.cwd()
        for target, root in cli.TARGET_ROOTS.items():
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temp:
                with mock.patch.dict(os.environ, {"HOME": temp, "USERPROFILE": temp}):
                    try:
                        os.chdir(temp)
                        dest = Path(root).expanduser() / "demo"
                        args = (REPO + ".git", "--target", target)
                        preview = install(data, *args, "--dry-run")
                        self.assertFalse(dest.parent.exists())
                        self.assertEqual(preview["destination"], str(dest))
                        result = install(data, *args)
                        self.assertEqual(result["trustState"], "unverified")
                        self.assertEqual(result["next"], cli.target_next_step(target, "demo"))
                        self.assertTrue(result["validation"]["valid"])
                        self.assertEqual((dest / "SKILL.md").read_text(), SKILL)
                        with self.assertRaisesRegex(SystemExit, "already exists"):
                            install(data, *args)
                    finally:
                        os.chdir(original)

    def test_explicit_tree_and_safe_replacement(self):
        data = bundle({"a/SKILL.md": SKILL, "b/SKILL.md": "invalid", "ignored": "skip"})
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "demo"
            args = ("--dest", str(dest))
            with self.assertRaisesRegex(SystemExit, "--path"):
                install(data, REPO, *args)
            result = install(data, REPO + "/tree/v1/a", *args)
            self.assertEqual((result["path"], result["ref"]), ("a", "v1"))
            self.assertEqual(list(dest.iterdir()), [dest / "SKILL.md"])
            with self.assertRaises(SystemExit):
                install(data, REPO, "--path", "b", *args, "--force")
            self.assertEqual((dest / "SKILL.md").read_text(), SKILL)
            result = install(data, REPO, "--ref", "feature/one", "--path", "a", *args, "--force")
            self.assertEqual(result["ref"], "feature/one")
            self.assertTrue(result["destinationExists"])

    def test_unsafe_inputs_fail_before_network(self):
        invalid = [
            ("http://example.org/a/b.git",), ("https://user:pass@example.org/a/b",),
            (REPO + "?key=x",), (REPO + "#fragment",), (REPO, "--path", "../demo"),
            (REPO, "--path", "/root"), (REPO, "--path", "c:\\outside"),
            (REPO, "--ref=--upload-pack=x"), (REPO + "/tree/main/a", "--ref", "b"),
        ]
        with mock.patch.object(cli, "git_archive") as download:
            for args in invalid:
                with self.subTest(args=args), self.assertRaises(SystemExit):
                    cli.main(["install", *args, "--dry-run"])
            download.assert_not_called()

    def test_github_fetch_is_bounded_and_anonymous(self):
        with mock.patch.dict(os.environ, {"GH_TOKEN": "unused"}), \
             mock.patch.object(cli.urllib.request, "urlopen", return_value=io.BytesIO(b"abcdefgh")) as fetch, \
             mock.patch.object(cli, "GIT_ARCHIVE_LIMIT", 5), self.assertRaisesRegex(SystemExit, "32 MiB"):
            cli.git_archive(REPO + ".git", "v1", Path("."))
        request = fetch.call_args.args[0]
        self.assertEqual(request.full_url, "https://codeload.github.com/example/tools/zip/v1")
        self.assertNotIn("Authorization", request.headers)
        self.assertGreater(fetch.call_args.kwargs["timeout"], 0)

    def test_host_without_owner_and_non_github_tree_path(self):
        for repo in ("https://code.example.org/tools.git", "https://code.example.org/a/tree/b.git"):
            self.assertEqual(cli.git_link(repo, None, None), (repo, "HEAD", None))

    def test_anonymous_git_transport_for_other_hosts(self):
        url = "https://code.example.org/team/subgroup/tools.git"
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(cli.subprocess, "run") as run:
            work = Path(temp)
            (work / "source.zip").write_bytes(b"archive")
            self.assertEqual(cli.git_archive(url, "HEAD", work), b"archive")
            fetch = run.call_args_list[1]
            self.assertEqual(fetch.args[0][-3:], ["--", url, "HEAD"])
            self.assertNotIn("checkout", str(run.call_args_list))
            self.assertEqual(fetch.kwargs["env"]["GIT_ALLOW_PROTOCOL"], "https")
            self.assertEqual(fetch.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
            self.assertFalse(fetch.kwargs.get("shell"))
            self.assertGreater(fetch.kwargs["timeout"], 0)

    def test_unsafe_archive_and_size_do_not_touch_destination(self):
        for name in ("../outside", "bad.link", ".git/config", "SKILL.MD", "C:/bad", "con.txt", "bad?.txt"):
            with self.subTest(name=name), self.assertRaises(SystemExit):
                install(bundle({"SKILL.md": SKILL, name: "bad"}), REPO, "--dry-run")
        with mock.patch.object(cli, "GIT_SKILL_LIMIT", 4), self.assertRaises(SystemExit):
            install(bundle({"SKILL.md": SKILL}), REPO, "--dry-run")

    @unittest.skipIf(os.name == "nt", "POSIX file permissions")
    def test_executable_helpers_keep_only_safe_permissions(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("root/SKILL.md", SKILL)
            for filename, mode in [("run.sh", 0o107755), ("note", 0o100644)]:
                member = zipfile.ZipInfo("root/scripts/" + filename)
                member.create_system = 3
                member.external_attr = mode << 16
                archive.writestr(member, "fixture")
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "demo"
            previous = os.umask(0o022)
            try:
                install(data.getvalue(), REPO, "--dest", str(dest))
            finally:
                os.umask(previous)
            self.assertEqual((dest / "scripts/run.sh").stat().st_mode & 0o7777, 0o755)
            self.assertEqual((dest / "scripts/note").stat().st_mode & 0o7777, 0o644)
