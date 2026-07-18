# Docker Build Network Reliability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make local Docker Compose builds use the configured Xuanyuan exclusive registry and make Debian APT resilient to transient proxy failures without changing overseas CI routing.

**Architecture:** A global `BASE_REGISTRY` Docker build argument routes all Docker Hub base images. Local Compose supplies the exclusive registry while direct and GitHub Actions builds retain the `docker.io` default; the runtime stage pins bookworm and applies HTTPS plus bounded APT retries.

**Tech Stack:** Dockerfile, Docker Compose, pytest, Docker BuildKit

## Global Constraints

- Local Compose uses `s36zfwnf6wcpjvxqxj.xuanyuan.run` without `docker login`.
- GitHub Actions continues to use Docker Hub and `USE_CN_MIRROR=0`.
- Python runtime uses `python:3.11-slim-bookworm`.
- APT uses HTTPS and `Acquire::Retries=5`.
- Do not configure Docker daemon `registry-mirrors`.
- Do not change npm, PyPI, GHCR publishing, application logic, or data mounts.

---

### Task 1: Lock The Docker Build Contract With A Failing Test

**Files:**
- Create: `backend/tests/test_docker_build_config.py`
- Read: `Dockerfile`
- Read: `docker-compose.yml`
- Read: `.github/workflows/docker.yml`

**Interfaces:**
- Consumes: repository-root Docker build configuration files.
- Produces: pytest assertions defining local registry routing, CI fallback, runtime distribution, HTTPS APT sources, and retry count.

- [ ] **Step 1: Write the failing configuration tests**

```python
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_local_compose_uses_xuanyuan_while_ci_keeps_docker_hub() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    workflow = (ROOT / ".github/workflows/docker.yml").read_text(encoding="utf-8")

    assert "ARG BASE_REGISTRY=docker.io" in dockerfile
    assert "FROM ${BASE_REGISTRY}/library/node:20-alpine AS frontend-builder" in dockerfile
    assert dockerfile.count("FROM ${BASE_REGISTRY}/library/node:20-bookworm-slim") == 2
    assert "FROM ${BASE_REGISTRY}/library/python:3.11-slim-bookworm AS runtime" in dockerfile
    assert "BASE_REGISTRY: ${BASE_REGISTRY:-s36zfwnf6wcpjvxqxj.xuanyuan.run}" in compose
    assert "BASE_REGISTRY" not in workflow


def test_runtime_apt_uses_https_and_bounded_retries() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "http://deb.debian.org|https://deb.debian.org" in dockerfile
    assert "http://security.debian.org|https://security.debian.org" in dockerfile
    assert dockerfile.count("Acquire::Retries=5") >= 3
```

- [ ] **Step 2: Run the test and verify RED**

Run: `uv run --project backend pytest -q backend/tests/test_docker_build_config.py`

Expected: both tests fail because `BASE_REGISTRY`, the pinned bookworm runtime, HTTPS source conversion, and APT retries are absent.

---

### Task 2: Implement Registry Routing And APT Resilience

**Files:**
- Modify: `Dockerfile:1-87`
- Modify: `docker-compose.yml:5-10`
- Test: `backend/tests/test_docker_build_config.py`

**Interfaces:**
- Consumes: `BASE_REGISTRY` as a Docker build argument.
- Produces: Docker base image references of the form `${BASE_REGISTRY}/library/<image>:<tag>` and a Compose default registry value.

- [ ] **Step 1: Route Docker Hub base images through `BASE_REGISTRY`**

Add before the first `FROM` and update all four stages:

```dockerfile
ARG BASE_REGISTRY=docker.io

FROM ${BASE_REGISTRY}/library/node:20-alpine AS frontend-builder
FROM ${BASE_REGISTRY}/library/node:20-bookworm-slim AS stocksdk-builder
FROM ${BASE_REGISTRY}/library/node:20-bookworm-slim AS codex-builder
FROM ${BASE_REGISTRY}/library/python:3.11-slim-bookworm AS runtime
```

- [ ] **Step 2: Add the local Compose default**

Add to `services.app.build.args`:

```yaml
BASE_REGISTRY: ${BASE_REGISTRY:-s36zfwnf6wcpjvxqxj.xuanyuan.run}
```

- [ ] **Step 3: Make runtime APT use HTTPS with bounded retries**

Replace the runtime install block with:

```dockerfile
RUN sed -i \
      -e 's|http://deb.debian.org|https://deb.debian.org|g' \
      -e 's|http://security.debian.org|https://security.debian.org|g' \
      /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
         tesseract-ocr tesseract-ocr-eng \
    && if [ "$INCLUDE_STOCKSDK" = "1" ]; then \
         apt-get -o Acquire::Retries=5 install -y --no-install-recommends nodejs \
         && node --version; \
       fi \
    && rm -rf /var/lib/apt/lists/* \
    && tesseract --version
```

- [ ] **Step 4: Run focused tests and verify GREEN**

Run: `uv run --project backend pytest -q backend/tests/test_docker_build_config.py`

Expected: `2 passed`.

- [ ] **Step 5: Validate rendered Compose configuration**

Run: `docker compose config`

Expected: build args contain `BASE_REGISTRY: s36zfwnf6wcpjvxqxj.xuanyuan.run`; service mounts and ports remain unchanged.

- [ ] **Step 6: Check the diff and commit the implementation**

```bash
git diff --check
git add Dockerfile docker-compose.yml backend/tests/test_docker_build_config.py
git commit -m "修复：增强 Docker 构建网络稳定性"
```

Expected: one implementation commit containing only the two build files and their regression test.

---

### Task 3: Rebuild And Verify The Running Image

**Files:**
- Verify: `Dockerfile`
- Verify: `docker-compose.yml`

**Interfaces:**
- Consumes: the local Compose build configuration from Task 2.
- Produces: a running `TickFlow_Stock_Panel` container built from the current source.

- [ ] **Step 1: Rebuild and recreate the app service**

Run: `docker compose up -d --build app`

Expected: all base images resolve through `s36zfwnf6wcpjvxqxj.xuanyuan.run`; APT completes; the service is recreated and healthy.

- [ ] **Step 2: Verify container state and bundled tools**

Run: `docker compose ps`

Expected: `TickFlow_Stock_Panel` is `Up`.

Run: `docker compose exec -T app tesseract --version`

Expected: exit code 0 and a Tesseract version line.

Run: `docker compose exec -T app codex --version`

Expected: `codex-cli 0.144.3`.

- [ ] **Step 3: Verify application health**

Run: `curl -fsS http://127.0.0.1:3018/health`

Expected: JSON with `"status":"ok"` and the current source version.

Run: `a-stock health --json`

Expected: `ok: true`, panel available, and the same panel version.

- [ ] **Step 4: Confirm repository state**

Run: `git status --short`

Expected: clean working tree.
