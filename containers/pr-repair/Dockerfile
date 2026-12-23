# Published to public GHCR by .github/workflows/images.yml; mandatory digest/checksum pins; no credentials baked in.
ARG PYTHON_BASE
FROM ${PYTHON_BASE} AS worker
ARG PYTHON_BASE
ARG CLAUDE_ARCH
ARG CLAUDE_PACKAGE_SHA512
ARG NODE_VERSION
ARG NODE_ARCH
ARG NODE_SHA256
ARG GH_VERSION
ARG GH_ARCH
ARG GH_SHA256
USER root
RUN python3 -c 'import os,platform,re; assert platform.python_version()=="3.14.10"; assert re.fullmatch(r"[^ ]+@sha256:[0-9a-f]{64}",os.environ["PYTHON_BASE"])'
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git procps bash xz-utils && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/harness
COPY containers/pr-repair/requirements-runtime.txt /opt/harness/requirements-runtime.txt
RUN python3 -m venv /opt/runtime && SETUPTOOLS_SCM_PRETEND_VERSION=6.19.81 /opt/runtime/bin/pip install --no-cache-dir -r requirements-runtime.txt
RUN python3 -c 'import os,re; assert os.environ["CLAUDE_ARCH"] in ("x64","arm64"); assert re.fullmatch(r"[0-9a-f]{128}",os.environ["CLAUDE_PACKAGE_SHA512"])'
# Official platform package: verify its registry integrity, then install only
# the native executable. No mutable installer or package lifecycle is executed.
RUN curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 "https://registry.npmjs.org/@anthropic-ai/claude-code-linux-${CLAUDE_ARCH}/-/claude-code-linux-${CLAUDE_ARCH}-2.1.267.tgz" -o /tmp/claude.tgz && printf '%s  /tmp/claude.tgz\n' "$CLAUDE_PACKAGE_SHA512" | sha512sum -c - && mkdir /tmp/claude-package && tar -xzf /tmp/claude.tgz -C /tmp/claude-package && install -m755 /tmp/claude-package/package/claude /usr/local/bin/claude && mkdir -p /usr/local/share/licenses/claude-code && cp /tmp/claude-package/package/LICENSE* /usr/local/share/licenses/claude-code/ && rm -rf /tmp/claude.tgz /tmp/claude-package
RUN python3 -c 'import os,re; assert re.fullmatch(r"24\.[0-9]+\.[0-9]+",os.environ["NODE_VERSION"]); assert os.environ["NODE_ARCH"] in ("x64","arm64"); assert re.fullmatch(r"[0-9a-f]{64}",os.environ["NODE_SHA256"]); assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",os.environ["GH_VERSION"]); assert os.environ["GH_ARCH"] in ("amd64","arm64"); assert re.fullmatch(r"[0-9a-f]{64}",os.environ["GH_SHA256"])'
RUN curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${NODE_ARCH}.tar.xz" -o /tmp/node.tar.xz && printf '%s  /tmp/node.tar.xz\n' "$NODE_SHA256" | sha256sum -c - && tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1
RUN curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 "https://github.com/cli/cli/releases/download/v${GH_VERSION}/gh_${GH_VERSION}_linux_${GH_ARCH}.tar.gz" -o /tmp/gh.tar.gz && printf '%s  /tmp/gh.tar.gz\n' "$GH_SHA256" | sha256sum -c - && tar -xzf /tmp/gh.tar.gz -C /tmp && install -m755 "/tmp/gh_${GH_VERSION}_linux_${GH_ARCH}/bin/gh" /usr/local/bin/gh
RUN rm -rf /tmp/node.tar.xz /tmp/gh.tar.gz /tmp/gh_*
# Build ONLY from a trusted git archive, using this Dockerfile's deny-by-default ignore file.
COPY bin/ /opt/harness/bin/
COPY lib/ /opt/harness/lib/
COPY integrations/ /opt/harness/integrations/
COPY containers/pr-repair/runtime-check.py /opt/harness/containers/pr-repair/runtime-check.py
COPY deployments/pr-repair/prepare-state.py /opt/harness/deployments/pr-repair/prepare-state.py
COPY instructions/ /opt/harness/instructions/
COPY WORKER_CONTRACT.md /opt/harness/
RUN groupadd --gid 1000 alvit && useradd --uid 1000 --gid 1000 --create-home alvit && printf '{"mcpServers":{}}\n' > /opt/harness/mcp.workspace.json && printf '{"mcpServers":{"graphify":{"type":"http","url":"https://api.graphify.com/mcp"}}}\n' > /opt/harness/mcp.graphify.json && mkdir -p /opt/harness/.runs /opt/harness/.state /opt/harness/runs && chown -R 1000:1000 /opt/harness
ENV PR_REPAIR_NODE_VERSION=${NODE_VERSION} PR_REPAIR_GH_VERSION=${GH_VERSION}
ENV FCC_PYTHON=/opt/runtime/bin/python HOME=/home/alvit PYTHONNOUSERSITE=1
USER 1000:1000
RUN /opt/runtime/bin/python /opt/harness/containers/pr-repair/runtime-check.py
ENTRYPOINT ["/opt/runtime/bin/python", "/opt/harness/lib/pr_repair_worker.py"]
