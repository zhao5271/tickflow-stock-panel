from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_local_compose_uses_xuanyuan_while_ci_keeps_docker_hub() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    workflow = (ROOT / ".github/workflows/docker.yml").read_text(encoding="utf-8")

    assert "ARG BASE_REGISTRY=docker.io" in dockerfile
    assert "FROM ${BASE_REGISTRY}/library/node:20-alpine AS frontend-builder" in dockerfile
    assert dockerfile.count("FROM ${BASE_REGISTRY}/library/node:20-bookworm-slim") == 2
    assert (
        "FROM ${BASE_REGISTRY}/library/python:3.11-slim-bookworm AS runtime"
        in dockerfile
    )
    assert (
        "BASE_REGISTRY: ${BASE_REGISTRY:-s36zfwnf6wcpjvxqxj.xuanyuan.run}"
        in compose
    )
    assert "BASE_REGISTRY" not in workflow


def test_runtime_apt_uses_https_and_bounded_retries() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "http://deb.debian.org|https://deb.debian.org" in dockerfile
    assert "http://security.debian.org|https://security.debian.org" in dockerfile
    assert dockerfile.count("Acquire::Retries=5") >= 3
