"""Policy checks for .github/workflows (needs PyYAML)."""
import re
import unittest

from _paths import WORKFLOWS

try:
    import yaml
except ModuleNotFoundError:  # pragma: no cover - CI installs PyYAML for this job
    yaml = None

OWNER_DRAFT = "build-owner-portable.yml"
EXPECTED = {"ci-host.yml", "ci-protocol.yml", "ci-firmware.yml", "build-windows.yml", "release.yml", OWNER_DRAFT}
PINNED = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(/[^@]+)?@[0-9a-f]{40}$")
UNSAFE_IN_RUN = ("${{ inputs.", "${{ github.event", "${{ github.head_ref", "${{ steps.")


def triggers(doc: dict) -> dict:
    # PyYAML (YAML 1.1) reads the bare key `on` as boolean True.
    on = doc.get("on", doc.get(True))
    return {on: None} if isinstance(on, str) else dict(on)


@unittest.skipIf(yaml is None, "PyYAML not installed")
class WorkflowPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = {p.name: p for p in WORKFLOWS.glob("*.yml")}
        cls.docs = {name: yaml.safe_load(p.read_text(encoding="utf-8")) for name, p in cls.files.items()}

    def steps(self):
        for name, doc in self.docs.items():
            for job_id, job in doc["jobs"].items():
                for step in job.get("steps", []):
                    yield name, job_id, step

    def test_expected_workflows_exist(self):
        self.assertEqual(set(self.files), EXPECTED)

    def test_read_only_permissions(self):
        for name, doc in self.docs.items():
            with self.subTest(workflow=name):
                self.assertEqual(doc.get("permissions"), {"contents": "read"})
                for job_id, job in doc["jobs"].items():
                    perms = job.get("permissions", {})
                    if name == OWNER_DRAFT and job_id == "owner-draft":
                        self.assertEqual(perms, {"contents": "write"})
                    else:
                        self.assertNotIn("write", str(perms), f"{job_id} requests write access")

    def test_no_dangerous_triggers_secrets_or_self_hosted(self):
        for name, path in self.files.items():
            text = path.read_text(encoding="utf-8")
            with self.subTest(workflow=name):
                self.assertNotIn("pull_request_target", triggers(self.docs[name]))
                self.assertNotIn("secrets.", text)
                self.assertNotIn("self-hosted", text)
                self.assertNotIn("GITHUB_TOKEN", text)
                if name != OWNER_DRAFT:
                    self.assertNotIn("contents: write", text)

    def test_runners_are_github_hosted(self):
        allowed = {"ubuntu-24.04", "windows-2025", "windows-11-arm", "${{ matrix.os }}"}
        for name, doc in self.docs.items():
            for job_id, job in doc["jobs"].items():
                if "uses" in job:
                    continue
                with self.subTest(workflow=name, job=job_id):
                    self.assertIn(job["runs-on"], allowed)
                    for entry in job.get("strategy", {}).get("matrix", {}).get("include", []):
                        if "os" in entry:
                            self.assertIn(entry["os"], allowed)

    def test_actions_are_pinned_to_commit_sha(self):
        for name, path in self.files.items():
            for line in path.read_text(encoding="utf-8").splitlines():
                m = re.match(r"\s*(?:-\s*)?uses:\s*(\S+)(.*)$", line)
                if not m or m.group(1).startswith("./"):
                    continue
                with self.subTest(workflow=name, uses=m.group(1)):
                    self.assertRegex(m.group(1), PINNED)
                    self.assertRegex(m.group(2), r"#\s*v\d", "pinned SHA needs a version comment")

    def test_checkout_does_not_persist_credentials(self):
        for name, job_id, step in self.steps():
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                with self.subTest(workflow=name, job=job_id):
                    self.assertIs(step.get("with", {}).get("persist-credentials"), False)

    def test_no_untrusted_expressions_in_run_scripts(self):
        for name, job_id, step in self.steps():
            run = step.get("run", "")
            for token in UNSAFE_IN_RUN:
                with self.subTest(workflow=name, job=job_id, step=step.get("name")):
                    self.assertNotIn(token, run)

    def test_every_upload_is_guarded(self):
        for name, doc in self.docs.items():
            for job_id, job in doc["jobs"].items():
                guarded = False
                for step in job.get("steps", []):
                    if "check_upload_policy.py" in step.get("run", ""):
                        guarded = True
                    if str(step.get("uses", "")).startswith("actions/upload-artifact@"):
                        with self.subTest(workflow=name, job=job_id):
                            self.assertTrue(guarded, "upload without a preceding policy guard")

    def test_firmware_images_only_after_licence_gate(self):
        # Only the firmware workflow and the release candidate may carry firmware images.
        for name, doc in self.docs.items():
            if name not in ("ci-firmware.yml", "release.yml"):
                self.assertNotIn("--allow-firmware", str(doc), name)
        steps = self.docs["ci-firmware.yml"]["jobs"]["build"]["steps"]
        runs = [step.get("run", "") for step in steps]
        gate = next(i for i, r in enumerate(runs) if "check_firmware_licenses.py" in r)
        copy = next(i for i, r in enumerate(runs) if "cp build/fw/buslink.elf" in r)
        guard = next(i for i, r in enumerate(runs) if "check_upload_policy.py out/firmware --allow-firmware" in r)
        upload = next(i for i, s in enumerate(steps) if str(s.get("uses", "")).startswith("actions/upload-artifact@"))
        self.assertLess(gate, copy)
        self.assertLess(copy, guard)
        self.assertLess(guard, upload)
        self.assertEqual(steps[upload]["with"]["path"], "out/firmware")
        self.assertIn("rm -rf firmware/bin", "\n".join(runs))
        self.assertNotIn("buslink.map out/firmware", "\n".join(runs))

    def test_windows_binaries_are_never_uploaded(self):
        doc = self.docs["build-windows.yml"]
        for step in doc["jobs"]["bundle"]["steps"]:
            if str(step.get("uses", "")).startswith("actions/upload-artifact@"):
                self.assertEqual(step["with"]["path"], "out/meta")
                self.assertNotIn("--allow-firmware", str(doc))

    def test_release_is_manual_and_gated(self):
        doc = self.docs["release.yml"]
        self.assertEqual(set(triggers(doc)), {"workflow_dispatch"})
        self.assertEqual(set(triggers(doc)["workflow_dispatch"]["inputs"]), {"version", "sha"})
        jobs = doc["jobs"]
        for called in ("host", "protocol", "firmware", "windows"):
            self.assertEqual(jobs[called]["with"]["ref"], "${{ inputs.sha }}")
        self.assertEqual(set(jobs["candidate"]["needs"]), {"validate", "host", "protocol", "firmware", "windows"})
        text = self.files["release.yml"].read_text(encoding="utf-8")
        self.assertNotRegex(text, r"(gh release|softprops|create-release|git push|git tag)")

    def test_owner_draft_is_manual_and_guarded(self):
        doc = self.docs[OWNER_DRAFT]
        self.assertEqual(set(triggers(doc)), {"workflow_dispatch"})
        self.assertEqual(set(doc["jobs"]), {"owner-draft"})
        job = doc["jobs"]["owner-draft"]
        self.assertEqual(job["permissions"], {"contents": "write"})
        for condition in ("github.repository == 'DariuszPiskorowski/BusLink'",
                          "github.event_name == 'workflow_dispatch'",
                          "github.ref == 'refs/heads/main'", "github.ref_protected",
                          "github.actor == github.repository_owner",
                          "github.triggering_actor == github.repository_owner"):
            self.assertIn(condition, job["if"])
        steps = job["steps"]
        runs = [step.get("run", "") for step in steps]
        build = next(i for i, r in enumerate(runs) if "build_windows.py --arch x64 --onefile" in r)
        verify = next(i for i, r in enumerate(runs) if "verify_windows_bundle.py" in r and "--smoke" in r)
        draft = next(i for i, r in enumerate(runs) if "create_owner_draft.py" in r)
        self.assertLess(build, verify)
        self.assertLess(verify, draft)
        self.assertEqual(steps[draft]["env"], {"GH_TOKEN": "${{ github.token }}"})
        self.assertEqual(draft, len(steps) - 1)
        for i, step in enumerate(steps):
            self.assertFalse(str(step.get("uses", "")).startswith("actions/upload-artifact@"))
            if i != draft:
                self.assertNotIn("GH_TOKEN", step.get("env", {}))
        for name, _, step in self.steps():
            if name != OWNER_DRAFT:
                self.assertNotIn("create_owner_draft.py", step.get("run", ""))
                self.assertNotIn("GH_TOKEN", step.get("env", {}))

    def test_called_workflows_accept_ref(self):
        for name in EXPECTED - {"release.yml", OWNER_DRAFT}:
            with self.subTest(workflow=name):
                call = triggers(self.docs[name])["workflow_call"]
                self.assertIn("ref", call["inputs"])

    def test_host_job_names_match_protected_main_checks(self):
        """Branch protection on main requires these check names; runner labels must not leak in."""
        job = self.docs["ci-host.yml"]["jobs"]["test"]
        name, matrix = job["name"], job["strategy"]["matrix"]
        pairs = re.findall(r"matrix\.os == '([^']+)' && '([^']+)'", name)
        fallback = re.search(r"\|\| '([^']+)' \}\}", name).group(1)
        self.assertTrue(name.endswith(" py${{ matrix.python }}"), name)

        def label(os_name, python):
            return f"{dict(pairs).get(os_name, fallback)} py{python}"

        routes = dict(re.findall(r"== '([^']+)' && '(\[[^]]+\])'", matrix["os"]))
        default = re.findall(r"'(\[[^]]+\])'\) \}\}", matrix["os"])[-1]
        excluded = {(e["os"], e["python"]) for e in matrix["exclude"]}

        def names(os_list):
            return {label(o, py) for o in yaml.safe_load(os_list) for py in matrix["python"]
                    if (o, py) not in excluded}

        required = {"ubuntu x64 py3.10", "ubuntu x64 py3.13", "windows x64 py3.13", "windows arm64 py3.13"}
        self.assertEqual(names(default), required)
        self.assertEqual(names(routes["develop/linux"]), {"ubuntu x64 py3.10", "ubuntu x64 py3.13"})
        self.assertEqual(names(routes["develop/windows"]), {"windows x64 py3.13", "windows arm64 py3.13"})

    def test_arm64_repeats_usb_uds_tests_in_fresh_processes_before_full_pytest(self):
        steps = self.docs["ci-host.yml"]["jobs"]["test"]["steps"]
        names = [step.get("name", "") for step in steps]
        repeat = next(i for i, name in enumerate(names) if name.startswith("Repeat USB UDS"))
        step = steps[repeat]
        self.assertEqual(step["if"], "matrix.os == 'windows-11-arm'")
        self.assertEqual((step["shell"], step["working-directory"]), ("python", "host"))
        run = step["run"]
        self.assertIn("range(1, 11)", run)
        self.assertIn('"tests/test_usb_uds_sim.py"], check=True)', run)  # first failure stops the job
        self.assertNotRegex(run, r"rerun|reruns|retry|-k |skip")
        self.assertLess(repeat, names.index("pytest"))  # the full regression still follows
        self.assertNotIn("if", steps[names.index("pytest")])


if __name__ == "__main__":
    unittest.main()
