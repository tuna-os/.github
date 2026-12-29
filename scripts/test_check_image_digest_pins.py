#!/usr/bin/env python3
"""Tests for check-image-digest-pins.py."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT_PATH = Path(__file__).with_name("check-image-digest-pins.py")
_spec = importlib.util.spec_from_file_location("image_digest_pins", SCRIPT_PATH)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

DIGEST = "sha256:" + "a" * 64


class TestCheckDirectory(unittest.TestCase):
    def test_this_repository_has_no_unpinned_images(self):
        self.assertEqual(check.check_directory(SCRIPT_PATH.parent.parent), [])

    def test_scans_required_locations_and_extra_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".github/workflows").mkdir(parents=True)
            (root / "just").mkdir()
            (root / ".github/workflows/build.yml").write_text(
                "jobs:\n  build:\n    container:\n"
                "      image: registry.example/build:latest\n"
                "    steps: []\n"
            )
            (root / "Justfile").write_text("build:\n  docker pull quay.io/acme/base\n")
            (root / "just/check.just").write_text(
                "test:\n  podman run registry.example/test:1.0\n"
            )
            (root / "Containerfile.dev").write_text(
                "FROM docker.io/library/alpine:3.20\n"
            )
            (root / "shared/ci").mkdir(parents=True)
            (root / "shared/ci/frontends.json").write_text(
                '{"image": "ghcr.io/acme/installer:stable"}\n'
            )
            (root / "unscanned.txt").write_text(
                "image: registry.example/not-scanned:latest\n"
            )

            violations = check.check_directory(
                root, extra_files=["shared/ci/frontends.json"]
            )

        self.assertEqual(len(violations), 5)
        self.assertTrue(any("build.yml:4" in item for item in violations))
        self.assertTrue(any("Justfile:2" in item for item in violations))
        self.assertTrue(any("check.just:2" in item for item in violations))
        self.assertTrue(any("Containerfile.dev:1" in item for item in violations))
        self.assertTrue(any("frontends.json:1" in item for item in violations))

    def test_accepts_valid_sha256_digest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Containerfile").write_text(
                f"FROM registry.example/base:1.2@{DIGEST}\n"
            )
            self.assertEqual(check.check_directory(root), [])

    def test_checks_unqualified_docker_hub_image_references(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workflows = root / ".github/workflows"
            workflows.mkdir(parents=True)
            (workflows / "build.yml").write_text(
                "jobs:\n  build:\n    container:\n"
                "      image: bst2:latest\n"
                "    steps: []\n"
            )
            (root / "Justfile").write_text("pull:\n  docker pull bst2:latest\n")
            violations = check.check_directory(root)
            self.assertEqual(len(violations), 2)
            self.assertIn("image `bst2:latest`", violations[0])
            self.assertTrue(any("Justfile:2" in item for item in violations))

            (workflows / "build.yml").write_text(
                "jobs:\n  build:\n    container:\n"
                f"      image: bst2@{DIGEST}\n"
                "    steps: []\n"
            )
            (root / "Justfile").write_text(f"pull:\n  docker pull bst2@{DIGEST}\n")
            self.assertEqual(check.check_directory(root), [])

    def test_checks_images_after_container_cli_options(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            justfile = root / "Justfile"
            justfile.write_text(
                "run:\n"
                "  docker run --rm alpine:latest\n"
                "  podman run --rm -v a:b -e X=1 --name n bst2:latest\n"
            )

            violations = check.check_directory(root)
            self.assertEqual(len(violations), 2)
            self.assertTrue(any("alpine:latest" in item for item in violations))
            self.assertTrue(any("bst2:latest" in item for item in violations))

            justfile.write_text(
                "run:\n"
                f"  docker run --rm alpine@{DIGEST}\n"
                f"  podman run --rm -v a:b -e X=1 --name n bst2@{DIGEST}\n"
            )
            self.assertEqual(check.check_directory(root), [])

    def test_checks_each_container_command_in_a_chained_line(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text(
                f"run:\n  docker run alpine@{DIGEST} && docker run alpine:latest\n"
            )

            violations = check.check_directory(root)

        self.assertEqual(len(violations), 1)
        self.assertIn("alpine:latest", violations[0])

    def test_checks_backslash_continued_container_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text(
                "run:\n  docker run \\\n"
                "    quay.io/acme/base:latest\n"
            )

            violations = check.check_directory(root)

        self.assertEqual(len(violations), 1)
        self.assertIn("Justfile:2", violations[0])
        self.assertIn("quay.io/acme/base:latest", violations[0])

    def test_skips_value_for_pull_option(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text(
                f"run:\n  docker run --pull always alpine@{DIGEST}\n"
            )

            violations = check.check_directory(root)

        self.assertEqual(violations, [])

    def test_skips_inline_pull_option_value(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text(
                "run:\n  docker run --pull=always alpine:latest\n"
            )

            violations = check.check_directory(root)

        self.assertEqual(len(violations), 1)
        self.assertIn("alpine:latest", violations[0])
        self.assertNotIn("always", violations[0])

    def test_checks_images_after_nested_container_cli_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            justfile = root / "Justfile"
            justfile.write_text(
                "pull:\n"
                "  docker image pull alpine:latest\n"
                "  podman container run --rm -v a:b alpine:latest\n"
            )

            violations = check.check_directory(root)
            self.assertEqual(len(violations), 2)
            self.assertTrue(any("alpine:latest" in item for item in violations))

            justfile.write_text(
                "pull:\n"
                f"  docker image pull alpine@{DIGEST}\n"
                f"  podman container run --rm -v a:b alpine@{DIGEST}\n"
            )
            self.assertEqual(check.check_directory(root), [])

    def test_checks_unqualified_images_after_compose_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            justfile = root / "Justfile"
            justfile.write_text("run:\n  docker compose run --rm alpine:latest\n")

            violations = check.check_directory(root)
            self.assertEqual(len(violations), 1)
            self.assertIn("alpine:latest", violations[0])

            justfile.write_text(f"run:\n  docker compose run --rm alpine@{DIGEST}\n")
            self.assertEqual(check.check_directory(root), [])

    def test_skips_container_cli_option_values_before_registry_image(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text(
                "run:\n  docker run --rm -v a:b quay.io/x/y:1\n"
            )

            violations = check.check_directory(root)

        self.assertEqual(len(violations), 1)
        self.assertIn("quay.io/x/y:1", violations[0])
        self.assertNotIn("a:b", violations[0])

    def test_skips_values_for_supported_container_cli_options(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text(
                "run:\n"
                "  docker run -v a:b --volume c:d -e X=1 --env Y=2 "
                "-p 8080:80 --publish 443:443 --name n --network net "
                "-w /tmp --workdir /app -u 1000 --user app "
                "--mount type=bind,source=.,target=/src --platform linux/amd64 "
                "--entrypoint sh --env-file .env -l foo=bar --label baz=qux "
                "--network=bridge --name=equal --pull always --hostname node "
                "-h short-name --cidfile cid --log-driver json-file "
                "--restart unless-stopped --memory 1g -m 512m --cpus 2 "
                "--device /dev/null --add-host host:127.0.0.1 "
                "--cap-add NET_ADMIN --cap-drop MKNOD --security-opt label=disable "
                "--tmpfs /tmp --ulimit nofile=1024:2048 --userns host "
                "--ipc host --pid host --shm-size 1g --dns 8.8.8.8 "
                "--label-file labels alpine:latest\n"
            )

            violations = check.check_directory(root)

        self.assertEqual(len(violations), 1)
        self.assertIn("alpine:latest", violations[0])

    def test_accepts_tagless_pin_and_checks_copy_from(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Containerfile").write_text(
                f"FROM registry.example/base@{DIGEST}\n"
                "COPY --from=registry.example/stage:latest /out /out\n"
            )
            violations = check.check_directory(root)
        self.assertEqual(len(violations), 1)
        self.assertIn("registry.example/stage:latest", violations[0])

    def test_accepts_scratch_base(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Containerfile").write_text("FROM scratch\n")
            self.assertEqual(check.check_directory(root), [])

    def test_ignores_local_copy_from_stages_but_checks_external_images(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Containerfile").write_text(
                f"FROM registry.example/build@{DIGEST} AS build\n"
                "FROM scratch AS final\n"
                "COPY --from=build /out /out\n"
                "COPY --from=0 /other /other\n"
                "COPY --from=registry.example/tools:latest /tool /tool\n"
            )
            violations = check.check_directory(root)
        self.assertEqual(len(violations), 1)
        self.assertIn("registry.example/tools:latest", violations[0])

    def test_skips_image_references_with_variables(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text(
                'pull:\n  podman pull "$BST2_IMAGE"\n'
                '  podman pull "${IMAGE_REGISTRY}/${STAGING_NAME}@${UNSIGNED_DIGEST}"\n'
                "BASE_IMAGE := {{image_name}}:{{image_tag}}\n"
            )
            (root / ".github/workflows").mkdir(parents=True)
            (root / ".github/workflows/build.yml").write_text(
                'jobs:\n  build:\n    container:\n'
                '      image: "${{ vars.IMAGE_REGISTRY }}/${{ vars.STAGING_NAME }}"'
                '\n'
            )
            violations = check.check_directory(root)
        self.assertEqual(violations, [])

    def test_skips_local_images(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text(
                "pull:\n  podman pull localhost/secure-boot-signing:latest\n"
            )
            self.assertEqual(check.check_directory(root), [])

    def test_skips_transport_and_path_arguments(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Containerfile").write_text(
                "FROM oci-archive:/tmp/x.oci:latest\n"
                "FROM oci:.build-out\n"
                "FROM dev/null\n"
                "FROM ./files/base\n"
                "FROM tmp/base\n"
            )
            self.assertEqual(check.check_directory(root), [])

    def test_skips_container_options_and_non_image_operands(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text(
                "run:\n"
                "  podman run $tty_flag --pull-never alpine:latest\n"
                f"  podman run --pull=never alpine@{DIGEST}\n"
                '  podman image umount "$ID"\n'
                f"  $SUDO_CMD podman run --rm --pull=never alpine@{DIGEST}\n"
            )
            violations = check.check_directory(root)
            self.assertEqual(len(violations), 1)
            self.assertIn("alpine:latest", violations[0])

    def test_stops_at_dynamic_image_before_container_command(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text(
                'run:\n  podman run --rm "$BST2_IMAGE" sh -c "echo ready"\n'
                '  podman run --rm "{{image_name}}:{{image_tag}}" bootc switch\n'
            )

            self.assertEqual(check.check_directory(root), [])

    def test_skips_shell_redirection_to_dev_null(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text("run:\n  podman pull 2>/dev/null\n")

            self.assertEqual(check.check_directory(root), [])

    def test_skips_partial_cache_image_assignment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "just").mkdir()
            (root / "just/local-cache.just").write_text(
                'cache_repository := "registry.example/cache"\n'
                'cache_image := "xfce-linux"\n'
            )

            self.assertEqual(check.check_directory(root), [])

    def test_records_variable_from_alias_and_skips_named_build_context(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Containerfile").write_text(
                "FROM ${BASE_IMAGE} AS xfce-linux-ref\n"
                "COPY --from=xfce-linux-ref /out /out\n"
                "COPY --from=branding /branding /branding\n"
            )
            self.assertEqual(check.check_directory(root), [])

    def test_skips_python_argparse_image_attributes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "tools").mkdir()
            (root / "tools/bst-dashboard.py").write_text(
                'subprocess.run(f"podman pull {_args.bst_image}", shell=True)\n'
            )
            self.assertEqual(check.check_directory(root), [])

    def test_rejects_unpinned_registry_images(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Justfile").write_text(
                "pull:\n"
                "  podman pull quay.io/foo/bar:tag\n"
                "  podman pull debian:sid\n"
            )
            violations = check.check_directory(root)
        self.assertEqual(len(violations), 2)
        self.assertTrue(any("quay.io/foo/bar:tag" in item for item in violations))
        self.assertTrue(any("debian:sid" in item for item in violations))

    def test_checks_yaml_image_environment_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workflows = root / ".github/workflows"
            workflows.mkdir(parents=True)
            (workflows / "build.yml").write_text(
                "jobs:\n  build:\n    env:\n"
                "      BASE_IMAGE: registry.example/base:latest\n"
            )
            violations = check.check_directory(root)
        self.assertEqual(len(violations), 1)
        self.assertIn("build.yml:4", violations[0])

    def test_checks_docker_container_action_images(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workflows = root / ".github/workflows"
            workflows.mkdir(parents=True)
            (workflows / "build.yml").write_text(
                "jobs:\n  build:\n    steps:\n"
                "      - uses: docker://alpine:latest\n"
                f"      - uses: docker://alpine@{DIGEST}\n"
            )

            violations = check.check_directory(root)

        self.assertEqual(len(violations), 1)
        self.assertIn("alpine:latest", violations[0])

    def _check_workflow_line(self, line):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workflows = root / ".github/workflows"
            workflows.mkdir(parents=True)
            (workflows / "build.yml").write_text(f"{line}\n")
            return check.check_directory(root)

    def test_rejects_tagless_docker_action(self):
        for line, image in (
            ("- uses: docker://alpine", "alpine"),
            ("- uses: docker://rhysd/actionlint", "rhysd/actionlint"),
            ('- uses: "docker://quay.io/acme/lint"', "quay.io/acme/lint"),
            ("- uses: docker://rhysd/actionlint # lint workflows", "rhysd/actionlint"),
        ):
            with self.subTest(line=line):
                violations = self._check_workflow_line(line)
                self.assertEqual(len(violations), 1, violations)
                self.assertIn(f"image `{image}` has no", violations[0])

    def test_accepts_pinned_and_exempt_docker_actions(self):
        for line in (
            f"- uses: docker://rhysd/actionlint@{DIGEST}",
            f"- uses: docker://rhysd/actionlint@{DIGEST} # 1.7.7",
            f"- uses: docker://rhysd/actionlint:1.7.7@{DIGEST} # lint workflows",
            "- uses: docker://ghcr.io/tuna-os/tools",
            "- uses: docker://localhost/tools",
            "- uses: docker://${{ inputs.image }}",
        ):
            with self.subTest(line=line):
                self.assertEqual(self._check_workflow_line(line), [])

    def test_rejects_tagless_image_field(self):
        for image in ("node", "acme/node", "quay.io/acme/node"):
            with self.subTest(image=image):
                violations = self._check_workflow_line(f"      image: {image}")
                self.assertEqual(len(violations), 1, violations)
                self.assertIn(f"image `{image}` has no", violations[0])

    def test_rejects_tagless_container_field(self):
        for image in ("node", "acme/node", "quay.io/acme/node"):
            with self.subTest(image=image):
                violations = self._check_workflow_line(f"    container: {image}")
                self.assertEqual(len(violations), 1, violations)
                self.assertIn(f"image `{image}` has no", violations[0])

    def test_rejects_tagless_from(self):
        for image in ("ubuntu", "acme/base", "quay.io/acme/base"):
            with self.subTest(image=image), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                (root / "Containerfile").write_text(f"FROM {image} AS build\n")
                violations = check.check_directory(root)
                self.assertEqual(len(violations), 1, violations)
                self.assertIn(f"image `{image}` has no", violations[0])

    def test_skips_from_references_to_earlier_build_stages(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Containerfile").write_text(
                f"FROM registry.example/build@{DIGEST} AS builder\n"
                "FROM builder AS final\n"
            )

            violations = check.check_directory(root)

        self.assertEqual(violations, [])

    def test_rejects_malformed_digest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Containerfile").write_text(
                "FROM registry.example/base:1.2@sha256:abc\n"
            )
            violations = check.check_directory(root)
        self.assertEqual(len(violations), 1)

    def test_exempts_tuna_os_ghcr_images(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "Containerfile").write_text(
                "FROM ghcr.io/tuna-os/base:latest\n"
            )
            self.assertEqual(check.check_directory(root), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
