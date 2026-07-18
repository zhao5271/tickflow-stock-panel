# Docker 构建网络可靠性设计

## 背景

本地执行 `docker compose up -d --build app` 时，运行时镜像内的
`apt-get update` 请求 `http://deb.debian.org/debian`，代理返回 502，构建以
exit code 100 失败。失败发生在 Debian APT 阶段，不是 Tesseract 包不存在，
也不是 Docker Hub 基础镜像拉取失败。

当前 `python:3.11-slim` 已随上游默认发行版漂移到 trixie，但 Dockerfile 注释
和现有 Node 阶段均以 bookworm 为运行基础。继续使用浮动标签会降低构建的可复现性。

## 目标

- 本地 Compose 构建通过轩辕专属域拉取公开的 Docker Hub 基础镜像。
- GitHub Actions 海外构建继续直连 Docker Hub，不绕行国内线路。
- Debian APT 在现有代理下使用 HTTPS，并能重试短暂的 5xx 或连接失败。
- 固定 Python 运行镜像的 Debian 发行版，避免基础系统无意漂移。
- 不改变应用运行逻辑、容器数据挂载或发布镜像地址。

## 方案

### 基础镜像路由

Dockerfile 定义全局构建参数 `BASE_REGISTRY`，默认值为 `docker.io`。所有来自
Docker Hub 的 `node` 和 `python` 基础镜像都通过该参数引用，并保留原有镜像路径
和标签语义。

本地 `docker-compose.yml` 为 `app` 的 build args 传入默认值
`s36zfwnf6wcpjvxqxj.xuanyuan.run`。这是 docker.io 的轩辕主专属域，按轩辕规则
免登录使用。调用者仍可通过环境变量覆盖该值。

GitHub Actions 不传 `BASE_REGISTRY`，因此使用 Dockerfile 的 `docker.io` 默认值。
现有 `USE_CN_MIRROR=0` 行为保持不变。

### APT 稳定性

Python 运行阶段固定为 `python:3.11-slim-bookworm`。安装 Tesseract 和可选 Node.js
之前，将 Debian sources 中的 `http://deb.debian.org` 与
`http://security.debian.org` 改为 HTTPS。

`apt-get update` 和 `apt-get install` 使用 `Acquire::Retries=5`。这只重试可恢复的
下载失败；最终仍失败时保持非零退出，不隐藏仓库、签名或包解析错误。安装结束后
继续清理 `/var/lib/apt/lists/*` 并执行版本检查。

## 验证

1. 新增静态配置测试，先证明当前配置缺少 registry 参数、bookworm 固定标签、
   HTTPS 转换和 APT 重试。
2. 修改后运行静态配置测试，确认本地与 CI 的镜像路由边界。
3. 执行 `docker compose config`，确认解析后的本地 registry 为专属域。
4. 实际执行 `docker compose up -d --build app`。
5. 确认容器运行、Tesseract 可执行，并且 `/health` 返回源码对应版本。

## 非目标

- 不配置 Docker daemon 的 `registry-mirrors`。
- 不对轩辕专属域执行 `docker login`。
- 不把 APT 软件源迁移到轩辕；轩辕仅用于公开容器基础镜像 pull。
- 不修改 npm、PyPI、GHCR 发布或应用业务代码。
