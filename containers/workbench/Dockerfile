# Build-only qualification template: mandatory digest/checksum pins; no published image claim.
ARG PYTHON_BASE
FROM ${PYTHON_BASE} AS ui
ARG PYTHON_BASE
ARG NODE_VERSION
ARG NODE_ARCH
ARG NODE_SHA256
USER root
RUN python3 -c 'import os,re,sys; assert re.fullmatch(r"[^ ]+@sha256:[0-9a-f]{64}", os.environ["PYTHON_BASE"]); assert sys.version_info >= (3,11)'
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl xz-utils && rm -rf /var/lib/apt/lists/*
RUN python3 -c 'import os,re; assert re.fullmatch(r"24\.[0-9]+\.[0-9]+", os.environ["NODE_VERSION"]); assert os.environ["NODE_ARCH"] in ("x64","arm64"); assert re.fullmatch(r"[0-9a-f]{64}", os.environ["NODE_SHA256"])'
RUN curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${NODE_ARCH}.tar.xz" -o /tmp/node.tar.xz && printf '%s  /tmp/node.tar.xz\n' "$NODE_SHA256" | sha256sum -c - && tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 && rm /tmp/node.tar.xz
WORKDIR /build/workbench/ui
COPY workbench/ui/package.json workbench/ui/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY workbench/ui/ ./
RUN npm run check && npm run build

FROM ${PYTHON_BASE} AS runtime
ARG PYTHON_BASE
ARG CLAUDE_ARCH
ARG CLAUDE_PACKAGE_SHA512
USER root
RUN python3 -c 'import os,re,sys; assert re.fullmatch(r"[^ ]+@sha256:[0-9a-f]{64}", os.environ["PYTHON_BASE"]); assert sys.version_info >= (3,11)'
RUN apt-get update && apt-get install -y --no-install-recommends bash ca-certificates curl git procps tmux && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/harness
COPY workbench/requirements.txt /opt/harness/workbench/requirements.txt
RUN python3 -m venv /opt/runtime && /opt/runtime/bin/pip install --no-cache-dir -r /opt/harness/workbench/requirements.txt
RUN python3 -c 'import os,re; assert os.environ["CLAUDE_ARCH"] in ("x64","arm64"); assert re.fullmatch(r"[0-9a-f]{128}", os.environ["CLAUDE_PACKAGE_SHA512"])'
# Official platform package: verify its registry integrity, then install only
# the native executable. No mutable installer or package lifecycle is executed.
RUN curl -fsSL "https://registry.npmjs.org/@anthropic-ai/claude-code-linux-${CLAUDE_ARCH}/-/claude-code-linux-${CLAUDE_ARCH}-2.1.267.tgz" -o /tmp/claude.tgz && printf '%s  /tmp/claude.tgz\n' "$CLAUDE_PACKAGE_SHA512" | sha512sum -c - && mkdir /tmp/claude-package && tar -xzf /tmp/claude.tgz -C /tmp/claude-package && install -m755 /tmp/claude-package/package/claude /usr/local/bin/claude && mkdir -p /usr/local/share/licenses/claude-code && cp /tmp/claude-package/package/LICENSE* /usr/local/share/licenses/claude-code/ && rm -rf /tmp/claude.tgz /tmp/claude-package
# Build from a trusted git archive; Dockerfile.dockerignore denies secrets and workspace state.
COPY bin/ /opt/harness/bin/
COPY lib/ /opt/harness/lib/
COPY integrations/ /opt/harness/integrations/
COPY instructions/ /opt/harness/instructions/
COPY skills/ /opt/harness/skills/
COPY workbench/ /opt/harness/workbench/
COPY --from=ui /build/workbench/ui/dist/ /opt/harness/workbench/ui/dist/
COPY deployments/workbench/prepare-state.py /opt/harness/deployments/workbench/prepare-state.py
COPY containers/workbench/runtime-check.py /opt/harness/containers/workbench/runtime-check.py
COPY CLAUDE.md /opt/harness/
RUN groupadd --gid 1000 alvit && useradd --uid 1000 --gid 1000 --create-home alvit \
    && install -d -o 1000 -g 1000 -m 700 /opt/harness/.state /var/lib/harness-workbench \
    && printf '{"schema_version":1,"backend":"claude-native","auth":"subscription"}\n' > /opt/harness/.state/installation.json \
    && printf '{"mcpServers":{}}\n' > /opt/harness/mcp.workspace.json \
    && chmod 600 /opt/harness/.state/installation.json \
    && chown -R 1000:1000 /opt/harness /var/lib/harness-workbench
ENV HOME=/home/alvit HARNESS_PYTHON=/opt/runtime/bin/python PATH=/opt/runtime/bin:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
USER 1000:1000
RUN /opt/runtime/bin/python /opt/harness/containers/workbench/runtime-check.py
EXPOSE 18787
CMD ["/opt/runtime/bin/python", "-m", "workbench.server", "serve", "--state-dir", "/var/lib/harness-workbench/state", "--config", "/etc/harness-workbench/config.json", "--harness-root", "/opt/harness", "--port", "18787"]
